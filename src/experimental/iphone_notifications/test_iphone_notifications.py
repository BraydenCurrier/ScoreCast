"""Tests for the experimental iPhone notification pipeline.

Bluetooth hardware is not required. ANCS bytes here are synthetic.
"""

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import web.app as appmod
from common.animations.display import DisplayDirector
from common.animations.engine import (
    PRIORITY_ALERT,
    PRIORITY_NOTICE,
    PRIORITY_SYSTEM,
    PRIORITY_TRANSITION,
    board_priority,
)
from common.settings import clear_settings_cache
from experimental.iphone_notifications.ancs import AncsEngine
from experimental.iphone_notifications.apps import allows_app
from experimental.iphone_notifications.bluez_client import (
    _hci_status,
    advertising_packet,
    advertising_parameters,
)
from experimental.iphone_notifications.link import (
    LinkSupervisor,
    backoff_seconds,
    describe_link,
    should_drop_unusable_link,
)
from experimental.iphone_notifications.models import (
    CATEGORY_INCOMING_CALL,
    CATEGORY_SOCIAL,
    SOURCE_SIMULATION,
    IncomingNotification,
)
from experimental.iphone_notifications.parser import (
    ParseError,
    build_get_notification_attributes,
    decode_text,
    parse_notification_attributes,
    parse_notification_source,
)
from experimental.iphone_notifications.privacy import looks_sensitive, present
from experimental.iphone_notifications.queue import BoardNotice
from experimental.iphone_notifications.renderer import RenderJob, board_text, render_notice
from experimental.iphone_notifications.service import controller, safe_event_log
from experimental.iphone_notifications.settings import (
    IPhoneSettings,
    load_iphone_settings,
    normalize,
    save_iphone_settings,
)
from experimental.iphone_notifications.web import developer_section_html


def _source(uid, event=0, flags=0, category=4, count=1):
    return bytes([event, flags, category, count]) + int(uid).to_bytes(4, "little")


def _attributes(uid, pairs):
    packet = bytearray([0]) + int(uid).to_bytes(4, "little")
    for attribute_id, payload in pairs:
        raw = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode()
        packet.append(int(attribute_id))
        packet += len(raw).to_bytes(2, "little")
        packet += raw
    return bytes(packet)


