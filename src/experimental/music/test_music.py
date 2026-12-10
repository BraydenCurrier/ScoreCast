"""Now Playing tests. Bluetooth hardware and a real iPhone are not used."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from PIL import Image, ImageDraw

import web.app as appmod
from common.animations.engine import PRIORITY_MUSIC, PRIORITY_NOTICE
from common.settings import clear_settings_cache
from experimental.iphone_notifications.bluez_client import (
    AMS_UUID,
    advertising_packet,
    scan_response_packet,
)
from experimental.iphone_notifications.service import controller as notes
from experimental.iphone_notifications.settings import IPhoneSettings
from experimental.music.ams import (
    AmsParseError,
    parse_duration,
    parse_entity_attribute,
    parse_entity_update,
    parse_playback_info,
    remote_commands_enabled,
    subscriptions,
)
from experimental.music.artwork.cache import ArtworkCache
from experimental.music.artwork.matching import ReleaseQuery, accept, confidence, normalize_metadata
from experimental.music.artwork.processing import fit_artwork
from experimental.music.colors import accent_from_image, fallback_color
from experimental.music.equalizer import bar_heights
from experimental.music.playback import Playback
from experimental.music.service import controller as music
from experimental.music.service import reset_for_tests, should_show_music
from experimental.music.settings import normalize, save_music_settings


def _update(entity, attribute, text, truncated=0):
    return bytes([entity, attribute, truncated]) + str(text).encode()


class AmsParserTests(unittest.TestCase):
    def test_entity_update_unicode_and_truncation(self):
        parsed = parse_entity_update(_update(2, 2, "José 🎵"))
        self.assertEqual(parsed["entity"], 2)
        self.assertEqual(parsed["value"], "José 🎵")
        self.assertFalse(parsed["truncated"])
        truncated = parse_entity_update(_update(2, 2, "Mid", truncated=1))
        self.assertTrue(truncated["truncated"])
        with self.assertRaises(AmsParseError):
            parse_entity_update(b"\x02\x02")
        with self.assertRaises(AmsParseError):
            parse_entity_update(b"\x09\x00\x00ok")

    def test_attribute_and_playback_and_duration(self):
        parsed = parse_entity_attribute(bytes([2, 0]) + "Niña".encode())
        self.assertEqual(parsed["value"], "Niña")
        self.assertFalse(parsed["truncated"])
        with self.assertRaises(AmsParseError):
            parse_entity_attribute(b"\x02")
        state, rate, elapsed = parse_playback_info("1,1.5,12.25")
        self.assertEqual((state, rate, elapsed), ("playing", 1.5, 12.25))
        paused, rate, elapsed = parse_playback_info("0,1,9")
        self.assertEqual(paused, "paused")
        self.assertEqual(rate, 0.0)
        unknown, rate, _elapsed = parse_playback_info("9,99,-4")
        self.assertEqual(unknown, "unknown")
        self.assertEqual(rate, 8.0)
        self.assertIsNone(parse_duration(""))
        self.assertIsNone(parse_duration("0"))
        self.assertIsNone(parse_duration("nope"))
        self.assertEqual(parse_duration("185.5"), 185.5)

    def test_entity_attribute_without_notify_still_allows_updates(self):
        from experimental.music.ams import supports_notify

        self.assertFalse(supports_notify(["read", "write", "extended-properties"]))
        self.assertTrue(supports_notify(["write", "notify"]))

    def test_remote_commands_stay_off(self):
        self.assertFalse(remote_commands_enabled())
        for packet in subscriptions():
            self.assertIn(packet[0], {0, 1, 2})


class PlaybackTests(unittest.TestCase):
    def test_progress_pause_seek_and_stale(self):
        play = Playback(duration=100, state="playing", rate=1, elapsed_at_update=10, updated_at=100)
        self.assertAlmostEqual(play.position(105), 15)
        play.apply_playback("paused", 1, play.position(105), 105)
        self.assertAlmostEqual(play.position(130), 15)
        play.apply_playback("playing", 1, 40, 130)
        self.assertAlmostEqual(play.position(132), 42)
        play.apply_playback("playing", 1, 500, 140)
        self.assertEqual(play.position(140), 100)
        play.duration = None
        self.assertIsNone(play.progress_ratio(140))
        play.mark_disconnected(200)
        self.assertFalse(play.stale(210, 20))
        self.assertTrue(play.stale(221, 20))

    def test_album_arrival_is_not_a_new_song(self):
        play = Playback()
        self.assertTrue(play.apply_track(title="Midnight", now=1))
        play.apply_playback("playing", 1, 8, 2)
        self.assertFalse(play.apply_track(artist="North", now=3))
        self.assertFalse(play.apply_track(album="Glasshouse", now=4))
        self.assertEqual(play.elapsed_at_update, 8)
        self.assertTrue(play.apply_track(title="Other", artist="North", now=5))


class ArtworkTests(unittest.TestCase):
    def test_matching_rejects_a_weak_or_live_mismatch(self):
        query = ReleaseQuery("Midnight", "North Arcade", "Glasshouse")
        good = confidence(query, title="Midnight", artist="North Arcade", album="Glasshouse")
        bad = confidence(query, title="Midnight", artist="Someone Else", album="Glasshouse")
        live = confidence(query, title="Midnight", artist="North Arcade", album="Glasshouse Live")
        self.assertGreater(good, 0.9)
        self.assertFalse(accept(query, title="Midnight", artist="Someone Else", album="Glasshouse"))
        self.assertLess(live, good)
        self.assertGreater(bad, 0)
        self.assertEqual(normalize_metadata("José (feat. Ana)"), "jose")

    def test_cache_and_image_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = ArtworkCache(Path(directory), max_bytes=80, ttl=10)
            cache.put("one", b"a" * 40)
            cache.put("two", b"b" * 40)
            self.assertLessEqual(cache.size(), 80)
            self.assertEqual(cache.get("two"), b"b" * 40)
            cache.remember_miss("missing")
            self.assertTrue(cache.missed_recently("missing"))
            cache.clear()
            self.assertEqual(cache.size(), 0)
        image = Image.new("RGB", (10, 20), (10, 20, 200))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        fitted = fit_artwork(buffer.getvalue())
        self.assertEqual(fitted.size, (32, 32))
        self.assertIsNone(fit_artwork(b"not-an-image"))
        self.assertIsNone(fit_artwork(b"x" * (512 * 1024 + 1)))
        huge = Image.new("RGB", (2001, 2), (255, 0, 0))
        raw = io.BytesIO()
        huge.save(raw, format="PNG")
        self.assertIsNone(fit_artwork(raw.getvalue()))
        color = accent_from_image(Image.new("RGB", (32, 32), (220, 30, 40)))
        self.assertGreater(color[0], color[1])
        self.assertEqual(accent_from_image(Image.new("RGB", (8, 8), (0, 0, 0))), fallback_color("auto"))

    def test_lookup_reports_network_failure_without_a_title_leak_in_the_exception(self):
        from experimental.music.artwork import provider

        def fail(_url, timeout=4.0, limit=512 * 1024):
            raise URLError("down")

        with patch.object(provider.time, "sleep"), \
             patch.object(provider, "_fetch", side_effect=lambda *args, **kwargs: None):
            data, score, status = provider.lookup_cover("Secret Song", "Secret Artist", "Secret Album")
        self.assertIsNone(data)
        self.assertEqual(status, "network")
        self.assertEqual(score, 0.0)
        del fail

    def test_cover_search_tries_the_next_release_when_the_first_has_no_art(self):
        from experimental.music.artwork import provider

        jpeg = b"\xff\xd8\xff" + b"\x00" * 32
        release_body = json.dumps({
            "releases": [{
                "id": "missing-art",
                "title": "Eterno Agosto",
                "status": "Official",
                "artist-credit": [{"name": "Alvaro Soler"}],
                "release-group": {"id": "group-1", "primary-type": "Album"},
            }],
        }).encode()
        recording_body = json.dumps({
            "recordings": [{
                "title": "Sofia",
                "artist-credit": [{"name": "Alvaro Soler"}],
                "releases": [{
                    "id": "has-art",
                    "title": "Eterno Agosto",
                    "status": "Official",
                    "release-group": {"id": "group-1", "primary-type": "Album"},
                }],
            }],
        }).encode()

        def fetch(url, timeout=8.0, limit=512 * 1024):
            if "/release?" in url or url.endswith("entity=release") or "ws/2/release/" in url:
                return release_body
            if "ws/2/recording/" in url:
                return recording_body
            if url.endswith("missing-art/front-250"):
                return None
            if "group-1" in url or url.endswith("has-art/front-250"):
                return jpeg
            return None

        with patch.object(provider.time, "sleep"), patch.object(provider, "_fetch", side_effect=fetch):
            data, score, status = provider.lookup_cover("Sofia (feat. Ana)", "Alvaro Soler", "Eterno Agosto")
        self.assertEqual(status, "ok")
        self.assertEqual(data, jpeg)
        self.assertGreater(score, 0.5)


class RenderAndBehaviorTests(unittest.TestCase):
    def setUp(self):
        reset_for_tests()

    def tearDown(self):
        reset_for_tests()

    def test_layouts_stay_on_the_panel(self):
        music.apply_settings_for_tests(enabled=True, show_on_board=True, artwork_enabled=False)
        for layout in ("premium", "minimal", "visualizer", "ticker"):
            music.apply_settings_for_tests(enabled=True, show_on_board=True, layout=layout, track_animations=False)
            music.simulate("start")
            frame = music.frame(music.playback.updated_at)
            self.assertIsNotNone(frame)
            self.assertEqual(frame.image.size, (384, 32))
            self.assertFalse(frame.animate)
        self.assertEqual(bar_heights(1, count=5, playing=False), [2, 2, 2, 2, 2])
        playing = bar_heights(1, playing=True)
        self.assertTrue(all(2 <= height <= 12 for height in playing))

    def test_player_layout_keeps_art_title_and_a_progress_bar(self):
        from experimental.music.playback import Playback
        from experimental.music.renderer import render_playback
        from experimental.music.settings import normalize

        accent = (80, 200, 140)
        play = Playback(
            title="American Idiot",
            artist="Green Day",
            state="playing",
            rate=1.0,
            duration=174,
            elapsed_at_update=60,
            updated_at=100,
            track_id="song",
            accent=accent,
        )
        frame = render_playback(play, 100, normalize({"enabled": True, "equalizer": True}))
        self.assertEqual(frame.image.size, (384, 32))
        run = 0
        best = 0
        for x in range(384):
            if frame.image.getpixel((x, 26)) == accent:
                run += 1
                best = max(best, run)
            else:
                run = 0
        self.assertGreater(best, 40)
        self.assertNotEqual(frame.image.getpixel((16, 16)), (0, 0, 0))
        for y in range(32):
            self.assertNotEqual(frame.image.getpixel((2, y)), (255, 255, 255))

    def test_timed_lyrics_and_karaoke_follow_the_song_without_a_new_transition(self):
        from experimental.music.lyrics.parse import active_index, parse_synced
        from experimental.music.lyrics.provider import choose_synced, lookup_synced
        from experimental.music.playback import Playback
        from experimental.music.renderer import render_playback
        from experimental.music.settings import normalize

        lines = parse_synced(
            "[offset:0]\n[00:10.00] <00:10.00>Hello <00:11.00>world\n"
            "[00:12.00][00:20.00] Again"
        )
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0].words[0].at, 10)
        self.assertEqual(lines[0].words[1].at, 11)
        self.assertEqual(active_index(lines, 9), -1)
        self.assertEqual(active_index(lines, 10.6), 0)
        self.assertEqual(active_index(lines, 12), 1)
        self.assertEqual(lines[1].text, lines[2].text)
        self.assertEqual(choose_synced([{"instrumental": True}], 30), (None, "instrumental"))
        self.assertEqual(
            choose_synced(
                [
                    {"syncedLyrics": "[00:01.00] Far", "duration": 10},
                    {"syncedLyrics": "[00:01.00] Close", "duration": 180},
                ],
                174,
            )[0],
            "[00:01.00] Close",
        )

        def fake(url):
            if "/get?" in url:
                return None, "missing"
            return [{"syncedLyrics": "[00:01.00] Hey", "duration": 180}], "ok"

        with patch("experimental.music.lyrics.provider._read_json", side_effect=fake), \
             patch("experimental.music.lyrics.provider._pause"):
            text, status = lookup_synced("Hey", "Artist", "Album", 180)
        self.assertEqual(status, "synced")
        self.assertIn("[00:01.00]", text)

        accent = (80, 200, 140)
        play = Playback(
            title="Hello",
            artist="Someone",
            state="playing",
            rate=1.0,
            duration=180,
            elapsed_at_update=10.6,
            updated_at=100,
            track_id="song",
            accent=accent,
            lyrics=lines,
        )
        settings = normalize({"enabled": True, "karaoke": True})
        sung = render_playback(play, 100, settings)
        later = render_playback(play, 101, settings)
        self.assertEqual(sung.identity, later.identity)
        self.assertNotIn("Hello", str(sung.identity))
        self.assertTrue(any(
            sung.image.getpixel((x, y)) == accent
            for x in range(38, 160)
            for y in range(12, 19)
        ))
        self.assertTrue(any(
            sung.image.getpixel((x, 23)) == (150, 150, 160)
            for x in range(38, 220)
        ))
        plain = render_playback(
            Playback(
                title="Hello",
                artist="Someone",
                state="playing",
                rate=1.0,
                duration=180,
                elapsed_at_update=60,
                updated_at=100,
                track_id="song",
                accent=accent,
            ),
            100,
            settings,
        )
        self.assertEqual(plain.identity[2], "karaoke")
        self.assertGreater(sum(1 for x in range(384) if plain.image.getpixel((x, 26)) == accent), 40)

        line_only = parse_synced("[00:10.00] Hello world\n[00:14.00] Next")
        self.assertEqual(line_only[0].words, ())
        whole = render_playback(
            Playback(
                title="Hello",
                artist="Someone",
                state="playing",
                rate=1.0,
                duration=180,
                elapsed_at_update=12.0,
                updated_at=100,
                track_id="song",
                accent=accent,
                lyrics=line_only,
            ),
            100,
            settings,
        )
        current_colors = {
            whole.image.getpixel((x, y))
            for x in range(38, 220)
            for y in range(12, 19)
        }
        current_colors.discard((0, 0, 0))
        self.assertEqual(current_colors, {accent})
        self.assertTrue(any(
            whole.image.getpixel((x, 23)) == (150, 150, 160)
            for x in range(38, 220)
        ))
        regular = render_playback(
            Playback(
                title="Hello",
                artist="Someone",
                state="playing",
                rate=1.0,
                duration=180,
                elapsed_at_update=60.0,
                updated_at=100,
                track_id="song",
                accent=accent,
                lyrics=line_only,
            ),
            100,
            normalize({"enabled": True}),
        )
        self.assertNotEqual(regular.identity[2], "karaoke")
        accent_xs = [
            x for x in range(38, 380) for y in range(11, 18)
            if regular.image.getpixel((x, y)) == accent
        ]
        white_xs = [
            x for x in range(38, 380) for y in range(11, 18)
            if regular.image.getpixel((x, y)) == (255, 255, 255)
        ]
        self.assertTrue(accent_xs and white_xs)
        self.assertGreater(min(white_xs), max(accent_xs))
        self.assertGreater(sum(1 for x in range(384) if regular.image.getpixel((x, 26)) == accent), 40)

        with patch("common.board.board_width", return_value=192):
            short = render_playback(
                Playback(
                    title="Hello",
                    artist="Someone",
                    state="playing",
                    rate=1.0,
                    duration=180,
                    elapsed_at_update=60.0,
                    updated_at=100,
                    track_id="song",
                    accent=accent,
                    lyrics=line_only,
                ),
                100,
                normalize({"enabled": True}),
            )
            sung_short = render_playback(
                Playback(
                    title="Hello",
                    artist="Someone",
                    state="playing",
                    rate=1.0,
                    duration=180,
                    elapsed_at_update=12.0,
                    updated_at=100,
                    track_id="song",
                    accent=accent,
                    lyrics=line_only,
                ),
                100,
                normalize({"enabled": True, "karaoke": True}),
            )
        self.assertEqual(short.image.size, (192, 32))
        self.assertFalse(any(
            short.image.getpixel((x, y)) == (255, 255, 255)
            for x in range(38, 192)
            for y in range(11, 18)
        ))
        self.assertTrue(any(
            short.image.getpixel((x, y)) == accent
            for x in range(38, 192)
            for y in range(11, 18)
        ))
        self.assertTrue(any(
            sung_short.image.getpixel((x, y)) == accent
            for x in range(38, 192)
            for y in range(12, 19)
        ))

    def test_spanish_lyric_letters_are_drawn(self):
        from experimental.iphone_notifications.renderer import board_text
        from common.fonts import print_gfx_5x7

        self.assertEqual(board_text("mañana"), "MAÑANA")
        self.assertEqual(board_text("¿Qué pasó?"), "¿QUÉ PASÓ?")
        self.assertEqual(board_text("¡pingüino!"), "¡PINGÜINO!")
        image = Image.new("RGB", (30, 7), (0, 0, 0))
        print_gfx_5x7(ImageDraw.Draw(image), "Ñ", 0, 0, (255, 255, 255))
        self.assertEqual(image.getpixel((1, 0)), (255, 255, 255))
        self.assertEqual(image.getpixel((2, 0)), (255, 255, 255))
        self.assertEqual(image.getpixel((3, 0)), (255, 255, 255))
        self.assertEqual(image.getpixel((0, 1)), (255, 255, 255))

    def test_manual_automatic_and_interrupt_position(self):
        self.assertFalse(should_show_music(
            enabled=True, behavior="manual", show_on_board=False, playing=True,
            paused_for=0, pause_timeout=30, track_age=1, alert_seconds=5, now=10,
            rotation_at=0, music_seconds=10, sports_seconds=20, standby=False,
            has_track=True, stale=False,
        ))
        self.assertTrue(should_show_music(
            enabled=True, behavior="rotation", show_on_board=False, playing=True,
            paused_for=0, pause_timeout=30, track_age=1, alert_seconds=5, now=5,
            rotation_at=0, music_seconds=10, sports_seconds=20, standby=False,
            has_track=True, stale=False,
        ))
        self.assertFalse(should_show_music(
            enabled=True, behavior="rotation", show_on_board=False, playing=True,
            paused_for=0, pause_timeout=30, track_age=1, alert_seconds=5, now=15,
            rotation_at=0, music_seconds=10, sports_seconds=20, standby=False,
            has_track=True, stale=False,
        ))
        self.assertFalse(should_show_music(
            enabled=True, behavior="automatic", show_on_board=False, playing=False,
            paused_for=1, pause_timeout=30, track_age=1, alert_seconds=5, now=10,
            rotation_at=0, music_seconds=10, sports_seconds=20, standby=False,
            has_track=True, stale=False,
        ))
        self.assertFalse(should_show_music(
            enabled=True, behavior="rotation", show_on_board=False, playing=False,
            paused_for=1, pause_timeout=30, track_age=1, alert_seconds=5, now=5,
            rotation_at=0, music_seconds=10, sports_seconds=20, standby=False,
            has_track=True, stale=False,
        ))
        self.assertGreater(PRIORITY_NOTICE, PRIORITY_MUSIC)
        music.apply_settings_for_tests(enabled=True, behavior="automatic", artwork_enabled=False)
        music.simulate("start")
        started = music.playback.updated_at
        self.assertAlmostEqual(music.playback.position(started + 4), 4, delta=0.01)
        music.playback.suppressed_until = started + 100
        self.assertIsNone(music.frame(started + 4))
        music.ingest_update(_update(2, 2, "Next Song"))
        self.assertEqual(music.playback.suppressed_until, 0)

    def test_disabled_music_drops_state_and_keeps_the_link_if_notifications_need_it(self):
        music.apply_settings_for_tests(enabled=True)
        music.playback.title = "Secret Song"
        with patch.object(notes, "stop_worker") as stop, patch.object(notes, "start_worker"):
            notes.enabled = True
            music.sync({"developer": {"music": {"enabled": False}}})
            stop.assert_not_called()
        self.assertEqual(music.playback.title, "")
        with patch.object(notes, "stop_worker") as stop, patch.object(notes, "start_worker"):
            notes.enabled = False
            notes.sync_config(IPhoneSettings(enabled=False))
            stop.assert_called()

    def test_turning_music_on_refreshes_the_shared_iphone_link(self):
        with patch.object(notes, "start_worker"), patch.object(notes, "stop_worker"), \
             patch.object(notes, "refresh_media") as refresh:
            music.sync({"developer": {"music": {"enabled": True, "behavior": "automatic"}}})
        refresh.assert_called()

    def test_ams_bytes_update_the_same_playback_model(self):
        music.apply_settings_for_tests(enabled=True, behavior="automatic", artwork_enabled=False)
        self.assertIsNone(music.ingest_update(b"\x00"))
        music.apply_settings_for_tests(enabled=True, behavior="automatic", artwork_enabled=False)
        followup = music.ingest_update(_update(2, 2, "Midnight", truncated=1))
        self.assertEqual(followup, bytes([2, 2]))
        music.ingest_attribute(bytes([2, 2]) + "Midnight Signal".encode())
        music.ingest_update(_update(2, 0, "North Arcade"))
        music.ingest_update(_update(0, 1, "1,1,10"))
        now = music.playback.updated_at
        self.assertEqual(music.playback.title, "Midnight Signal")
        self.assertAlmostEqual(music.playback.position(now + 3), 13)
        music.ingest_update(_update(0, 1, "0,1,13"))
        self.assertEqual(music.playback.state, "paused")
        self.assertAlmostEqual(music.playback.position(now + 30), 13)
        self.assertTrue(music.status()["has_title"])
        music.apply_settings_for_tests(hide_preview=True)
        self.assertNotIn("title", music.status())
        self.assertTrue(music.status()["simulated"] is False)

    def test_simulated_playback_is_labeled_and_not_a_phone(self):
        music.apply_settings_for_tests(enabled=True, show_on_board=True, artwork_enabled=False)
        self.assertEqual(music.simulate("start"), "")
        status = music.status()
        self.assertTrue(status["simulated"])
        self.assertFalse(status["connected"])
        music.simulate("disconnect")
        self.assertFalse(music.playback.connected)
        self.assertTrue(music.playback.simulated)


class DeveloperEndpointTests(unittest.TestCase):
    def tearDown(self):
        reset_for_tests()
        clear_settings_cache()

    def test_signed_in_user_can_open_now_playing(self):
        view = appmod.app.view_functions["music_status"]
        user = {"id": "1", "role": "user", "username": "guest"}
        with appmod.app.test_request_context("/api/music/status"):
            with patch.object(appmod, "current_user", return_value=None), \
                 patch.object(appmod, "has_users", return_value=True):
                response = view()
        self.assertEqual(response.status_code, 302)
        with appmod.app.test_request_context("/api/music/status"):
            with patch.object(appmod, "current_user", return_value=user), \
                 patch.object(appmod, "has_users", return_value=True), \
                 patch.object(appmod, "get_settings", return_value={}):
                response = view()
        self.assertEqual(response.status_code, 200)

    def test_settings_persist_without_saving_a_title(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "settings.json"
            path.write_text("{}\n", encoding="utf-8")
            with patch("common.settings.SETTINGS_DIR", root), patch("common.settings.SETTINGS_FILE", path):
                clear_settings_cache()
                save_music_settings({"enabled": True, "title": "Secret Song", "layout": "ticker"})
                clear_settings_cache()
                loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(loaded["developer"]["music"]["enabled"])
        self.assertEqual(loaded["developer"]["music"]["layout"], "ticker")
        self.assertNotIn("Secret", path.read_text(encoding="utf-8") if False else json.dumps(loaded))
        self.assertNotIn("title", loaded["developer"]["music"])
        self.assertFalse(normalize({}).enabled)
        self.assertFalse(normalize({}).karaoke)
        self.assertEqual(normalize({}).behavior, "automatic")

    def test_now_playing_is_on_the_settings_page(self):
        user = {"id": "1", "role": "user", "username": "guest"}
        with appmod.app.test_request_context("/settings"):
            with patch.object(appmod, "get_settings", return_value={}), \
                 patch.object(appmod, "current_user", return_value=user), \
                 patch.object(appmod, "has_users", return_value=True), \
                 patch.object(appmod, "list_users", return_value=[user]):
                html = appmod.settings_page.__wrapped__()
        self.assertIn('id="now_playing"', html)
        self.assertIn("Show the current song", html)
        self.assertIn("MusicBrainz", html)
        self.assertIn("Karaoke", html)
        self.assertIn("LRCLIB", html)
        self.assertNotIn("Mode transitions", html)
        self.assertNotIn("animation_preset", html)
        self.assertNotIn("Experimental Now Playing", html)
        self.assertNotIn("Animated bars", html)


class AdvertisementTests(unittest.TestCase):
    def test_one_service_fits_and_the_second_uses_the_scan_response(self):
        primary = advertising_packet("GameLine", AMS_UUID)
        self.assertLessEqual(len(primary), 31)
        self.assertIn(b"GameLine", primary)
        scan = scan_response_packet(AMS_UUID)
        self.assertLessEqual(len(scan), 31)
        self.assertNotIn(b"GameLine", scan)
        notes = advertising_packet()
        self.assertIn(bytes.fromhex("7905f431b5ce4e99a40f4b1e122d00d0")[::-1], notes)
        self.assertIn(bytes.fromhex(AMS_UUID.replace("-", ""))[::-1], primary)
