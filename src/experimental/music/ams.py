"""Apple Media Service parsers.

The accessory subscribes and reads. It does not send playback commands.
Remote Command writes are intentionally unsupported.
"""

from __future__ import annotations

AMS_UUID = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
REMOTE_COMMAND_UUID = "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2"
ENTITY_UPDATE_UUID = "2f7cabce-808d-411f-9a0c-bb92ba96c102"
ENTITY_ATTRIBUTE_UUID = "c6b2f38c-23ab-46d8-a6ab-a3a870bbd5d7"

ENTITY_PLAYER = 0
ENTITY_QUEUE = 1
ENTITY_TRACK = 2

PLAYER_NAME = 0
PLAYER_PLAYBACK = 1
PLAYER_VOLUME = 2

QUEUE_INDEX = 0
QUEUE_COUNT = 1
QUEUE_SHUFFLE = 2
QUEUE_REPEAT = 3

TRACK_ARTIST = 0
TRACK_ALBUM = 1
TRACK_TITLE = 2
TRACK_DURATION = 3

PLAYER_ATTRIBUTES = (PLAYER_NAME, PLAYER_PLAYBACK, PLAYER_VOLUME)
TRACK_ATTRIBUTES = (TRACK_ARTIST, TRACK_ALBUM, TRACK_TITLE, TRACK_DURATION)
QUEUE_ATTRIBUTES = (QUEUE_INDEX, QUEUE_COUNT, QUEUE_SHUFFLE, QUEUE_REPEAT)

_STATES = {
    "0": "paused",
    "1": "playing",
    "2": "rewinding",
    "3": "fast_forward",
}


class AmsParseError(ValueError):
    pass


def remote_commands_enabled() -> bool:
    """Playback control stays off. Nothing may write the Remote Command characteristic."""

    return False


def subscription(entity: int, attributes: tuple[int, ...] | list[int]) -> bytes:
    return bytes([int(entity) & 0xFF, *[int(item) & 0xFF for item in attributes]])


def attribute_request(entity: int, attribute: int) -> bytes:
    return bytes([int(entity) & 0xFF, int(attribute) & 0xFF])


def supports_notify(flags) -> bool:
    """Entity Attribute on current iPhones is read/write and has no notify flag."""

    names = {str(flag).lower() for flag in (flags or [])}
    return "notify" in names or "indicate" in names


def subscriptions() -> tuple[bytes, bytes, bytes]:
    return (
        subscription(ENTITY_PLAYER, PLAYER_ATTRIBUTES),
        subscription(ENTITY_TRACK, TRACK_ATTRIBUTES),
        subscription(ENTITY_QUEUE, QUEUE_ATTRIBUTES),
    )


def parse_entity_update(data: bytes) -> dict:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 3:
        raise AmsParseError("short entity update")
    if data[0] not in {ENTITY_PLAYER, ENTITY_QUEUE, ENTITY_TRACK}:
        raise AmsParseError("unknown entity")
    value = bytes(data[3:]).decode("utf-8", errors="replace")
    return {
        "entity": int(data[0]),
        "attribute": int(data[1]),
        "truncated": bool(data[2] & 0x01),
        "value": value.replace("\x00", ""),
    }


def parse_entity_attribute(data: bytes) -> dict:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 2:
        raise AmsParseError("short entity attribute")
    if data[0] not in {ENTITY_PLAYER, ENTITY_QUEUE, ENTITY_TRACK}:
        raise AmsParseError("unknown entity")
    value = bytes(data[2:]).decode("utf-8", errors="replace").replace("\x00", "")
    return {
        "entity": int(data[0]),
        "attribute": int(data[1]),
        "truncated": False,
        "value": value,
    }


def parse_playback_info(value: str) -> tuple[str, float, float]:
    parts = [part.strip() for part in str(value or "").split(",")]
    state = _STATES.get(parts[0], "unknown") if parts and parts[0] else "unknown"
    try:
        rate = float(parts[1]) if len(parts) > 1 and parts[1] else 0.0
    except ValueError:
        rate = 0.0
    try:
        elapsed = float(parts[2]) if len(parts) > 2 and parts[2] else 0.0
    except ValueError:
        elapsed = 0.0
    if state == "paused":
        rate = 0.0
    if elapsed < 0:
        elapsed = 0.0
    if rate > 8:
        rate = 8.0
    if rate < -8:
        rate = -8.0
    return state, rate, elapsed


def parse_duration(value: str) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if number <= 0 or number > 24 * 60 * 60:
        return None
    return number
