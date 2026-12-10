"""Now Playing session. Bluetooth I/O stays on the shared iPhone worker."""

from __future__ import annotations

import threading
import time
from io import BytesIO

from PIL import Image

from experimental.music.ams import (
    ENTITY_PLAYER,
    ENTITY_QUEUE,
    ENTITY_TRACK,
    PLAYER_NAME,
    PLAYER_PLAYBACK,
    PLAYER_VOLUME,
    QUEUE_COUNT,
    QUEUE_INDEX,
    QUEUE_REPEAT,
    QUEUE_SHUFFLE,
    TRACK_ALBUM,
    TRACK_ARTIST,
    TRACK_DURATION,
    TRACK_TITLE,
    AmsParseError,
    attribute_request,
    parse_duration,
    parse_entity_attribute,
    parse_entity_update,
    parse_playback_info,
)
from experimental.music.artwork.cache import ArtworkCache
from experimental.music.artwork.matching import normalize_metadata
from experimental.music.artwork.processing import fit_artwork
from experimental.music.artwork.provider import lookup_cover
from experimental.music.colors import accent_from_image, fallback_color
from experimental.music.playback import Playback
from experimental.music.renderer import MusicFrame, render_playback
from experimental.music.settings import MusicSettings, load_music_settings, normalize

_SIMULATED = (
    ("Midnight Signal", "North Arcade", "Glasshouse", 186, (40, 90, 220)),
    ("A Very Long Title That Should Scroll Across The Board", "The Committee", "Late Show", 240, (220, 40, 80)),
    ("Jose", "Nina Rio", "En Vivo", 125, (20, 180, 90)),
    ("", "", "", None, (80, 200, 140)),
)


def should_show_music(
    *,
    enabled: bool,
    behavior: str,
    show_on_board: bool,
    playing: bool,
    paused_for: float,
    pause_timeout: float,
    track_age: float,
    alert_seconds: float,
    now: float,
    rotation_at: float,
    music_seconds: float,
    sports_seconds: float,
    standby: bool,
    has_track: bool,
    stale: bool,
    suppressed: bool = False,
) -> bool:
    if not enabled or not has_track or stale:
        return False
    if suppressed and behavior != "manual":
        return False
    if behavior == "manual":
        return bool(show_on_board)
    # A pause returns the board to scores immediately.
    if not playing:
        return False
    if behavior == "standby":
        return bool(standby)
    if behavior == "alert":
        return track_age <= float(alert_seconds)
    if behavior == "rotation":
        span = max(1.0, float(music_seconds) + float(sports_seconds))
        phase = (float(now) - float(rotation_at)) % span
        return phase < float(music_seconds)
    return True


def _swatch(color: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (32, 32), color)
    pen_color = tuple(max(0, channel - 40) for channel in color)
    for y in range(32):
        if y % 8 < 2:
            for x in range(32):
                image.putpixel((x, y), pen_color)
    return image


