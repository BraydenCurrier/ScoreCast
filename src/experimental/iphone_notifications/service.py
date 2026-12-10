"""In-memory iPhone notification session.

The display loop only asks this module for the current frame. Bluetooth
I/O, when the feature is enabled, runs on a separate thread.
"""

from __future__ import annotations

import queue
import threading
import time

from experimental.iphone_notifications.ancs import AncsEngine
from experimental.iphone_notifications.apps import allows_app, app_for_bundle
from experimental.iphone_notifications.link import LinkSupervisor, describe_link
from experimental.iphone_notifications.models import (
    CATEGORY_INCOMING_CALL,
    SOURCE_IPHONE,
    IncomingNotification,
    category_label,
)
from experimental.iphone_notifications.parser import (
    ATTR_APP_ID,
    ATTR_MESSAGE,
    ATTR_SUBTITLE,
    ATTR_TITLE,
    ParseError,
    decode_text,
)
from experimental.iphone_notifications.privacy import known_app_ids, looks_sensitive, present
from experimental.iphone_notifications.queue import BoardNotice, NoticeQueue
from experimental.iphone_notifications.renderer import RenderJob, RenderedNotice, render_notice
from experimental.iphone_notifications.settings import (
    IPhoneSettings,
    load_iphone_settings,
    privacy_rank,
    save_iphone_settings,
)
from experimental.iphone_notifications.simulate import build_simulations

PAIRING_SECONDS = 120


def safe_event_log(event: str, uid: int, category: int, simulated: bool, suppressed: str) -> str:
    """One journal line with no notification text."""

    reason = suppressed or "-"
    if reason not in {
        "-",
        "sensitive",
        "pre-existing",
        "duplicate",
        "flood",
        "queue-full",
        "expired",
        "removed",
        "led-off",
        "incomplete",
        "full",
    }:
        reason = "filtered"
    return (
        f"iPhone notification uid={int(uid)} category={int(category)} "
        f"event={event} simulated={int(bool(simulated))} suppressed={reason}"
    )