class IPhoneNotificationTests(unittest.TestCase):
    def setUp(self):
        controller.reset_for_tests()

    def tearDown(self):
        controller.reset_for_tests()
        clear_settings_cache()

    def test_advertisement_carries_the_name_and_notification_service(self):
        packet = advertising_packet("GameLine Pro")
        self.assertLessEqual(len(packet), 31)
        self.assertIn(b"GameLine", packet)
        self.assertNotIn(b"Pro", packet)
        self.assertEqual(packet[2], 0x02)
        self.assertEqual(packet[3:5], bytes([0x11, 0x15]))
        service = bytes.fromhex("7905f431b5ce4e99a40f4b1e122d00d0")[::-1]
        self.assertIn(service, packet)
        params = advertising_parameters()
        self.assertEqual(len(params), 15)
        self.assertEqual(params[0:4], bytes([0x20, 0x00, 0x40, 0x00]))
        self.assertEqual(params[4], 0x00)
        self.assertEqual(params[5], 0x00)
        self.assertEqual(_hci_status("  01 0A 20 00 \n"), 0)
        self.assertEqual(_hci_status("  01 0A 20 0C \n"), 0x0C)
        self.assertIsNone(_hci_status(""))

    def test_notification_source_event_and_preexisting_flag(self):
        event = parse_notification_source(_source(7, flags=0x04, category=1))
        self.assertEqual(event.event, "added")
        self.assertEqual(event.uid, 7)
        self.assertEqual(event.category_id, 1)
        self.assertTrue(event.pre_existing)
        self.assertFalse(event.important)
        with self.assertRaises(ParseError):
            parse_notification_source(b"\x00\x00")
        with self.assertRaises(ParseError):
            parse_notification_source(_source(1, event=9))

    def test_attribute_command_matches_privacy(self):
        standard = build_get_notification_attributes(7, [0, 1])
        self.assertEqual(standard, bytes([0, 7, 0, 0, 0, 0, 1, 96, 0]))
        detailed = build_get_notification_attributes(7, [0, 1, 2, 3])
        self.assertIn(bytes([3, 160, 0]), detailed)
        self.assertEqual(detailed[0], 0)
        from experimental.iphone_notifications.parser import attributes_to_request
        self.assertEqual(attributes_to_request("private", True), [])
        self.assertEqual(attributes_to_request("private", False), [0])
        self.assertEqual(attributes_to_request("detailed", False), [0, 1, 2, 3])

    def test_fragmented_unicode_and_malformed_attributes(self):
        title = "José 👍".encode()
        body = _attributes(4, [(0, b"com.apple.MobileSMS"), (1, title), (3, "Hey".encode())])
        status, parsed, consumed = parse_notification_attributes(body[:9], 3)
        self.assertEqual(status, "need")
        self.assertIsNone(parsed)
        status, parsed, consumed = parse_notification_attributes(body, 3)
        self.assertEqual(status, "ok")
        self.assertEqual(consumed, len(body))
        self.assertEqual(decode_text(parsed["attributes"][1]), "José 👍")
        bad = bytes([0, 4, 0, 0, 0, 1, 0xFF, 0xFF])
        self.assertEqual(parse_notification_attributes(bad, 1)[0], "bad")
        self.assertEqual(parse_notification_attributes(b"\x09", 1)[0], "bad")

    def test_engine_reassembles_fragments(self):
        engine = AncsEngine()
        engine.request_notification(4, "detailed")
        packet = engine.pop_packet(0)
        self.assertTrue(packet)
        body = _attributes(4, [
            (0, b"com.apple.MobileSMS"),
            (1, "José".encode()),
            (2, b""),
            (3, "Hello".encode()),
        ])
        self.assertEqual(engine.on_data(body[:6])[0], "need")
        kind, parsed = engine.on_data(body[6:])
        self.assertEqual(kind, "notification")
        self.assertEqual(parsed["uid"], 4)
        self.assertEqual(decode_text(parsed["attributes"][1]), "José")

    def test_private_mode_does_not_request_or_show_text(self):
        controller.use_for_tests(privacy="private")
        controller.ingest_source_bytes(_source(3, category=CATEGORY_INCOMING_CALL))
        self.assertIsNone(controller.pop_control_packet(0, ready=True))
        frame = controller.frame(0)
        self.assertIsNotNone(frame)
        blob = json.dumps(controller.status())
        self.assertNotIn("John", blob)
        self.assertNotIn("Hey", blob)
        self.assertIn("INCOMING CALL", blob)

    def test_selected_apps_hide_everything_else(self):
        self.assertTrue(allows_app("com.example.Other", True, ()))
        self.assertTrue(allows_app("com.apple.MobileSMS", False, ("messages",)))
        self.assertFalse(allows_app("com.burbn.instagram", False, ("messages",)))
        self.assertFalse(allows_app("", False, ("messages",)))
        controller.use_for_tests(
            privacy="private",
            allow_all_apps=False,
            allowed_apps=["messages", "not-an-app"],
        )
        self.assertEqual(controller.allowed_apps, ("messages",))
        controller.ingest_source_bytes(_source(11, category=CATEGORY_SOCIAL))
        packet = controller.pop_control_packet(0, ready=True)
        self.assertIsNotNone(packet)
        self.assertIsNone(controller.frame(0))
        controller.ingest_data_bytes(_attributes(11, [(0, b"com.burbn.instagram")]))
        self.assertIsNone(controller.frame(1))
        blocked = controller.status()["history"][-1]
        self.assertEqual(blocked["suppressed"], "filtered")
        self.assertEqual(blocked["detail"], "")
        self.assertFalse(blocked["displayed"])
        controller.ingest_source_bytes(_source(12, category=CATEGORY_SOCIAL))
        self.assertIsNotNone(controller.pop_control_packet(1, ready=True))
        controller.ingest_data_bytes(_attributes(12, [(0, b"com.apple.MobileSMS")]))
        frame = controller.frame(2)
        self.assertIsNotNone(frame)
        shown = controller.status()["history"][-1]
        self.assertEqual(shown["suppressed"], "")
        self.assertIn("MESSAGES", shown["app"])
        self.assertNotIn("Hey", json.dumps(controller.status()))

    def test_detailed_fragment_shows_text_and_preexisting_does_not(self):
        controller.use_for_tests(privacy="detailed")
        controller.ingest_source_bytes(_source(4, flags=0x04, category=4))
        self.assertIsNone(controller.frame(0))
        self.assertEqual(controller.status()["history"][-1]["suppressed"], "pre-existing")
        controller.ingest_source_bytes(_source(4, category=4))
        packet = controller.pop_control_packet(1, ready=True)
        self.assertIsNotNone(packet)
        body = _attributes(4, [
            (0, b"com.apple.MobileSMS"),
            (1, "John".encode()),
            (2, b""),
            (3, "Hey there".encode()),
        ])
        controller.ingest_data_bytes(body[:8])
        self.assertIsNone(controller.frame(1))
        controller.ingest_data_bytes(body[8:])
        frame = controller.frame(2)
        self.assertIsNotNone(frame)
        detail = controller.status()["history"][-1]["detail"]
        self.assertIn("John", detail)
        self.assertIn("Hey there", detail)

    def test_malformed_bytes_do_not_escape(self):
        controller.use_for_tests(privacy="detailed")
        controller.ingest_source_bytes(b"\x00")
        self.assertEqual(controller.last_error, "Malformed ANCS notification")
        controller.ingest_source_bytes(_source(8))
        self.assertIsNotNone(controller.pop_control_packet(0, ready=True))
        controller.ingest_data_bytes(bytes([0, 8, 0, 0, 0, 1, 0xFF, 0xFF]))
        self.assertEqual(controller.last_error, "Malformed ANCS attribute data")
        frame = controller.frame(0)
        self.assertIsNotNone(frame)
        self.assertEqual(controller.status()["history"][-1]["suppressed"], "incomplete")
        self.assertNotIn("Hey", json.dumps(controller.status()))

    def test_duplicate_modification_and_removal(self):
        controller.use_for_tests(privacy="private")
        controller.ingest_source_bytes(_source(9, category=4))
        controller.ingest_source_bytes(_source(9, category=4))
        self.assertEqual(controller.queue.pending_count(), 1)
        self.assertTrue(any(
            item["suppressed"] == "duplicate" for item in controller.status()["history"]
        ))
        controller.ingest_source_bytes(_source(9, event=2, category=4))
        self.assertIsNone(controller.frame(1))
        self.assertTrue(any(
            item["event"] == "removed" for item in controller.status()["history"]
        ))

    def test_sensitive_text_is_not_shown_or_logged(self):
        controller.use_for_tests(privacy="detailed")
        note = IncomingNotification(
            source=SOURCE_SIMULATION,
            uid=15,
            event="added",
            category_id=CATEGORY_SOCIAL,
            app_id="com.apple.MobileSMS",
            title="Your code is 123456",
            message="123456",
            simulated=True,
        )
        with patch("sys.stdout", new=StringIO()) as output:
            controller._present(note, "simulated")
            logged = output.getvalue()
        blob = json.dumps(controller.status())
        self.assertNotIn("123456", blob)
        self.assertNotIn("Your code", blob)
        self.assertNotIn("123456", logged)
        self.assertNotIn("secret phrase", safe_event_log("added", 1, 4, False, "sensitive"))
        self.assertTrue(looks_sensitive("Your code is 123456", "", ""))
        self.assertFalse(looks_sensitive("Celtics 108", "", "See you at 6"))

    def test_privacy_levels_and_simulated_pipeline(self):
        controller.use_for_tests(privacy="private")
        controller.simulate("message")
        entry = controller.status()["history"][-1]
        self.assertEqual(entry["source"], "Simulated")
        self.assertNotIn("John", entry["app"])
        self.assertNotIn("John", entry["detail"])
        self.assertNotIn("available", entry["detail"])
        controller.reset_for_tests()
        controller.use_for_tests(privacy="standard")
        controller.simulate("message")
        detail = controller.status()["history"][-1]["detail"]
        self.assertIn("John", detail)
        self.assertNotIn("available", detail)
        controller.reset_for_tests()
        controller.use_for_tests(privacy="detailed", display_on_led=False)
        controller.simulate("outlook")
        entry = controller.status()["history"][-1]
        self.assertFalse(entry["displayed"])
        self.assertEqual(entry["suppressed"], "led-off")
        self.assertEqual(entry["detail"], "")
        self.assertIsNone(controller.frame(0))

    def test_queue_limit_dedup_expiry_and_sequence(self):
        controller.use_for_tests(duration_seconds=5, privacy="standard")
        controller.simulate("burst")
        first = controller.frame(0)
        second = controller.frame(5)
        third = controller.frame(10)
        self.assertNotEqual(first.identity, second.identity)
        self.assertNotEqual(second.identity, third.identity)
        self.assertIsNone(controller.frame(15))
        controller.reset_for_tests()
        controller.use_for_tests()
        for uid in range(5):
            notice = BoardNotice(
                source="iphone",
                uid=uid,
                label="NOTIFICATION",
                line="NOTIFICATION",
                accent=(1, 2, 3),
                icon="generic",
                simulated=False,
                enqueued_at=uid * 20,
                duration=5,
            )
            history_id = controller.queue.record(
                source_label="iPhone",
                app="NOTIFICATION",
                event="added",
                uid=uid,
                displayed=True,
                suppressed="",
                simulated=False,
                connection="subscribed",
                detail="",
            )
            controller.queue.push(notice, call=False, history_id=history_id)
        self.assertLessEqual(controller.queue.pending_count(), 4)
        self.assertTrue(any(
            item["suppressed"] == "queue-full" for item in controller.queue.history()
        ))
        duplicate = BoardNotice(
            source="iphone",
            uid=1,
            label="NOTIFICATION",
            line="NOTIFICATION",
            accent=(1, 2, 3),
            icon="generic",
            simulated=False,
            enqueued_at=1,
            duration=5,
        )
        self.assertEqual(controller.queue.push(duplicate, call=False, history_id=9), "duplicate")
        controller.queue.expire(1000)
        self.assertEqual(controller.queue.pending_count(), 0)

    def test_flood_suppresses_messages_and_disabled_clears_memory(self):
        controller.use_for_tests(privacy="private")
        for uid in range(6):
            controller.ingest_source_bytes(_source(100 + uid, category=4))
        self.assertTrue(any(
            item["suppressed"] == "flood" for item in controller.status()["history"]
        ))
        self.assertGreater(controller.status()["received_count"], 0)
        controller.sync_config(IPhoneSettings(enabled=False))
        self.assertFalse(controller.enabled)
        self.assertFalse(controller.worker_running())
        self.assertIsNone(controller.frame(0))
        self.assertEqual(controller.status()["history"], [])
        self.assertEqual(controller.status()["summary"], "Disabled")
        self.assertEqual(controller.simulate("message"), "Turn on iPhone notifications first.")

    def test_paired_is_not_reported_as_receiving(self):
        controller.use_for_tests()
        controller.dependencies_ok = True
        controller.bluez_available = True
        controller.adapter_present = True
        controller.adapter_powered = True
        controller.paired_address = "AA:BB:CC:DD:EE:FF"
        controller.paired_name = "iPhone"
        status = controller.status()
        self.assertTrue(status["paired"])
        self.assertFalse(status["connected"])
        self.assertFalse(status["ancs_ready"])
        self.assertEqual(status["summary"], "Paired, iPhone not connected")
        controller.mark_subscribed()
        self.assertTrue(controller.status()["ancs_ready"])
        self.assertEqual(controller.status()["summary"], "Receiving notifications")
        controller.mark_down(0, expected=False)
        status = controller.status()
        self.assertFalse(status["ancs_ready"])
        self.assertEqual(status["reconnect_attempts"], 1)
        self.assertEqual(status["reconnect_phase"], "reconnecting")
        for step in range(1, 10):
            controller.mark_down(step * 100, expected=False)
        self.assertEqual(controller.link.phase, "gave_up")
        self.assertEqual(controller.reconnect_phone(), "")
        self.assertEqual(controller.link.attempts, 0)

    def test_link_backoff_and_expected_disconnect(self):
        self.assertLess(backoff_seconds(1), backoff_seconds(2))
        self.assertEqual(backoff_seconds(8), 30)
        self.assertFalse(should_drop_unusable_link(
            connected=True, pairing=False, gatt_live=True,
            stalled_for=30, attempts=0,
        ))
        self.assertFalse(should_drop_unusable_link(
            connected=True, pairing=True, gatt_live=False,
            stalled_for=30, attempts=0,
        ))
        self.assertFalse(should_drop_unusable_link(
            connected=True, pairing=False, gatt_live=False,
            stalled_for=11, attempts=0,
        ))
        self.assertTrue(should_drop_unusable_link(
            connected=True, pairing=False, gatt_live=False,
            stalled_for=12, attempts=0,
        ))
        self.assertFalse(should_drop_unusable_link(
            connected=True, pairing=False, gatt_live=False,
            stalled_for=60, attempts=3,
        ))
        link = LinkSupervisor()
        link.on_subscribed()
        self.assertEqual(link.on_transport_down(1, expected=True), "idle")
        self.assertEqual(link.attempts, 0)
        summary = describe_link(
            enabled=True,
            bluez_available=True,
            adapter_present=True,
            adapter_powered=True,
            pairing=False,
            paired=True,
            connected=False,
            ancs_discovered=False,
            notification_source=False,
            data_source=False,
            phase="idle",
        )
        self.assertNotEqual(summary, "Receiving notifications")

    def test_renderer_scroll_and_fallback(self):
        self.assertEqual(board_text("José 👍"), "JOSÉ")
        self.assertEqual(board_text("Hi 👍"), "HI")
        job = RenderJob(
            label="MESSAGES",
            line="A" * 80,
            accent=(52, 199, 89),
            icon="message",
            started=0,
            identity=("notice", "simulation", 1),
        )
        early = render_notice(job, 0)
        later = render_notice(job, 1.2)
        self.assertEqual(early.size, (384, 32))
        self.assertNotEqual(early.tobytes(), later.tobytes())
        short = RenderJob(
            label="MAIL",
            line="HI",
            accent=(0, 120, 212),
            icon="mail",
            started=0,
            identity=("notice", "simulation", 2),
        )
        self.assertEqual(render_notice(short, 0).tobytes(), render_notice(short, 3).tobytes())
        with patch(
            "experimental.iphone_notifications.renderer.print_gfx_5x7",
            side_effect=RuntimeError("font"),
        ):
            fallback = render_notice(job, 0)
        self.assertEqual(fallback.size, (384, 32))
        self.assertNotEqual(fallback.getpixel((0, 0)), (0, 0, 0))
        shown = present(IncomingNotification(
            source=SOURCE_SIMULATION,
            uid=1,
            event="added",
            category_id=CATEGORY_INCOMING_CALL,
            app_id="com.apple.mobilephone",
            title="John Smith",
            simulated=True,
        ), "private")
        self.assertEqual(shown.label, "INCOMING CALL")
        self.assertNotIn("John", shown.line)

    def test_notice_priority_stays_under_alerts(self):
        self.assertGreater(PRIORITY_SYSTEM, PRIORITY_ALERT)
        self.assertGreater(PRIORITY_ALERT, PRIORITY_NOTICE)
        self.assertGreater(PRIORITY_NOTICE, PRIORITY_TRANSITION)
        director = DisplayDirector()
        image = Image.new("RGB", (384, 32), (0, 0, 0))
        director.show(
            image,
            ("notice", 1),
            now=0,
            settings={"animations": {"preset": "off"}},
        )
        self.assertEqual(board_priority(), PRIORITY_NOTICE)
        director.show(
            image,
            ("alert", "game"),
            now=1,
            settings={"animations": {"preset": "off"}},
        )
        self.assertEqual(board_priority(), PRIORITY_ALERT)

    def test_settings_default_off_and_do_not_store_messages(self):
        self.assertFalse(normalize({}).enabled)
        self.assertEqual(normalize({}).privacy, "private")
        self.assertTrue(normalize({}).allow_all_apps)
        self.assertEqual(
            normalize({
                "allow_all_apps": False,
                "allowed_apps": ["espn", "nope", "x"],
            }).allowed_apps,
            ("x", "espn"),
        )
        self.assertEqual(normalize({"privacy": "nope"}).privacy, "private")
        self.assertEqual(normalize({"duration_seconds": 99}).duration_seconds, 30)
        self.assertEqual(normalize({"paired_address": "not-a-mac"}).paired_address, "")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "settings.json"
            path.write_text("{}\n", encoding="utf-8")
            with (
                patch("common.settings.SETTINGS_DIR", root),
                patch("common.settings.SETTINGS_FILE", path),
            ):
                clear_settings_cache()
                save_iphone_settings({
                    "enabled": True,
                    "privacy": "standard",
                    "duration_seconds": 8,
                    "message": "secret code 123456",
                    "title": "Hello",
                })
                clear_settings_cache()
                loaded = load_iphone_settings()
                text = path.read_text(encoding="utf-8")
        self.assertTrue(loaded.enabled)
        self.assertEqual(loaded.privacy, "standard")
        self.assertEqual(loaded.duration_seconds, 8)
        self.assertNotIn("secret", text)
        self.assertNotIn("123456", text)
        self.assertNotIn("Hello", text)

    def test_worker_starts_only_while_enabled(self):
        self.assertFalse(controller.worker_running())

        def fake(stop_event, ctrl):
            ctrl.note_dependencies(True, "")
            stop_event.wait()

        with patch(
            "experimental.iphone_notifications.bluetooth.run_bluez",
            side_effect=fake,
        ):
            controller.sync_config(IPhoneSettings(enabled=True))
            self.assertTrue(controller.worker_running())
            controller.sync_config(IPhoneSettings(enabled=False))
        self.assertFalse(controller.worker_running())

    def test_iphone_card_is_on_the_settings_page(self):
        html = developer_section_html({"developer": {}})
        self.assertIn("Connect iPhone", html)
        self.assertIn("Show iPhone notifications", html)
        self.assertIn("Allow all notifications", html)
        self.assertIn("Instagram", html)
        self.assertIn(">X<", html)
        self.assertIn("ESPN", html)
        self.assertIn("Messages", html)
        self.assertNotIn("Experimental", html)
        self.assertNotIn("simulated", html.lower())

        def page(settings, role):
            user = {"id": "1", "role": role, "username": "owner"}
            with appmod.app.test_request_context("/settings"):
                with patch.object(appmod, "get_settings", return_value=settings), \
                     patch.object(appmod, "current_user", return_value=user), \
                     patch.object(appmod, "has_users", return_value=True), \
                     patch.object(appmod, "list_users", return_value=[user]):
                    return appmod.settings_page.__wrapped__()

        for role in ("root", "user"):
            shown = page({}, role)
            self.assertIn("Connect iPhone", shown)
            self.assertNotIn("Experimental — iPhone Notifications", shown)

    def test_endpoints_require_an_unlocked_root_developer(self):
        def call(path, method, role, unlocked, payload=None):
            user = None if role is None else {
                "id": "1",
                "role": role,
                "username": "owner",
            }
            def respond(result):
                if isinstance(result, tuple):
                    response = result[0]
                    response.status_code = result[1]
                    return response
                return result

            with appmod.app.test_request_context(path, method=method, json=payload):
                with patch.object(appmod, "has_users", return_value=True), \
                     patch.object(appmod, "current_user", return_value=user), \
                     patch.object(appmod, "get_settings", return_value={"developer_unlocked": unlocked}):
                    endpoint = path.rsplit("/", 1)[-1]
                    names = {
                        "status": "iphone_notification_status",
                        "simulate": "iphone_notification_simulate",
                        "start": "iphone_notification_pair",
                    }
                    return respond(appmod.app.view_functions[names[endpoint]]())

        guest = call("/api/iphone-notifications/status", "GET", None, False)
        self.assertEqual(guest.status_code, 302)
        self.assertIn("/login", guest.location)

        allowed = call(
            "/api/iphone-notifications/status",
            "GET",
            "user",
            False,
        )
        self.assertEqual(allowed.status_code, 200)
        body = allowed.get_json()
        self.assertFalse(body["status"]["ancs_ready"])
        self.assertFalse(body["status"]["enabled"])
        simulated = call(
            "/api/iphone-notifications/simulate",
            "POST",
            "root",
            True,
            {"kind": "message"},
        )
        self.assertEqual(simulated.status_code, 409)
        self.assertNotIn("Hey", json.dumps(simulated.get_json()))


