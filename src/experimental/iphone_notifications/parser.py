"""ANCS byte parsing.

Apple's Notification Source event is 8 bytes. Attribute replies on the
Data Source can arrive in fragments. The first fragment starts with the
command header. Later fragments continue the same byte stream. This
module checks lengths and stops at a fixed buffer size.
"""

from __future__ import annotations

from dataclasses import dataclass

COMMAND_GET_NOTIFICATION_ATTRIBUTES = 0
COMMAND_GET_APP_ATTRIBUTES = 1

EVENT_ADDED = 0
EVENT_MODIFIED = 1
EVENT_REMOVED = 2
EVENT_NAMES = {
    EVENT_ADDED: "added",
    EVENT_MODIFIED: "modified",
    EVENT_REMOVED: "removed",
}

FLAG_SILENT = 1 << 0
FLAG_IMPORTANT = 1 << 1
FLAG_PREEXISTING = 1 << 2

ATTR_APP_ID = 0
ATTR_TITLE = 1
ATTR_SUBTITLE = 2
ATTR_MESSAGE = 3
ATTR_DISPLAY_NAME = 0

VARIABLE_ATTRIBUTES = (ATTR_TITLE, ATTR_SUBTITLE, ATTR_MESSAGE)

TITLE_MAX = 96
SUBTITLE_MAX = 48
MESSAGE_MAX = 160
MAX_ATTRIBUTE = 512
MAX_BUFFER = 2048
MAX_TEXT = 180

ATTRIBUTE_LIMITS = {
    ATTR_TITLE: TITLE_MAX,
    ATTR_SUBTITLE: SUBTITLE_MAX,
    ATTR_MESSAGE: MESSAGE_MAX,
}


class ParseError(ValueError):
    """The bytes are not a usable ANCS message."""


@dataclass(frozen=True)
class SourceEvent:
    event_id: int
    event: str
    flags: int
    category_id: int
    category_count: int
    uid: int
    silent: bool
    important: bool
    pre_existing: bool


def decode_text(raw: bytes) -> str:
    """Decode one attribute. Invalid UTF-8 becomes the replacement character."""

    if not raw:
        return ""
    if len(raw) > MAX_ATTRIBUTE:
        raw = raw[:MAX_ATTRIBUTE]
    text = raw.decode("utf-8", errors="replace")
    text = text.replace("\x00", "").replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT]
    return text


def parse_notification_source(data: bytes) -> SourceEvent:
    """Parse one Notification Source GATT notification."""

    if not isinstance(data, (bytes, bytearray)):
        raise ParseError("Notification Source payload is not bytes")
    if len(data) < 8:
        raise ParseError("Notification Source payload is short")
    # Apple's event is 8 bytes. Extra trailing bytes are ignored.
    event_id = data[0]
    if event_id not in EVENT_NAMES:
        raise ParseError("Notification Source event id is not recognized")
    flags = data[1]
    category_id = data[2]
    category_count = data[3]
    uid = int.from_bytes(data[4:8], "little", signed=False)
    return SourceEvent(
        event_id=event_id,
        event=EVENT_NAMES[event_id],
        flags=flags,
        category_id=category_id,
        category_count=category_count,
        uid=uid,
        silent=bool(flags & FLAG_SILENT),
        important=bool(flags & FLAG_IMPORTANT),
        pre_existing=bool(flags & FLAG_PREEXISTING),
    )


def attributes_for_privacy(privacy: str) -> list[int]:
    """Attribute ids to request. Private mode requests nothing."""

    if privacy == "standard":
        return [ATTR_APP_ID, ATTR_TITLE]
    if privacy == "detailed":
        return [ATTR_APP_ID, ATTR_TITLE, ATTR_SUBTITLE, ATTR_MESSAGE]
    return []