class Controller:
    def __init__(self):
        self._lock = threading.RLock()
        self._worker_lock = threading.Lock()
        self._commands: queue.Queue = queue.Queue(maxsize=32)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.queue = NoticeQueue()
        self.engine = AncsEngine()
        self.link = LinkSupervisor()
        self._awaiting: dict[int, IncomingNotification] = {}
        self._sim = 0
        self._logged_preexisting = False
        self.enabled = False
        self.display_on_led = True
        self.privacy = "private"
        self.duration = 5
        self.paired_address = ""
        self.paired_name = ""
        self.allow_all_apps = True
        self.allowed_apps: tuple[str, ...] = ()
        self.adapter_present = False
        self.adapter_powered = False
        self.bluez_available = False
        self.bluez_version = ""
        self.dependencies_ok: bool | None = None
        self.pairing = False
        self.pairing_deadline = 0.0
        self.connected = False
        self.ancs_discovered = False
        self.notification_source = False
        self.data_source = False
        self.authorization = "unknown"
        self.received_count = 0
        self.last_received_at: float | None = None
        self.last_error = ""

    def use_for_tests(self, **kwargs) -> None:
        from experimental.iphone_notifications.settings import normalize

        raw = {
            "enabled": True,
            "display_on_led": True,
            "privacy": "private",
            "duration_seconds": 5,
        }
        raw.update(kwargs)
        with self._lock:
            self._apply_locked(normalize(raw))

    def reset_for_tests(self) -> None:
        self.stop_worker()
        with self._lock:
            self.enabled = False
            self.display_on_led = True
            self.privacy = "private"
            self.duration = 5
            self.paired_address = ""
            self.paired_name = ""
            self.allow_all_apps = True
            self.allowed_apps = ()
            self._clear_runtime_locked()

    def worker_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def link_wanted(self) -> bool:
        """Keep the shared radio up when either iPhone feature needs it."""

        if self.enabled:
            return True
        try:
            from experimental.music.service import controller as music
        except Exception:
            return False
        return bool(music.settings.enabled)

    def sync_config(self, cfg: IPhoneSettings) -> None:
        with self._lock:
            previous = self.privacy
            self._apply_locked(cfg)
            enabled = self.enabled
            if privacy_rank(self.privacy) < privacy_rank(previous):
                self.queue.scrub_details(self.privacy)
        if not enabled:
            with self._lock:
                self.queue.clear()
                self.engine.reset()
                self._awaiting.clear()
            if not self.link_wanted():
                self.stop_worker()
                with self._lock:
                    self._clear_runtime_locked()
                    self.enabled = False
            return
        self.start_worker()

    def _apply_locked(self, cfg: IPhoneSettings) -> None:
        self.enabled = bool(cfg.enabled)
        self.display_on_led = bool(cfg.display_on_led)
        self.privacy = cfg.privacy
        self.duration = int(cfg.duration_seconds)
        self.paired_address = cfg.paired_address
        self.paired_name = cfg.paired_name
        self.allow_all_apps = bool(cfg.allow_all_apps)
        self.allowed_apps = tuple(cfg.allowed_apps)

    def _clear_runtime_locked(self) -> None:
        self.queue.clear()
        self.engine.reset()
        self._awaiting.clear()
        self.link = LinkSupervisor()
        self.connected = False
        self.ancs_discovered = False
        self.notification_source = False
        self.data_source = False
        self.authorization = "unknown"
        self.pairing = False
        self.pairing_deadline = 0.0
        self.received_count = 0
        self.last_received_at = None
        self.last_error = ""
        self._logged_preexisting = False
        self._sim = 0
        self.adapter_present = False
        self.adapter_powered = False
        self.bluez_available = False
        self.bluez_version = ""
        self.dependencies_ok = None
        while True:
            try:
                self._commands.get_nowait()
            except queue.Empty:
                break

    def start_worker(self) -> None:
        with self._worker_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = threading.Event()
            thread = threading.Thread(
                target=_worker,
                args=(self._stop,),
                name="iphone-notifications",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def stop_worker(self, timeout: float = 2.0) -> None:
        thread = self._thread
        if thread is None:
            return
        self._stop.set()
        self._submit(("stop",))
        thread.join(timeout)
        if not thread.is_alive():
            self._thread = None

    def _submit(self, command: tuple) -> None:
        try:
            self._commands.put_nowait(command)
        except queue.Full:
            self.note_error("Bluetooth command queue is full")

    def pop_command(self):
        try:
            return self._commands.get_nowait()
        except queue.Empty:
            return None

    def note_error(self, message: str, log: bool = False) -> None:
        text = " ".join(str(message or "").split())[:180]
        with self._lock:
            self.last_error = text
        if log and text:
            try:
                from common.error_log import record_error

                record_error("IPHONE-BT", text, source="iphone")
            except Exception:
                pass

    def note_dependencies(self, ok: bool, message: str) -> None:
        with self._lock:
            self.dependencies_ok = bool(ok)
            self.bluez_available = bool(ok)
            if message:
                self.last_error = " ".join(message.split())[:180]
            elif ok and self.last_error.startswith("Install bluez"):
                self.last_error = ""

    def update_radio(self, **kwargs) -> None:
        allowed = {
            "adapter_present",
            "adapter_powered",
            "bluez_available",
            "bluez_version",
            "pairing",
        }
        with self._lock:
            for key, value in kwargs.items():
                if key in allowed:
                    setattr(self, key, value)

    def remember_bond(self, address: str, name: str) -> None:
        try:
            saved = save_iphone_settings({
                "paired_address": address,
                "paired_name": name,
            })
        except Exception:
            self.note_error("Could not save the paired iPhone")
            return
        with self._lock:
            self.paired_address = saved.paired_address
            self.paired_name = saved.paired_name

    def mark_subscribed(self) -> None:
        with self._lock:
            self.link.on_subscribed()
            self._mirror_link()
            if self.last_error.startswith("Stopped reconnecting"):
                self.last_error = ""

    def mark_services(self, has_ancs: bool, subscribed: bool) -> None:
        with self._lock:
            self.link.on_services(bool(has_ancs), bool(subscribed))
            self._mirror_link()

    def mark_characteristic(self, kind: str, ok: bool) -> None:
        with self._lock:
            if kind == "notification":
                self.link.notification_source = bool(ok)
                self.notification_source = bool(ok)
            elif kind == "data":
                self.link.data_source = bool(ok)
                self.data_source = bool(ok)
            if self.notification_source and self.data_source and self.ancs_discovered:
                self.link.on_subscribed()
                self._mirror_link()

    def retry_due(self, now: float) -> bool:
        with self._lock:
            return self.link.retry_due(float(now))

    def mark_down(self, now: float, expected: bool) -> str:
        with self._lock:
            phase = self.link.on_transport_down(float(now), expected=expected)
            self._mirror_link()
            self._logged_preexisting = False
            self.engine.reset()
            self._awaiting.clear()
            if phase == "gave_up":
                self.last_error = (
                    "Stopped reconnecting after several attempts. "
                    "Use Reconnect to try again."
                )
        try:
            from experimental.music.service import note_bluetooth

            note_bluetooth(
                connected=False,
                ams_update=False,
                ams_attribute=False,
                ams_remote=False,
            )
        except Exception:
            pass
        return phase

    def _mirror_link(self) -> None:
        self.connected = self.link.connected
        self.ancs_discovered = self.link.ancs_discovered
        self.notification_source = self.link.notification_source
        self.data_source = self.link.data_source
        self.authorization = self.link.authorization

    def mark_authorization(self, value: str) -> None:
        if value not in {"unknown", "pending", "authorized", "denied"}:
            return
        with self._lock:
            self.authorization = value
            self.link.authorization = value

    def start_pairing(self) -> str:
        with self._lock:
            if not self.link_wanted():
                return "Turn on iPhone notifications or Now Playing first."
            if self.dependencies_ok is False:
                return self.last_error or "Bluetooth support is not available."
            self.pairing = True
            self.pairing_deadline = time.monotonic() + PAIRING_SECONDS
        self._submit(("pairing_start",))
        return ""

    def stop_pairing(self) -> str:
        with self._lock:
            if not self.link_wanted():
                return "Turn on iPhone notifications or Now Playing first."
            self.pairing = False
            self.pairing_deadline = 0.0
        self._submit(("pairing_stop",))
        return ""

    def disconnect_phone(self) -> str:
        with self._lock:
            if not self.link_wanted():
                return "Turn on iPhone notifications or Now Playing first."
        self._submit(("disconnect",))
        return ""

    def forget_phone(self) -> str:
        with self._lock:
            if not self.link_wanted():
                return "Turn on iPhone notifications or Now Playing first."
            self.pairing = False
        address = self.paired_address
        self.remember_bond("", "")
        self._submit(("forget", address))
        return ""

    def refresh_media(self) -> None:
        """Republish the advert. Reconnect if a phone is already up so it can see Now Playing."""

        with self._lock:
            paired = bool(self.paired_address)
            connected = bool(self.connected)
        if not paired:
            self.start_pairing()
            return
        # Keep the live link. Dropping it does not make the iPhone send the song.
        self._submit(("refresh_advert", False))
        del connected

    def reconnect_phone(self) -> str:
        with self._lock:
            if not self.link_wanted():
                return "Turn on iPhone notifications or Now Playing first."
            self.link.reset_attempts()
            if self.last_error.startswith("Stopped reconnecting"):
                self.last_error = ""
        self._submit(("reconnect",))
        return ""

    def clear_history(self) -> None:
        self.queue.clear_history()

    def tick(self, now: float) -> None:
        if not self.enabled:
            return
        try:
            self.queue.expire(float(now))
        except Exception:
            return

    def frame(self, now: float) -> RenderedNotice | None:
        if not self.enabled or not self.display_on_led:
            return None
        snap = self.queue.snapshot(float(now))
        if snap is None:
            return None
        label, line, accent, icon, started, identity = snap
        image = render_notice(
            RenderJob(
                label=label,
                line=line,
                accent=accent,
                icon=icon,
                started=started,
                identity=identity,
            ),
            float(now),
        )
        return RenderedNotice(image=image, identity=identity, accent=accent)

    def pop_control_packet(self, now: float, *, ready: bool) -> bytes | None:
        if not ready:
            return None
        return self.engine.pop_packet(float(now))

    def poll_protocol(self, now: float) -> None:
        info = self.engine.timeout(float(now))
        if info and info.get("kind") == "notification":
            self._incomplete(info.get("uid"))

    def fail_write(self) -> None:
        info = self.engine.fail_inflight()
        if info and info.get("kind") == "notification":
            self._incomplete(info.get("uid"))

    def ingest_source_bytes(self, data: bytes) -> None:
        if not self.enabled:
            return
        try:
            event = self.engine.parse_source(data)
        except ParseError:
            self.note_error("Malformed ANCS notification")
            return
        self._on_source(event)

    def ingest_data_bytes(self, data: bytes) -> None:
        if not self.enabled:
            return
        kind, parsed = self.engine.on_data(data)
        if kind == "bad":
            self.note_error("Malformed ANCS attribute data")
            if parsed and parsed.get("kind") == "notification":
                self._incomplete(parsed.get("uid"))
            return
        if kind == "notification" and parsed:
            self._on_attributes(parsed)
        elif kind == "app" and parsed:
            self._on_app(parsed)

    def simulate(self, kind: str) -> str:
        if not self.enabled:
            return "Turn on iPhone notifications first."
        with self._lock:
            first = self._sim + 1
            notes = build_simulations(kind, first)
            if notes is None:
                return "Unknown simulated notification."
            self._sim = first + len(notes) - 1
        for note in notes:
            self._present(note, "simulated")
        return ""

    def status(self) -> dict:
        with self._lock:
            pairing_left = 0
            if self.pairing and self.pairing_deadline:
                pairing_left = max(0, int(self.pairing_deadline - time.monotonic()))
            last = None
            if self.last_received_at:
                last = time.strftime("%H:%M:%S", time.localtime(self.last_received_at))
            if self.enabled and self.dependencies_ok is None and self.worker_running():
                summary = "Starting Bluetooth"
            else:
                summary = describe_link(
                    enabled=self.enabled,
                    bluez_available=self.bluez_available or self.dependencies_ok is not False,
                    adapter_present=self.adapter_present,
                    adapter_powered=self.adapter_powered,
                    pairing=self.pairing,
                    paired=bool(self.paired_address),
                    connected=self.connected,
                    ancs_discovered=self.ancs_discovered,
                    notification_source=self.notification_source,
                    data_source=self.data_source,
                    phase=self.link.phase,
                )
            if self.enabled and self.dependencies_ok is False:
                summary = "BlueZ is unavailable"
            ancs_ready = bool(
                self.connected and self.notification_source and self.data_source
            )
            return {
                "enabled": self.enabled,
                "display_on_led": self.display_on_led,
                "privacy": self.privacy,
                "duration_seconds": self.duration,
                "allow_all_apps": bool(self.allow_all_apps),
                "allowed_apps": list(self.allowed_apps),
                "adapter_present": bool(self.adapter_present),
                "adapter_powered": bool(self.adapter_powered),
                "bluez_available": bool(self.bluez_available),
                "bluez_version": self.bluez_version,
                "pairing": bool(self.pairing),
                "pairing_seconds_left": pairing_left,
                "paired": bool(self.paired_address),
                "paired_name": self.paired_name,
                "paired_address": self.paired_address,
                "connected": bool(self.connected),
                "ancs_discovered": bool(self.ancs_discovered),
                "notification_source": bool(self.notification_source),
                "data_source": bool(self.data_source),
                "ancs_ready": ancs_ready,
                "authorization": self.authorization,
                "summary": summary,
                "last_received_at": last,
                "received_count": int(self.received_count),
                "reconnect_attempts": int(self.link.attempts),
                "reconnect_phase": self.link.phase,
                "last_error": self.last_error,
                "worker_running": self.worker_running(),
                "history": self.queue.history(),
            }

    def _connection_name(self) -> str:
        if self.notification_source and self.data_source:
            return "subscribed"
        if self.connected:
            return "connected"
        if self.paired_address:
            return "paired"
        return "idle"

    def _on_source(self, event) -> None:
        connection = self._connection_name()
        if event.event == "removed":
            self.queue.remove(SOURCE_IPHONE, event.uid, reason="removed")
            self._awaiting.pop(event.uid, None)
            self._record(
                app=category_label(event.category_id),
                event="removed",
                uid=event.uid,
                category=event.category_id,
                displayed=False,
                suppressed="removed",
                simulated=False,
                connection=connection,
                detail="",
            )
            return
        if event.pre_existing:
            self._record(
                app=category_label(event.category_id),
                event=event.event,
                uid=event.uid,
                category=event.category_id,
                displayed=False,
                suppressed="pre-existing",
                simulated=False,
                connection=connection,
                detail="",
            )
            if not self._logged_preexisting:
                self._logged_preexisting = True
                print("iPhone notifications: skipping notifications already on the phone")
            return
        now = time.monotonic()
        if event.event == "added" and (
            self.queue.has(SOURCE_IPHONE, event.uid)
            or self.queue.recently_finished(SOURCE_IPHONE, event.uid, now)
        ):
            self._record(
                app=category_label(event.category_id),
                event="added",
                uid=event.uid,
                category=event.category_id,
                displayed=False,
                suppressed="duplicate",
                simulated=False,
                connection=connection,
                detail="",
            )
            return
        note = IncomingNotification(
            source=SOURCE_IPHONE,
            uid=event.uid,
            event=event.event,
            category_id=event.category_id,
        )
        if self.allow_all_apps and self.privacy == "private":
            if event.event == "modified" and not self.queue.has(SOURCE_IPHONE, event.uid):
                self._record(
                    app=category_label(event.category_id),
                    event="modified",
                    uid=event.uid,
                    category=event.category_id,
                    displayed=False,
                    suppressed="",
                    simulated=False,
                    connection=connection,
                    detail="",
                )
                return
            self._present(note, connection)
            return
        if event.event == "modified" and not self.queue.has(SOURCE_IPHONE, event.uid):
            if self.queue.recently_finished(SOURCE_IPHONE, event.uid, now):
                self._record(
                    app=category_label(event.category_id),
                    event="modified",
                    uid=event.uid,
                    category=event.category_id,
                    displayed=False,
                    suppressed="duplicate",
                    simulated=False,
                    connection=connection,
                    detail="",
                )
                return
        self._awaiting[event.uid] = note
        if not self.engine.request_notification(event.uid, self.privacy, self.allow_all_apps):
            self._awaiting.pop(event.uid, None)
            if self.allow_all_apps:
                self._present(note, connection)
            else:
                self._filtered(note, connection)

    def _on_attributes(self, parsed: dict) -> None:
        try:
            uid = int(parsed.get("uid"))
        except (TypeError, ValueError):
            self.note_error("Malformed ANCS attribute data")
            return
        note = self._awaiting.pop(uid, None)
        if note is None:
            return
        attributes = parsed.get("attributes") or {}
        note.app_id = decode_text(attributes.get(ATTR_APP_ID, b""))
        note.title = decode_text(attributes.get(ATTR_TITLE, b""))
        note.subtitle = decode_text(attributes.get(ATTR_SUBTITLE, b""))
        note.message = decode_text(attributes.get(ATTR_MESSAGE, b""))
        allowed = allows_app(note.app_id, self.allow_all_apps, self.allowed_apps)
        if allowed:
            self._present(note, self._connection_name())
            if self.privacy != "private" and note.app_id:
                self.engine.request_app_name(note.app_id, known_app_ids())
        else:
            self._filtered(note, self._connection_name())
        note.title = ""
        note.subtitle = ""
        note.message = ""

    def _on_app(self, parsed: dict) -> None:
        app_id = str(parsed.get("app_id") or "")
        name = str(parsed.get("name") or "")
        if looks_sensitive(name, "", ""):
            return
        cleaned = " ".join(name.split())[:32]
        if not app_id or not cleaned:
            return
        self.engine.app_names[app_id.lower()] = cleaned
        if self.privacy == "private":
            return
        self.queue.relabel(app_id, cleaned.upper())

    def _incomplete(self, uid) -> None:
        try:
            number = int(uid)
        except (TypeError, ValueError):
            return
        note = self._awaiting.pop(number, None)
        if note is None:
            return
        if not self.allow_all_apps:
            self._filtered(note, self._connection_name())
            return
        self._present(note, self._connection_name(), extra_suppressed="incomplete")

    def _filtered(self, note: IncomingNotification, connection: str) -> None:
        """Drop a notification from an app the customer did not allow."""

        app = app_for_bundle(note.app_id)
        label = app.board_label if app is not None else category_label(note.category_id)
        self._record(
            app=label,
            event=note.event,
            uid=note.uid,
            category=note.category_id,
            displayed=False,
            suppressed="filtered",
            simulated=note.simulated,
            connection=connection,
            detail="",
        )

    def _present(self, note: IncomingNotification, connection: str, extra_suppressed: str = "") -> None:
        if not allows_app(note.app_id, self.allow_all_apps, self.allowed_apps):
            self._filtered(note, connection)
            return
        shown = present(note, self.privacy)
        suppressed = shown.suppressed or extra_suppressed
        now = time.monotonic()
        if self.queue.has(note.source, note.uid):
            self.queue.update(
                note.source,
                note.uid,
                label=shown.label,
                line=shown.line,
                app=shown.app,
                detail="" if suppressed == "sensitive" else shown.detail,
            )
            return
        if not self.display_on_led:
            self._record(
                app=shown.app,
                event=note.event,
                uid=note.uid,
                category=note.category_id,
                displayed=False,
                suppressed="led-off",
                simulated=note.simulated,
                connection=connection,
                detail="",
            )
            self._count_received(note, "led-off")
            return
        history_id = self._record(
            app=shown.app,
            event=note.event,
            uid=note.uid,
            category=note.category_id,
            displayed=True,
            suppressed=suppressed,
            simulated=note.simulated,
            connection=connection,
            detail="" if suppressed else shown.detail,
        )
        notice = BoardNotice(
            source=note.source,
            uid=note.uid,
            label=shown.label,
            line=shown.line,
            accent=shown.accent,
            icon=shown.icon,
            simulated=note.simulated,
            enqueued_at=now,
            duration=float(self.duration),
            app_id=note.app_id if self.privacy != "private" else "",
            history_id=history_id,
        )
        result = self.queue.push(
            notice,
            call=note.category_id == CATEGORY_INCOMING_CALL,
            history_id=history_id,
        )
        if result != "queued":
            self.queue.revise(
                history_id,
                displayed=False,
                suppressed=result,
                detail="",
            )
            self._count_received(note, result)
            return
        self._count_received(note, "queued")

    def _count_received(self, note: IncomingNotification, result: str) -> None:
        if note.simulated or note.event != "added" or result == "duplicate":
            return
        with self._lock:
            self.received_count += 1
            self.last_received_at = time.time()

    def _record(self, **kwargs) -> int:
        category = kwargs.pop("category")
        if kwargs.get("suppressed") != "pre-existing":
            print(safe_event_log(
                kwargs.get("event", ""),
                kwargs.get("uid", 0),
                category,
                kwargs.get("simulated", False),
                kwargs.get("suppressed", ""),
            ))
        kwargs.setdefault(
            "source_label",
            "Simulated" if kwargs.get("simulated") else "iPhone",
        )
        return self.queue.record(**kwargs)


controller = Controller()


def _worker(stop_event: threading.Event) -> None:
    try:
        from experimental.iphone_notifications import bluetooth

        bluetooth.run_bluez(stop_event, controller)
    except Exception:
        controller.note_error("Bluetooth worker stopped", log=True)


def sync_iphone_notifications(settings=None) -> None:
    try:
        controller.sync_config(load_iphone_settings(settings))
    except Exception:
        controller.note_error("iPhone notification settings could not be applied")


def tick_iphone_notifications(now: float) -> None:
    controller.tick(now)


def iphone_notification_frame(now: float):
    try:
        return controller.frame(now)
    except Exception:
        return None
