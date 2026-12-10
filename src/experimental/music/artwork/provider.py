"""MusicBrainz lookup and Cover Art Archive download.

MusicBrainz metadata is available under CC0. Cover images hosted by the
Cover Art Archive are still copyrighted by their owners. This lookup is
experimental, off by default, and is not cleared for a commercial
customer display. The iTunes Search API is not used because Apple limits
that artwork to promotional use.

Enabling artwork sends the song title, artist, and album to MusicBrainz.
It does not send notification text or the iPhone's Bluetooth address.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from experimental.music.artwork.matching import ReleaseQuery, accept, confidence, normalize_metadata

USER_AGENT = "GameLine/1.0 (local LED display; artwork lookup)"
_MIN_SCORE = 0.55
_mb_lock = threading.Lock()
_mb_next = 0.0


def _fetch(url: str, timeout: float = 8.0, limit: int = 512 * 1024) -> bytes | None:
    if not url.startswith("https://"):
        return None
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if len(data) > limit:
        return None
    return data


def _artist_name(recording: dict) -> str:
    credits = recording.get("artist-credit") or []
    names = []
    for credit in credits:
        if isinstance(credit, dict):
            names.append(str(credit.get("name") or credit.get("artist", {}).get("name") or ""))
    return " ".join(part for part in names if part)


def _clause(field: str, text: str) -> str:
    words = [word for word in normalize_metadata(text).split() if word not in {"a", "the", "and"}][:6]
    if not words:
        return ""
    if len(words) == 1:
        return f"{field}:{words[0]}"
    return f"{field}:({' AND '.join(words)})"


def _is_image(data: bytes) -> bool:
    return (
        data.startswith(b"\xff\xd8")
        or data.startswith(b"\x89PNG")
        or data.startswith(b"GIF8")
        or (data.startswith(b"RIFF") and b"WEBP" in data[:16])
    )


def _mb_search(entity: str, expression: str) -> dict | None:
    global _mb_next
    if not expression:
        return None
    with _mb_lock:
        wait = _mb_next - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _mb_next = time.monotonic() + 1.1
    url = f"https://musicbrainz.org/ws/2/{entity}/?" + urllib.parse.urlencode({
        "query": expression,
        "fmt": "json",
        "limit": "8",
    })
    payload = _fetch(url, limit=256 * 1024)
    if not payload:
        return None
    try:
        body = json.loads(payload.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) else None


def _consider(found: list, query: ReleaseQuery, *, title: str, artist: str, album: str, release: dict) -> None:
    if not isinstance(release, dict):
        return
    release_id = str(release.get("id") or "")
    group = release.get("release-group") if isinstance(release.get("release-group"), dict) else {}
    group_id = str(group.get("id") or "")
    if not release_id and not group_id:
        return
    score = confidence(query, title=title, artist=artist, album=album or title)
    if not accept(query, title=title, artist=artist, album=album or title):
        return
    official = 1 if str(release.get("status") or "").lower() == "official" else 0
    kind = str(group.get("primary-type") or "").lower()
    if kind == "live" and "live" not in normalize_metadata(f"{query.album} {query.title}"):
        score -= 0.2
    found.append((score, official, release_id, group_id))


def _collect(query: ReleaseQuery) -> tuple[list, bool]:
    found: list = []
    answered = False
    searches = []
    if query.album and query.artist:
        searches.append(("release", " AND ".join(part for part in (
            _clause("release", query.album),
            _clause("artist", query.artist),
        ) if part)))
    if query.title and query.artist:
        searches.append(("recording", " AND ".join(part for part in (
            _clause("recording", query.title),
            _clause("artist", query.artist),
        ) if part)))
    for entity, expression in searches:
        body = _mb_search(entity, expression)
        if body is None:
            continue
        answered = True
        if entity == "release":
            for release in body.get("releases") or []:
                artist_name = _artist_name(release)
                if not artist_name:
                    continue
                _consider(
                    found,
                    query,
                    title=query.title,
                    artist=artist_name,
                    album=str(release.get("title") or ""),
                    release=release,
                )
            continue
        for recording in body.get("recordings") or []:
            if not isinstance(recording, dict):
                continue
            rec_title = str(recording.get("title") or "")
            rec_artist = _artist_name(recording)
            for release in recording.get("releases") or []:
                _consider(
                    found,
                    query,
                    title=rec_title,
                    artist=rec_artist,
                    album=str(release.get("title") or ""),
                    release=release,
                )
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return found, answered


def _cover_urls(release_id: str, group_id: str) -> list[str]:
    urls = []
    if release_id:
        urls.append(f"https://coverartarchive.org/release/{release_id}/front-250")
    if group_id:
        urls.append(f"https://coverartarchive.org/release-group/{group_id}/front-250")
    return urls


def lookup_cover(title: str, artist: str, album: str) -> tuple[bytes | None, float, str]:
    """Return image bytes, confidence, and a short status. Network errors return no image."""

    query = ReleaseQuery(title=title, artist=artist, album=album)
    if not query.title or not query.artist:
        return None, 0.0, "incomplete"
    found, answered = _collect(query)
    if not found:
        return None, 0.0, "unmatched" if answered else "network"
    tried = set()
    best_score = found[0][0]
    attempts = 0
    for score, _official, release_id, group_id in found:
        if score < _MIN_SCORE or attempts >= 4:
            break
        for url in _cover_urls(release_id, group_id):
            if url in tried:
                continue
            tried.add(url)
            attempts += 1
            cover = _fetch(url)
            if cover and _is_image(cover):
                return cover, score, "ok"
            if attempts >= 6:
                break
    return None, best_score, "no-cover"
