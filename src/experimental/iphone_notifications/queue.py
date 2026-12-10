"""Small in-memory notification queue.

The queue shows one notice at a time, drops duplicates, and forgets
items that waited too long. Nothing here is written to disk.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from threading import RLock

MAX_PENDING = 4
MAX_HISTORY = 20
EXPIRE_SECONDS = 45.0
FLOOD_WINDOW = 8.0
FLOOD_LIMIT = 4
RECENT_LIMIT = 64


@dataclass
class BoardNotice:
    source: str
    uid: int
    label: str
    line: str
    accent: tuple[int, int, int]
    icon: str
    simulated: bool
    enqueued_at: float
    duration: float
    app_id: str = ""
    history_id: int = 0
    started_at: float | None = None


class NoticeQueue:
    def __init__(self):
        self._lock = RLock()
        self._pending: deque[BoardNotice] = deque()
        self._active: BoardNotice | None = None
        self._history: deque[dict] = deque(maxlen=MAX_HISTORY)
        self._next_history = 1
        self._open: dict[tuple[str, int], BoardNotice] = {}
        self._flood: deque[float] = deque()
        self._recent: OrderedDict[tuple[str, int], float] = OrderedDict()

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()
            self._active = None
            self._history.clear()
            self._open.clear()
            self._flood.clear()
            self._recent.clear()

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending) + (1 if self._active is not None else 0)

    def revise(self, history_id: int, **changes) -> None:
        with self._lock:
            self._mark(history_id, **changes)

    def scrub_details(self, privacy: str) -> None:
        with self._lock:
            for entry in self._history:
                if privacy == "private":
                    app = str(entry.get("app") or "")
                    entry["app"] = app.split(" · ", 1)[0][:80]
                entry["detail"] = ""

    def history(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._history]

    def has(self, source: str, uid: int) -> bool:
        with self._lock:
            return (source, int(uid)) in self._open

    def recently_finished(self, source: str, uid: int, now: float) -> bool:
        with self._lock:
            seen = self._recent.get((source, int(uid)))
            return seen is not None and float(now) - seen < 60.0

    def _remember(self, source: str, uid: int, now: float) -> None:
        key = (source, int(uid))
        self._recent[key] = float(now)
        self._recent.move_to_end(key)
        while len(self._recent) > RECENT_LIMIT:
            self._recent.popitem(last=False)

    def record(
        self,
        *,
        source_label: str,
        app: str,
        event: str,
        uid: int,
        displayed: bool,
        suppressed: str,
        simulated: bool,
        connection: str,
        detail: str,
        now: float | None = None,
    ) -> int:
        moment = time.localtime(now if now is not None else time.time())
        entry = {
            "at": time.strftime("%H:%M:%S", moment),
            "source": "Simulated" if simulated else source_label,
            "app": str(app or "")[:80],
            "event": str(event or "")[:24],
            "uid": int(uid),
            "displayed": bool(displayed),
            "suppressed": str(suppressed or "")[:32],
            "connection": str(connection or "")[:32],
            "detail": str(detail or "")[:120],
            "simulated": bool(simulated),
        }
        with self._lock:
            entry["id"] = self._next_history
            self._next_history += 1
            self._history.append(entry)
            return int(entry["id"])

    def _mark(self, history_id: int, **changes) -> None:
        for entry in self._history:
            if entry.get("id") == history_id:
                entry.update(changes)
                return

    def flooding(self, now: float, call: bool) -> bool:
        with self._lock:
            cutoff = float(now) - FLOOD_WINDOW
            while self._flood and self._flood[0] < cutoff:
                self._flood.popleft()
            if call:
                return False
            return len(self._flood) >= FLOOD_LIMIT

    def push(self, notice: BoardNotice, *, call: bool, history_id: int) -> str:
        """Queue a notice. Returns queued, duplicate, flood, or full."""

        now = notice.enqueued_at
        key = (notice.source, int(notice.uid))
        with self._lock:
            if key in self._open:
                return "duplicate"
            cutoff = float(now) - FLOOD_WINDOW
            while self._flood and self._flood[0] < cutoff:
                self._flood.popleft()
            if not call and len(self._flood) >= FLOOD_LIMIT:
                return "flood"
            if len(self._pending) >= MAX_PENDING:
                if not self._drop_oldest_unlocked(call):
                    return "full"
            notice.history_id = history_id
            if call:
                self._pending.appendleft(notice)
            else:
                self._pending.append(notice)
            self._open[key] = notice
            self._flood.append(float(now))
            return "queued"

    def _drop_oldest_unlocked(self, incoming_call: bool) -> bool:
        if len(self._pending) < MAX_PENDING:
            return True
        for index, notice in enumerate(self._pending):
            if notice.icon != "phone":
                removed = self._pending[index]
                del self._pending[index]
                self._open.pop((removed.source, removed.uid), None)
                self._mark(
                    removed.history_id,
                    displayed=False,
                    suppressed="queue-full",
                    detail="",
                )
                return True
        if incoming_call:
            return False
        return False

    def update(self, source: str, uid: int, *, label: str, line: str, app: str, detail: str) -> bool:
        key = (source, int(uid))
        with self._lock:
            notice = self._open.get(key)
            if notice is None:
                return False
            notice.label = label
            notice.line = line
            if notice.history_id:
                self._mark(notice.history_id, app=app[:80], detail=detail[:120])
            return True

    def relabel(self, app_id: str, label: str) -> None:
        ident = str(app_id or "").strip().lower()
        if not ident:
            return
        with self._lock:
            for notice in list(self._open.values()):
                if str(notice.app_id or "").strip().lower() != ident:
                    continue
                notice.label = label
                self._mark(notice.history_id, app=label[:80])

    def remove(self, source: str, uid: int, *, reason: str) -> bool:
        key = (source, int(uid))
        with self._lock:
            notice = self._open.pop(key, None)
            removed = False
            if notice is not None:
                self._pending = deque(item for item in self._pending if item is not notice)
                if self._active is notice:
                    self._active = None
                self._mark(
                    notice.history_id,
                    displayed=False,
                    suppressed=reason,
                    detail="",
                )
                removed = True
                self._remember(source, uid, time.monotonic())
            return removed

    def expire(self, now: float) -> None:
        with self._lock:
            kept: deque[BoardNotice] = deque()
            for notice in self._pending:
                if float(now) - notice.enqueued_at <= EXPIRE_SECONDS:
                    kept.append(notice)
                    continue
                self._open.pop((notice.source, notice.uid), None)
                self._mark(
                    notice.history_id,
                    displayed=False,
                    suppressed="expired",
                    detail="",
                )
            self._pending = kept

    def snapshot(self, now: float) -> tuple[str, str, tuple[int, int, int], str, float, tuple] | None:
        """Advance the active notice and return the fields the renderer needs."""

        with self._lock:
            active = self._active
            if active is not None and active.started_at is not None:
                if float(now) - active.started_at >= active.duration:
                    self._open.pop((active.source, active.uid), None)
                    self._remember(active.source, active.uid, now)
                    self._active = None
                    active = None
            if self._active is None:
                while self._pending:
                    notice = self._pending.popleft()
                    if float(now) - notice.enqueued_at > EXPIRE_SECONDS:
                        self._open.pop((notice.source, notice.uid), None)
                        self._mark(
                            notice.history_id,
                            displayed=False,
                            suppressed="expired",
                            detail="",
                        )
                        continue
                    notice.started_at = float(now)
                    self._active = notice
                    break
            active = self._active
            if active is None or active.started_at is None:
                return None
            return (
                active.label,
                active.line,
                active.accent,
                active.icon,
                active.started_at,
                ("notice", active.source, int(active.uid)),
            )
