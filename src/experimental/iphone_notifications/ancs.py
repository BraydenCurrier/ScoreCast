"""ANCS control-point session.

One command is outstanding at a time. Data Source fragments are appended
until the reply that was requested is complete, or until it times out.
"""

from __future__ import annotations

import time
from collections import deque

from experimental.iphone_notifications.parser import (
    MAX_BUFFER,
    ParseError,
    attributes_to_request,
    build_get_app_attributes,
    build_get_notification_attributes,
    parse_app_attributes,
    parse_notification_attributes,
    parse_notification_source,
)

RESPONSE_TIMEOUT = 3.0
WRITE_QUEUE_LIMIT = 8


class AncsEngine:
    def __init__(self):
        self._buffer = bytearray()
        self._writes: deque[dict] = deque()
        self._inflight: dict | None = None
        self.waiting = False
        self._started = 0.0
        self.app_names: dict[str, str] = {}

    def reset(self) -> None:
        self._buffer.clear()
        self._writes.clear()
        self._inflight = None
        self.waiting = False
        self._started = 0.0
        self.app_names.clear()

    def parse_source(self, data: bytes):
        return parse_notification_source(data)

    def request_notification(self, uid: int, privacy: str, allow_all: bool = True) -> bool:
        attribute_ids = attributes_to_request(privacy, allow_all)
        if not attribute_ids:
            return False
        if len(self._writes) >= WRITE_QUEUE_LIMIT:
            return False
        self._writes.append({
            "kind": "notification",
            "uid": int(uid),
            "expected": len(attribute_ids),
            "packet": build_get_notification_attributes(uid, attribute_ids),
        })
        return True

    def request_app_name(self, app_id: str, known: set[str]) -> bool:
        ident = str(app_id or "").strip()
        key = ident.lower()
        if not ident or key in self.app_names or key in known:
            return False
        if any(item.get("app_id", "").lower() == key for item in self._writes):
            return False
        if self._inflight and str(self._inflight.get("app_id", "")).lower() == key:
            return False
        if len(self._writes) >= WRITE_QUEUE_LIMIT:
            return False
        self._writes.append({
            "kind": "app",
            "app_id": ident,
            "packet": build_get_app_attributes(ident),
        })
        return True

    def pop_packet(self, now: float | None = None) -> bytes | None:
        if self.waiting or not self._writes:
            return None
        self._inflight = self._writes.popleft()
        self._buffer.clear()
        self.waiting = True
        self._started = time.monotonic() if now is None else float(now)
        return bytes(self._inflight["packet"])

    def _failed(self) -> tuple[str, dict | None]:
        info = self.fail_inflight()
        if not info:
            return "bad", None
        return "bad", {"kind": info.get("kind") or "", "uid": info.get("uid")}

    def fail_inflight(self) -> dict | None:
        info = self._inflight
        self._inflight = None
        self.waiting = False
        self._buffer.clear()
        return info

    def timeout(self, now: float) -> dict | None:
        if not self.waiting or self._inflight is None:
            return None
        if float(now) - self._started < RESPONSE_TIMEOUT:
            return None
        return self.fail_inflight()

    def on_data(self, chunk: bytes) -> tuple[str, dict | None]:
        if not self.waiting or self._inflight is None:
            return "ignore", None
        if not isinstance(chunk, (bytes, bytearray)) or not chunk:
            return "need", None
        if len(self._buffer) + len(chunk) > MAX_BUFFER:
            return self._failed()
        self._buffer.extend(chunk)
        try:
            if self._inflight["kind"] == "notification":
                status, parsed, _consumed = parse_notification_attributes(
                    self._buffer,
                    int(self._inflight["expected"]),
                )
            else:
                status, parsed, _consumed = parse_app_attributes(self._buffer)
        except ParseError:
            return self._failed()
        if status == "need":
            return "need", None
        if status != "ok" or parsed is None:
            return self._failed()
        kind = str(self._inflight["kind"])
        if kind == "notification" and "uid" not in parsed:
            parsed["uid"] = self._inflight.get("uid")
        self._inflight = None
        self.waiting = False
        self._buffer.clear()
        return kind, parsed
