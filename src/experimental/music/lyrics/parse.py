"""LRC lines and word times. The board only keeps what it can draw."""

from __future__ import annotations

import re
from dataclasses import dataclass

_STAMP = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
_WORD = re.compile(r"<(\d+):(\d+(?:\.\d+)?)>")
_OFFSET = re.compile(r"\[offset:\s*([+-]?\d+)\]", re.IGNORECASE)


@dataclass(frozen=True)
class LyricWord:
    at: float
    text: str


@dataclass(frozen=True)
class LyricLine:
    at: float
    text: str
    words: tuple[LyricWord, ...] = ()


def _seconds(minutes: str, seconds: str, offset: float) -> float:
    return max(0.0, int(minutes) * 60 + float(seconds) + offset)


def _words(body: str, offset: float) -> tuple[LyricWord, ...]:
    if "<" not in body or ">" not in body:
        return ()
    parts = _WORD.split(body)
    words: list[LyricWord] = []
    index = 1
    while index + 2 < len(parts):
        text = parts[index + 2]
        if text:
            words.append(LyricWord(_seconds(parts[index], parts[index + 1], offset), text))
        index += 3
    return tuple(words)


def parse_synced(raw: str) -> tuple[LyricLine, ...]:
    """Turn an LRCLIB syncedLyrics string into lines ordered by time."""

    offset = 0.0
    found = _OFFSET.search(str(raw or ""))
    if found:
        offset = int(found.group(1)) / 1000.0
    lines: list[LyricLine] = []
    for row in str(raw or "").splitlines():
        stamps = list(_STAMP.finditer(row))
        if not stamps:
            continue
        body = row[stamps[-1].end():]
        if body.lower().startswith("[") and ":" in body.split("]", 1)[0]:
            continue
        words = _words(body, offset)
        text = "".join(word.text for word in words) if words else body
        text = " ".join(text.split())
        if not text:
            continue
        for stamp in stamps:
            lines.append(LyricLine(_seconds(stamp.group(1), stamp.group(2), offset), text, words))
    lines.sort(key=lambda line: line.at)
    return tuple(lines)


def active_index(lines: tuple[LyricLine, ...], position: float) -> int:
    """Index of the line being sung, or -1 before the first line."""

    chosen = -1
    moment = max(0.0, float(position))
    for index, line in enumerate(lines):
        if line.at <= moment + 0.08:
            chosen = index
        else:
            break
    return chosen


def line_end(lines: tuple[LyricLine, ...], index: int) -> float:
    if index < 0 or index >= len(lines):
        return 0.0
    if index + 1 < len(lines):
        return max(lines[index].at + 0.35, lines[index + 1].at)
    return lines[index].at + 4.0
