"""Reject album art that does not match the track closely enough."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_HARD_VERSION = {"live", "acoustic", "instrumental"}
_SOFT_VERSION = {"remaster", "remastered", "deluxe"}
_VERSION = _HARD_VERSION | _SOFT_VERSION
_FEAT = re.compile(r"\b(feat|featuring|ft)\.?\b.*", re.IGNORECASE)


@dataclass(frozen=True)
class ReleaseQuery:
    title: str
    artist: str
    album: str


def normalize_metadata(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = _FEAT.sub(" ", text)
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _tokens(value: str) -> set[str]:
    return set(normalize_metadata(value).split())


def _overlap(left: str, right: str) -> float:
    first, second = _tokens(left), _tokens(right)
    if not first or not second:
        return 0.0
    shared = len(first & second)
    jaccard = shared / len(first | second)
    contained = shared / min(len(first), len(second))
    return max(jaccard, contained)


def _version_penalty(query: ReleaseQuery, title: str, album: str) -> float:
    wanted = _tokens(f"{query.title} {query.album}") & _VERSION
    found = _tokens(f"{title} {album}") & _VERSION
    if (wanted & _HARD_VERSION) != (found & _HARD_VERSION):
        return 0.4
    if wanted != found:
        return 0.05
    return 0.0


def confidence(query: ReleaseQuery, *, title: str, artist: str, album: str) -> float:
    artist_score = _overlap(query.artist, artist)
    title_score = _overlap(query.title, title)
    if query.album and album:
        album_score = _overlap(query.album, album)
        score = 0.40 * artist_score + 0.35 * album_score + 0.25 * title_score
    else:
        score = 0.55 * artist_score + 0.45 * title_score
    score -= _version_penalty(query, title, album)
    return max(0.0, min(1.0, score))


def accept(query: ReleaseQuery, *, title: str, artist: str, album: str) -> bool:
    if _version_penalty(query, title, album) >= 0.25:
        return False
    score = confidence(query, title=title, artist=artist, album=album)
    if query.album and score >= 0.72:
        return True
    if query.album and _overlap(query.artist, artist) >= 0.8 and _overlap(query.title, title) >= 0.8:
        return score >= 0.55 and _version_penalty(query, title, album) < 0.2
    if query.album:
        return False
    return score >= 0.84
