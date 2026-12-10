"""Animation tracks, cancellation, and event deduplication.

A track holds one animation. A higher-priority animation replaces a
lower one. Nothing is queued, so a burst of updates cannot grow without
bound. The display loop does not ask this module what to show. It only
uses the track when a future celebration needs to stay under an alert.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Callable

from common.animations.easing import ease_out_cubic


PRIORITY_SCORE = 20
PRIORITY_CELEBRATION = 30
PRIORITY_TRANSITION = 40
PRIORITY_MUSIC = 50
PRIORITY_NOTICE = 60
PRIORITY_ALERT = 80
PRIORITY_SYSTEM = 100

_board_priority = PRIORITY_TRANSITION


def board_priority() -> int:
    return _board_priority


def set_board_priority(priority: int) -> None:
    global _board_priority
    _board_priority = int(priority)


class Animation:
    """One interruptible, time-based animation."""

    def __init__(
        self,
        *,
        key: Any,
        duration: float,
        priority: int = PRIORITY_TRANSITION,
        easing: Callable[[float], float] = ease_out_cubic,
        interruptible: bool = True,
        now: float = 0.0,
    ):
        self.key = key
        self.duration = max(0.0, float(duration))
        self.priority = int(priority)
        self.easing = easing
        self.interruptible = bool(interruptible)
        self.started = float(now)
        self.cancelled = False
        self.finished = False

    def elapsed(self, now: float) -> float:
        return max(0.0, float(now) - self.started)

    def progress(self, now: float) -> float:
        if self.cancelled or self.finished:
            return 1.0
        if self.duration <= 0.0:
            return 1.0
        raw = self.elapsed(now) / self.duration
        if raw >= 1.0:
            return 1.0
        return self.easing(raw)

    def complete(self, now: float) -> bool:
        if self.cancelled or self.finished:
            return True
        return self.duration <= 0.0 or self.elapsed(now) >= self.duration

    def cancel(self) -> None:
        self.cancelled = True
        self.finished = True


class Channel:
    """Single slot. Higher priority wins. Same priority interrupts."""

    def __init__(self):
        self.current: Animation | None = None

    def play(self, animation: Animation) -> bool:
        current = self.current
        if (
            current is not None
            and not current.finished
            and not current.cancelled
        ):
            if animation.priority < current.priority:
                return False
            if (
                not current.interruptible
                and animation.priority <= current.priority
            ):
                return False
            current.cancel()
        self.current = animation
        return True

    def cancel(self) -> None:
        if self.current is not None:
            self.current.cancel()
        self.current = None

    def active(self, now: float) -> Animation | None:
        current = self.current
        if current is None:
            return None
        if current.complete(now):
            current.finished = True
            return None
        return current


class EventDeduper:
    """Remember the last token for each key.

    A repeated API payload returns False. The map forgets the oldest
    keys once it reaches `limit`.
    """

    def __init__(self, limit: int = 256):
        self.limit = max(1, int(limit))
        self._seen: OrderedDict[Any, str] = OrderedDict()

    def accept(self, key: Any, token: Any) -> bool:
        text = str(token)
        if self._seen.get(key) == text:
            return False
        self._seen[key] = text
        self._seen.move_to_end(key)
        while len(self._seen) > self.limit:
            self._seen.popitem(last=False)
        return True

    def __len__(self) -> int:
        return len(self._seen)

    def clear(self) -> None:
        self._seen.clear()


class CelebrationHooks:
    """Where later touchdown, goal, and home-run scenes will plug in.

    Requesting an unknown kind does nothing and returns False.
    """

    def __init__(self):
        self._handlers: dict[str, Callable[..., None]] = {}

    def register(self, kind: str, handler: Callable[..., None]) -> None:
        self._handlers[str(kind)] = handler

    def unregister(self, kind: str) -> None:
        self._handlers.pop(str(kind), None)

    def request(self, kind: str, game_id: Any, **payload: Any) -> bool:
        handler = self._handlers.get(str(kind))
        if handler is None:
            return False
        handler(game_id, payload)
        return True

    def clear(self) -> None:
        self._handlers.clear()


hooks = CelebrationHooks()


def request_celebration(kind: str, game_id: Any, **payload: Any) -> bool:
    """Ask for a celebration. Alerts and system screens block it."""
    if _board_priority >= PRIORITY_ALERT:
        return False
    try:
        return hooks.request(kind, game_id, **payload)
    except Exception:
        return False


def reset_engine() -> None:
    global _board_priority
    _board_priority = PRIORITY_TRANSITION
    hooks.clear()
