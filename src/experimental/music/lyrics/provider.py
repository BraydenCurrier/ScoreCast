"""LRCLIB lookup for timed lyrics.

Enabling karaoke sends the song title, artist, album, and length to
LRCLIB (lrclib.net). It does not send notification text or the iPhone's
Bluetooth address. Synced lyrics are copyrighted by their authors.
Nothing from this lookup is written to disk or to the settings file.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "GameLine/1.0 (local LED display; lyrics lookup)"
_API = "https://lrclib.net/api"
_lock = threading.Lock()
_next = 0.0


def _pause() -> None:
    global _next
    with _lock:
        wait = _next - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _next = time.monotonic() + 0.4


def _read_json(url: str) -> tuple[object | None, str]:
    if not url.startswith("https://lrclib.net/"):
        return None, "network"
    _pause()
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            raw = response.read(256 * 1024 + 1)
    except urllib.error.HTTPError as error:
        if getattr(error, "code", 0) == 404:
            return None, "missing"
        return None, "network"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, "network"
    if len(raw) > 256 * 1024:
        return None, "network"
    try:
        return json.loads(raw.decode("utf-8")), "ok"
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "network"


def choose_synced(records, duration: float | None) -> tuple[str | None, str]:
    """Pick the synced lyric closest to the song length."""

    rows = [row for row in records or [] if isinstance(row, dict)]
    synced = [row for row in rows if str(row.get("syncedLyrics") or "").strip()]
    if not synced:
        if any(bool(row.get("instrumental")) for row in rows):
            return None, "instrumental"
        return None, "missing"
    if duration and duration > 0:
        synced.sort(key=lambda row: abs(float(row.get("duration") or 0) - float(duration)))
    return str(synced[0].get("syncedLyrics") or ""), "synced"


def lookup_synced(title: str, artist: str, album: str = "", duration: float | None = None) -> tuple[str | None, str]:
    """Return synced LRC text and a status. The text is not logged."""

    track = " ".join(str(title or "").split())
    name = " ".join(str(artist or "").split())
    if not track or not name:
        return None, "missing"
    query = {
        "track_name": track[:160],
        "artist_name": name[:120],
    }
    if album:
        query["album_name"] = " ".join(str(album).split())[:120]
    if duration and duration > 0:
        query["duration"] = str(int(round(duration)))
    found, status = _read_json(_API + "/get?" + urllib.parse.urlencode(query))
    if status == "network":
        return None, "network"
    if isinstance(found, dict) and str(found.get("syncedLyrics") or "").strip():
        return str(found.get("syncedLyrics")), "synced"
    if isinstance(found, dict) and found.get("instrumental") and not str(found.get("syncedLyrics") or "").strip():
        return None, "instrumental"
    searched, search_status = _read_json(_API + "/search?" + urllib.parse.urlencode({
        "track_name": query["track_name"],
        "artist_name": query["artist_name"],
    }))
    if search_status == "network":
        return None, "network"
    if not isinstance(searched, list):
        return None, "missing" if status == "missing" else status
    return choose_synced(searched, duration)