class BluetoothPackageTests(unittest.TestCase):
    def test_a_missing_import_installs_packages_and_retries(self):
        from experimental.iphone_notifications import bluetooth

        serve = Mock()
        calls = {"count": 0}

        def load():
            calls["count"] += 1
            if calls["count"] == 1:
                raise ModuleNotFoundError("gi")
            return serve

        stop = Mock()
        controller = Mock()
        with patch.object(bluetooth, "_load_serve", side_effect=load), \
             patch.object(
                 bluetooth,
                 "ensure_bluetooth_packages",
                 return_value=True,
             ) as install:
            bluetooth.run_bluez(stop, controller)

        install.assert_called_once()
        serve.assert_called_once_with(stop, controller)
        controller.note_dependencies.assert_not_called()
        stop.wait.assert_not_called()

    def test_a_failed_install_keeps_the_board_running(self):
        from experimental.iphone_notifications import bluetooth

        stop = Mock()
        controller = Mock()
        with patch.object(
            bluetooth,
            "_load_serve",
            side_effect=ModuleNotFoundError("gi"),
        ), patch.object(
            bluetooth,
            "ensure_bluetooth_packages",
            return_value=False,
        ):
            bluetooth.run_bluez(stop, controller)

        controller.note_dependencies.assert_called_once()
        self.assertFalse(controller.note_dependencies.call_args.args[0])
        self.assertIn("python3-gi", controller.note_dependencies.call_args.args[1])
        stop.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
