"""Now Playing state and local progress.

The progress bar moves from the last elapsed time the phone reported.
The display loop does not ask the phone for a new position every frame.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


def track_key(title: str, artist: str, album: str) -> str:
    parts = [" ".join(str(part or "").split()) for part in (title, artist, album)]
    if not any(parts):
        return ""
    return "\n".join(parts)[:240]


@dataclass
class Playback:
    title: str = ""
    artist: str = ""
    album: str = ""
    player: str = ""
    state: str = "unknown"
    rate: float = 0.0
    duration: float | None = None
    elapsed_at_update: float = 0.0
    updated_at: float = 0.0
    connected: bool = False
    simulated: bool = False
    track_id: str = ""
    lyrics: tuple = ()
    lyrics_status: str = "idle"
    artwork: object | None = None
    accent: tuple[int, int, int] = (80, 200, 140)
    artwork_status: str = "idle"
    artwork_confidence: float = 0.0
    artwork_cache: str = ""
    artwork_error: str = ""
    artwork_at: float | None = None
    volume: str = ""
    queue_index: str = ""
    queue_count: str = ""
    shuffle: str = ""
    repeat: str = ""
    truncated: bool = False
    track_changed_at: float = 0.0
    disconnected_at: float = 0.0
    _seen_title: str = field(default="", repr=False)
    _seen_artist: str = field(default="", repr=False)
    ams_discovered: bool = False
    ams_update: bool = False
    ams_attribute: bool = False
    ams_remote: bool = False
    last_error: str = ""
    suppressed_until: float = 0.0
    _previous_track: str = field(default="", repr=False)

    def position(self, now: float | None = None) -> float | None:
        moment = time.monotonic() if now is None else float(now)
        if self.updated_at <= 0 and not self.title and not self.artist:
            return None
        rate = self.rate if self.state == "playing" else 0.0
        elapsed = self.elapsed_at_update + max(0.0, moment - self.updated_at) * rate
        if elapsed < 0:
            elapsed = 0.0
        if self.duration is not None and self.duration > 0:
            return min(self.duration, elapsed)
        return elapsed

    def progress_ratio(self, now: float | None = None) -> float | None:
        if self.duration is None or self.duration <= 0:
            return None
        position = self.position(now)
        if position is None:
            return None
        return max(0.0, min(1.0, position / self.duration))

    def stale(self, now: float, timeout: float = 20.0) -> bool:
        if self.simulated and self.connected:
            return False
        if self.connected:
            return False
        if self.disconnected_at <= 0:
            return not self.track_id
        return float(now) - self.disconnected_at >= float(timeout)

    def apply_track(
        self,
        *,
        title: str | None = None,
        artist: str | None = None,
        album: str | None = None,
        duration: float | None | bool = False,
        now: float,
    ) -> bool:
        if title is not None:
            self.title = title
        if artist is not None:
            self.artist = artist
        if album is not None:
            self.album = album
        if duration is not False:
            number = float(duration) if isinstance(duration, (int, float)) else 0.0
            self.duration = number if number > 0 else None
        changed = self._touch_identity(
            now,
            title_changed=title is not None,
            artist_changed=artist is not None,
        )
        self.updated_at = float(now)
        return changed

    def apply_playback(self, state: str, rate: float, elapsed: float, now: float) -> None:
        self.state = state or "unknown"
        self.rate = 0.0 if self.state == "paused" else float(rate)
        self.elapsed_at_update = max(0.0, float(elapsed))
        if self.duration is not None and self.duration > 0:
            self.elapsed_at_update = min(self.duration, self.elapsed_at_update)
        self.updated_at = float(now)

    def mark_disconnected(self, now: float) -> None:
        self.connected = False
        self.ams_update = False
        self.ams_attribute = False
        self.disconnected_at = float(now)
        if self.state == "playing":
            position = self.position(now)
            if position is not None:
                self.elapsed_at_update = position
            self.rate = 0.0
            self.state = "paused"
            self.updated_at = float(now)

    def _touch_identity(self, now: float, *, title_changed: bool, artist_changed: bool) -> bool:
        ident = track_key(self.title, self.artist, self.album)
        if not ident or ident == self.track_id:
            return False
        real = not self.track_id
        if title_changed and self._seen_title and self.title and self.title != self._seen_title:
            real = True
        if artist_changed and self._seen_artist and self.artist and self.artist != self._seen_artist and self._seen_title:
            real = True
        self.track_id = ident
        if self.title:
            self._seen_title = self.title
        if self.artist:
            self._seen_artist = self.artist
        if not real:
            return False
        self.track_changed_at = float(now)
        self.artwork = None
        self.artwork_status = "idle"
        self.artwork_confidence = 0.0
        self.artwork_error = ""
        return True