class MusicController:
    def __init__(self):
        self._lock = threading.Lock()
        self.settings = MusicSettings()
        self.playback = Playback()
        self._rotation_at = 0.0
        self._sim_index = 0
        self._force_miss = False
        self._network_down = False
        self._stop = threading.Event()
        self._art_event = threading.Event()
        self._art_thread: threading.Thread | None = None
        self._lyric_event = threading.Event()
        self._lyric_stop = threading.Event()
        self._lyric_thread: threading.Thread | None = None
        self._lyric_cache: dict[str, tuple[float, tuple, str]] = {}
        self._cache: ArtworkCache | None = None
        self._last_art_key = ""

    def sync(self, settings=None) -> None:
        cfg = load_music_settings(settings)
        with self._lock:
            previous = self.settings.enabled
            self.settings = cfg
            if cfg.behavior == "rotation" and self._rotation_at <= 0:
                self._rotation_at = time.monotonic()
            if not cfg.enabled and previous:
                self._clear_locked()
        if cfg.enabled and cfg.artwork_enabled:
            self._ensure_artwork()
        else:
            self._stop.set()
            self._art_event.set()
        if cfg.enabled:
            self._ensure_lyrics()
            with self._lock:
                if self.playback.title and self.playback.artist:
                    self._lyric_event.set()
        else:
            self._lyric_stop.set()
            self._lyric_event.set()
            with self._lock:
                self.playback.lyrics = ()
                self.playback.lyrics_status = "off"
        self._sync_bluetooth(cfg.enabled)
        if cfg.enabled and not previous:
            self._arm_link()

    def _sync_bluetooth(self, music_on: bool) -> None:
        try:
            from experimental.iphone_notifications.service import controller as link
        except Exception:
            return
        if music_on or link.enabled:
            link.start_worker()
        elif not link.enabled:
            link.stop_worker()

    def _arm_link(self) -> None:
        try:
            from experimental.iphone_notifications.service import controller as link
        except Exception:
            return
        try:
            link.refresh_media()
        except Exception:
            return

    def apply_settings_for_tests(self, **kwargs) -> None:
        with self._lock:
            raw = self.settings.as_dict()
            raw.update(kwargs)
            self.settings = normalize(raw)

    def _clear_locked(self) -> None:
        accent = self.playback.accent
        self.playback = Playback(accent=accent)
        self._last_art_key = ""
        self._force_miss = False
        self._network_down = False

    def note_transport(self, **flags) -> None:
        with self._lock:
            play = self.playback
            for key, value in flags.items():
                if hasattr(play, key):
                    setattr(play, key, value)
            if flags.get("connected") is False:
                play.mark_disconnected(time.monotonic())
            elif flags.get("connected") is True:
                play.connected = True
                play.disconnected_at = 0.0

    def ingest_update(self, data: bytes) -> bytes | None:
        if not self.settings.enabled:
            return None
        try:
            parsed = parse_entity_update(data)
        except AmsParseError:
            with self._lock:
                self.playback.last_error = "Malformed AMS update"
            return None
        request = self._apply(parsed)
        if parsed.get("truncated"):
            return attribute_request(parsed["entity"], parsed["attribute"])
        return request

    def ingest_attribute(self, data: bytes) -> None:
        if not self.settings.enabled:
            return
        try:
            parsed = parse_entity_attribute(data)
        except AmsParseError:
            with self._lock:
                self.playback.last_error = "Malformed AMS attribute"
            return
        self._apply(parsed)

    def _apply(self, parsed: dict) -> None:
        now = time.monotonic()
        entity = parsed["entity"]
        attribute = parsed["attribute"]
        value = parsed.get("value") or ""
        with self._lock:
            play = self.playback
            play.connected = True
            play.simulated = False
            play.truncated = bool(parsed.get("truncated"))
            changed = False
            if entity == ENTITY_PLAYER and attribute == PLAYER_NAME:
                play.player = value[:64]
            elif entity == ENTITY_PLAYER and attribute == PLAYER_PLAYBACK:
                state, rate, elapsed = parse_playback_info(value)
                play.apply_playback(state, rate, elapsed, now)
            elif entity == ENTITY_PLAYER and attribute == PLAYER_VOLUME:
                play.volume = value[:16]
            elif entity == ENTITY_TRACK and attribute == TRACK_ARTIST:
                changed = play.apply_track(artist=value[:120], now=now)
            elif entity == ENTITY_TRACK and attribute == TRACK_ALBUM:
                changed = play.apply_track(album=value[:120], now=now)
            elif entity == ENTITY_TRACK and attribute == TRACK_TITLE:
                changed = play.apply_track(title=value[:160], now=now)
            elif entity == ENTITY_TRACK and attribute == TRACK_DURATION:
                changed = play.apply_track(duration=parse_duration(value), now=now)
            elif entity == ENTITY_QUEUE and attribute == QUEUE_INDEX:
                play.queue_index = value[:16]
            elif entity == ENTITY_QUEUE and attribute == QUEUE_COUNT:
                play.queue_count = value[:16]
            elif entity == ENTITY_QUEUE and attribute == QUEUE_SHUFFLE:
                play.shuffle = value[:16]
            elif entity == ENTITY_QUEUE and attribute == QUEUE_REPEAT:
                play.repeat = value[:16]
            play.updated_at = now
            if changed:
                play.suppressed_until = 0.0
                play.lyrics = ()
                play.lyrics_status = "looking" if self.settings.enabled else "off"
            if entity == ENTITY_TRACK and attribute in {TRACK_ARTIST, TRACK_ALBUM, TRACK_TITLE, TRACK_DURATION}:
                if play.title and play.artist:
                    self._request_art_locked()
                    self._request_lyrics_locked()
        return None

    def _request_art_locked(self) -> None:
        if not self.settings.artwork_enabled:
            self.playback.artwork_status = "off"
            return
        if self._force_miss:
            self.playback.artwork = None
            self.playback.artwork_status = "missing"
            return
        self.playback.artwork_status = "looking"
        self._art_event.set()

    def _request_lyrics_locked(self) -> None:
        if not self.settings.enabled:
            self.playback.lyrics_status = "off"
            self.playback.lyrics = ()
            return
        if self.playback.lyrics_status != "synced":
            self.playback.lyrics_status = "looking"
        self._lyric_event.set()

    def _ensure_lyrics(self) -> None:
        thread = self._lyric_thread
        if thread is not None and thread.is_alive():
            return
        self._lyric_stop.clear()
        thread = threading.Thread(target=self._lyrics_loop, name="music-lyrics", daemon=True)
        self._lyric_thread = thread
        thread.start()

    def _lyrics_loop(self) -> None:
        while not self._lyric_stop.is_set():
            self._lyric_event.wait(1.0)
            self._lyric_event.clear()
            if self._lyric_stop.is_set() or not self.settings.enabled:
                continue
            with self._lock:
                title = self.playback.title
                artist = self.playback.artist
                album = self.playback.album
                duration = self.playback.duration
                track = self.playback.track_id
                offline = self._network_down
            if not track or not title or not artist:
                continue
            key = f"{artist.strip().lower()}|{title.strip().lower()}|{int(round(duration or 0))}"
            cached = self._lyric_cache.get(key)
            now = time.monotonic()
            if cached and cached[0] > now:
                self._install_lyrics(track, cached[1], cached[2])
                continue
            if offline:
                self._install_lyrics(track, (), "network")
                continue
            from experimental.music.lyrics.parse import parse_synced
            from experimental.music.lyrics.provider import lookup_synced

            raw, status = lookup_synced(title, artist, album, duration)
            if self.playback.track_id != track:
                continue
            lines = parse_synced(raw) if raw else ()
            if status == "synced" and not lines:
                status = "missing"
            hold = 30.0 if status == "network" else 6 * 3600.0 if status == "synced" else 600.0
            self._lyric_cache[key] = (time.monotonic() + hold, lines, status)
            if len(self._lyric_cache) > 32:
                self._lyric_cache.pop(next(iter(self._lyric_cache)))
            self._install_lyrics(track, lines, status)

    def _install_lyrics(self, track: str, lines: tuple, status: str) -> None:
        with self._lock:
            if self.playback.track_id != track:
                return
            self.playback.lyrics = tuple(lines or ())
            self.playback.lyrics_status = status or "missing"

    def _ensure_artwork(self) -> None:
        thread = self._art_thread
        if thread is not None and thread.is_alive():
            return
        self._stop.clear()
        thread = threading.Thread(target=self._artwork_loop, name="music-artwork", daemon=True)
        self._art_thread = thread
        thread.start()

    def _artwork_loop(self) -> None:
        from common.settings import SETTINGS_DIR

        cache = ArtworkCache(SETTINGS_DIR / "music-artwork")
        self._cache = cache
        while not self._stop.is_set():
            self._art_event.wait(1.0)
            self._art_event.clear()
            if self._stop.is_set() or not self.settings.enabled or not self.settings.artwork_enabled:
                continue
            with self._lock:
                title, artist, album = self.playback.title, self.playback.artist, self.playback.album
                track = self.playback.track_id
                failed = self._network_down
            if not track:
                continue
            key = f"{normalize_metadata(artist)}|{normalize_metadata(album or title)}"
            if failed:
                with self._lock:
                    if self.playback.track_id == track:
                        self.playback.artwork_status = "network"
                        self.playback.artwork_error = "network"
                continue
            cached = cache.get(key)
            if cached:
                image = fit_artwork(cached)
                self._install_art(track, image, 1.0, "cache")
                continue
            if cache.missed_recently(key):
                with self._lock:
                    if self.playback.track_id == track:
                        self.playback.artwork_status = "unmatched"
                continue
            data, score, status = lookup_cover(title, artist, album)
            if self.playback.track_id != track:
                continue
            if not data:
                cache.remember_miss(key, 30.0 if status == "network" else 180.0)
                with self._lock:
                    if self.playback.track_id == track:
                        self.playback.artwork_status = status
                        self.playback.artwork_confidence = score
                        self.playback.artwork_error = status
                continue
            cache.put(key, data)
            image = fit_artwork(data)
            self._install_art(track, image, score, "fetched" if image is not None else "corrupt")

    def _install_art(self, track: str, image, score: float, status: str) -> None:
        with self._lock:
            if self.playback.track_id != track or image is None:
                if self.playback.track_id == track:
                    self.playback.artwork_status = status
                    self.playback.artwork_error = "" if image is not None else "corrupt"
                return
            self.playback.artwork = image
            self.playback.artwork_confidence = score
            self.playback.artwork_status = status
            self.playback.artwork_cache = status
            self.playback.artwork_error = ""
            self.playback.artwork_at = time.time()
            if self.settings.dynamic_colors and self.settings.accent == "auto":
                self.playback.accent = accent_from_image(image)

    def frame(self, now: float, *, standby: bool = False) -> MusicFrame | None:
        with self._lock:
            cfg = self.settings
            play = self.playback
            if not cfg.enabled:
                return None
            paused_for = 0.0 if play.state == "playing" else max(0.0, float(now) - play.updated_at)
            track_age = max(0.0, float(now) - play.track_changed_at) if play.track_changed_at else 9999.0
            visible = should_show_music(
                enabled=cfg.enabled,
                behavior=cfg.behavior,
                show_on_board=cfg.show_on_board,
                playing=play.state == "playing",
                paused_for=paused_for,
                pause_timeout=cfg.pause_timeout,
                track_age=track_age,
                alert_seconds=cfg.alert_seconds,
                now=now,
                rotation_at=self._rotation_at or now,
                music_seconds=cfg.music_seconds,
                sports_seconds=cfg.sports_seconds,
                standby=standby,
                has_track=bool(play.track_id or play.title or play.artist),
                stale=play.stale(now, 20),
                suppressed=float(now) < play.suppressed_until,
            )
            if not visible:
                return None
            if cfg.accent != "auto" or not cfg.dynamic_colors:
                play.accent = fallback_color(cfg.accent if cfg.accent != "auto" else "green")
            try:
                return render_playback(play, now, cfg)
            except Exception:
                play.last_error = "Music renderer failed"
                return None

    def status(self, *, redact: bool | None = None) -> dict:
        with self._lock:
            play = self.playback
            cfg = self.settings
            hide = cfg.hide_preview if redact is None else redact
            now = time.monotonic()
            position = play.position(now)
            cache_size = self._cache.size() if self._cache is not None else 0
            payload = {
                "enabled": cfg.enabled,
                "simulated": play.simulated,
                "connected": play.connected and not play.simulated,
                "state": play.state,
                "layout": cfg.layout,
                "behavior": cfg.behavior,
                "show_on_board": cfg.show_on_board,
                "accent": list(play.accent),
                "accent_mode": cfg.accent,
                "duration": play.duration,
                "position": None if position is None else round(position, 2),
                "ams_discovered": play.ams_discovered,
                "ams_update": play.ams_update,
                "ams_attribute": play.ams_attribute,
                "ams_remote": play.ams_remote,
                "artwork_enabled": cfg.artwork_enabled,
                "karaoke": cfg.karaoke,
                "lyrics_status": play.lyrics_status,
                "artwork_status": play.artwork_status,
                "artwork_confidence": round(play.artwork_confidence, 3),
                "artwork_cache": play.artwork_cache,
                "artwork_error": play.artwork_error,
                "cache_bytes": cache_size,
                "last_error": play.last_error,
                "player_known": bool(play.player),
                "has_title": bool(play.title),
                "has_artist": bool(play.artist),
                "has_album": bool(play.album),
                "volume": play.volume,
                "queue_index": play.queue_index,
                "queue_count": play.queue_count,
                "shuffle": play.shuffle,
                "repeat_mode": play.repeat,
                "settings": cfg.as_dict(),
            }
            if not hide:
                payload.update({
                    "title": play.title,
                    "artist": play.artist,
                    "album": play.album,
                    "player": play.player,
                })
            return payload

    def preview_png(self) -> bytes:
        with self._lock:
            cfg = self.settings
            play = self.playback
            hide = cfg.hide_preview
        if hide:
            from common.board import board_width

            image = Image.new("RGB", (board_width(), 32), (0, 0, 0))
        else:
            shown = Playback(
                title=play.title or "Not playing",
                artist=play.artist,
                album=play.album,
                state=play.state,
                rate=play.rate,
                duration=play.duration,
                elapsed_at_update=play.elapsed_at_update,
                updated_at=play.updated_at or time.monotonic(),
                track_id=play.track_id or "preview",
                artwork=play.artwork,
                accent=play.accent,
                track_changed_at=play.track_changed_at,
                lyrics=play.lyrics,
            )
            image = render_playback(shown, time.monotonic(), cfg).image
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def clear_cache(self) -> None:
        if self._cache is not None:
            self._cache.clear()
        with self._lock:
            self.playback.artwork = None
            self.playback.artwork_status = "cleared"
            self.playback.artwork_cache = ""

    def simulate(self, action: str) -> str:
        if not self.settings.enabled:
            return "Turn on Now Playing in Developer Settings first."
        now = time.monotonic()
        with self._lock:
            play = self.playback
            if action == "disconnect":
                play.simulated = True
                play.mark_disconnected(now)
                play.connected = False
                return ""
            if action == "network":
                self._network_down = True
                play.artwork_status = "network"
                play.artwork_error = "network"
                return ""
            if action == "missing-art":
                self._force_miss = True
                play.artwork = None
                play.artwork_status = "missing"
                return ""
            if action == "rapid":
                for _ in range(4):
                    self._sim_index = (self._sim_index + 1) % len(_SIMULATED)
                    self._load_sim_locked(now)
                return ""
            if action in {"start", "next", "previous"}:
                if action == "next":
                    self._sim_index = (self._sim_index + 1) % len(_SIMULATED)
                elif action == "previous":
                    self._sim_index = (self._sim_index - 1) % len(_SIMULATED)
                self._load_sim_locked(now)
                play.state = "playing"
                play.rate = 1.0
                return ""
            if action == "pause":
                position = play.position(now) or 0.0
                play.apply_playback("paused", 0.0, position, now)
                return ""
            if action == "resume":
                play.apply_playback("playing", 1.0, play.elapsed_at_update, now)
                play.connected = True
                play.simulated = True
                return ""
            if action == "seek-forward":
                position = min((play.duration or 10_000), (play.position(now) or 0) + 15)
                play.apply_playback(play.state if play.state != "unknown" else "playing", play.rate or 1, position, now)
                return ""
            if action == "seek-back":
                position = max(0.0, (play.position(now) or 0) - 15)
                play.apply_playback(play.state if play.state != "unknown" else "playing", play.rate or 1, position, now)
                return ""
            if action == "stop":
                self._clear_locked()
                return ""
            if action == "notification":
                pass
            else:
                return "Unknown music test action."
        if action == "notification":
            try:
                from experimental.iphone_notifications.service import controller as notes
            except Exception:
                return "Notification preview is unavailable."
            return notes.simulate("message") or ""
        return ""

    def _load_sim_locked(self, now: float) -> None:
        title, artist, album, duration, color = _SIMULATED[self._sim_index]
        play = self.playback
        play.simulated = True
        play.connected = True
        play.disconnected_at = 0.0
        changed = play.apply_track(
            title=title,
            artist=artist,
            album=album,
            duration=duration if duration else 0,
            now=now,
        )
        play.apply_playback("playing", 1.0, 0.0 if changed else play.elapsed_at_update, now)
        play.player = "Simulated"
        play.accent = color
        if self.settings.enabled and title and artist:
            play.lyrics = ()
            play.lyrics_status = "looking"
            self._request_lyrics_locked()
        if self.settings.artwork_enabled and (title or artist) and not self._force_miss:
            play.artwork = None
            play.artwork_status = "looking"
            self._request_art_locked()
        elif title or artist:
            play.artwork = None if self._force_miss else _swatch(color)
            play.artwork_status = "missing" if self._force_miss else "simulated"
        else:
            play.artwork = None
            play.artwork_status = "missing"
        if not play.track_id and (title or artist or album):
            play.track_id = f"sim-{self._sim_index}"


controller = MusicController()


def music_frame(now: float, standby: bool = False):
    try:
        return controller.frame(float(now), standby=standby)
    except Exception:
        return None


def sync_music(settings=None) -> None:
    try:
        controller.sync(settings)
    except Exception:
        return


def note_bluetooth(**flags) -> None:
    controller.note_transport(**flags)


def note_ams_error(message: str) -> None:
    text = " ".join(str(message or "").split())[:180]
    with controller._lock:
        controller.playback.last_error = text


def reset_for_tests() -> None:
    controller._stop.set()
    controller._art_event.set()
    controller._lyric_stop.set()
    controller._lyric_event.set()
    with controller._lock:
        controller.settings = MusicSettings()
        controller._clear_locked()
        controller._sim_index = 0
        controller._rotation_at = 0.0


def ingest_entity_update(data: bytes) -> bytes | None:
    return controller.ingest_update(data)


def ingest_entity_attribute(data: bytes) -> None:
    controller.ingest_attribute(data)