def attributes_to_request(privacy: str, allow_all: bool = True) -> list[int]:
    """Attributes needed for this privacy level and app filter.

    A chosen app list needs the app id even in Private mode. The title
    and message are still omitted unless that privacy level asks for them.
    """

    ids = attributes_for_privacy(privacy)
    if allow_all or ATTR_APP_ID in ids:
        return ids
    return [ATTR_APP_ID]


def build_get_notification_attributes(uid: int, attribute_ids: list[int]) -> bytes:
    """Control Point command 0, Get Notification Attributes."""

    packet = bytearray()
    packet.append(COMMAND_GET_NOTIFICATION_ATTRIBUTES)
    packet += int(uid).to_bytes(4, "little", signed=False)
    for attribute_id in attribute_ids:
        packet.append(int(attribute_id) & 0xFF)
        if attribute_id in VARIABLE_ATTRIBUTES:
            limit = ATTRIBUTE_LIMITS.get(attribute_id, TITLE_MAX)
            packet += int(limit).to_bytes(2, "little", signed=False)
    return bytes(packet)


def build_get_app_attributes(app_id: str) -> bytes:
    """Control Point command 1, Get App Attributes, display name only."""

    ident = str(app_id or "").encode("utf-8", errors="ignore")[:120]
    packet = bytearray()
    packet.append(COMMAND_GET_APP_ATTRIBUTES)
    packet += ident
    packet.append(0)
    packet.append(ATTR_DISPLAY_NAME)
    return bytes(packet)


def parse_notification_attributes(data: bytes, expected: int) -> tuple[str, dict | None, int]:
    """Parse a Get Notification Attributes response.

    Returns ``need`` when more fragments are required, ``ok`` with the
    attributes and how many bytes were consumed, or ``bad``.
    """

    if not isinstance(data, (bytes, bytearray)):
        return "bad", None, 0
    if len(data) > MAX_BUFFER:
        return "bad", None, 0
    if expected < 1:
        return "bad", None, 0
    if not data:
        return "need", None, 0
    if data[0] != COMMAND_GET_NOTIFICATION_ATTRIBUTES:
        return "bad", None, 0
    if len(data) < 5:
        return "need", None, 0
    uid = int.from_bytes(data[1:5], "little", signed=False)
    index = 5
    attributes: dict[int, bytes] = {}
    count = 0
    while count < expected:
        if index >= len(data):
            return "need", None, 0
        if index + 3 > len(data):
            return "need", None, 0
        attribute_id = data[index]
        length = int.from_bytes(data[index + 1:index + 3], "little", signed=False)
        if length > MAX_ATTRIBUTE:
            return "bad", None, 0
        start = index + 3
        end = start + length
        if end > len(data):
            return "need", None, 0
        if end > MAX_BUFFER:
            return "bad", None, 0
        attributes[attribute_id] = bytes(data[start:end])
        index = end
        count += 1
    return "ok", {"uid": uid, "attributes": attributes}, index


def parse_app_attributes(data: bytes) -> tuple[str, dict | None, int]:
    """Parse a Get App Attributes response for one display name."""

    if not isinstance(data, (bytes, bytearray)):
        return "bad", None, 0
    if len(data) > MAX_BUFFER:
        return "bad", None, 0
    if not data:
        return "need", None, 0
    if data[0] != COMMAND_GET_APP_ATTRIBUTES:
        return "bad", None, 0
    try:
        end_id = data.index(0, 1)
    except ValueError:
        if len(data) > 160:
            return "bad", None, 0
        return "need", None, 0
    if end_id > 140:
        return "bad", None, 0
    app_id = decode_text(data[1:end_id])
    index = end_id + 1
    if index + 3 > len(data):
        return "need", None, 0
    length = int.from_bytes(data[index + 1:index + 3], "little", signed=False)
    if length > MAX_ATTRIBUTE:
        return "bad", None, 0
    end = index + 3 + length
    if end > len(data):
        return "need", None, 0
    name = decode_text(data[index + 3:end])
    return "ok", {"app_id": app_id, "name": name}, end
