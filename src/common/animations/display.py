"""Mode transitions for frames the display loop has already chosen.

The loop keeps its priority order. This director only blends the
previous picture into the next one when the mode or the content
identity changes. A new frame, a settings change, or an error snaps
back to the static picture instead of leaving the panel mid-wipe.
"""

from __future__ import annotations

from common.animations.composite import choose_effect, composite
from common.animations.easing import ease_out_cubic
from common.animations.engine import (
    PRIORITY_ALERT,
    PRIORITY_NOTICE,
    PRIORITY_SYSTEM,
    PRIORITY_TRANSITION,
    set_board_priority,
)
from common.animations.settings import resolve_animation_settings


_SYSTEM = {"setup", "sleep"}
_SPECIAL_BOARDS = {"players", "fantasy", "bets"}


def strip_identity(kinds) -> tuple:
    """Identity for the scrolling board.

    A mixed slate stays one ticker, so a refresh does not wipe.
    A board that is only one sport, or only player cards, fantasy,
    or bet slips, changes identity when that choice changes.
    """
    unique = []
    for kind in kinds or ():
        if kind not in unique:
            unique.append(kind)
    if len(unique) == 1 and unique[0] in _SPECIAL_BOARDS:
        return ("board", unique[0])
    if len(unique) == 1:
        return ("ticker", unique[0])
    return ("ticker",)


class DisplayDirector:
    def __init__(self):
        self.identity = None
        self.previous = None
        self.on_strip = False
        self.transition = None
        self.buffer = None
        self.incoming = None
        self._outgoing = None

    @property
    def active(self) -> bool:
        return self.transition is not None

    def reset(self) -> None:
        self.identity = None
        self.previous = None
        self.on_strip = False
        self.transition = None
        self.buffer = None
        self.incoming = None
        self._outgoing = None
        set_board_priority(PRIORITY_TRANSITION)

    def seed(self, image, identity) -> None:
        self.transition = None
        self.identity = tuple(identity)
        self.previous = image
        self.on_strip = False
        self.incoming = image

    def snap(self, image, identity) -> None:
        self.seed(image, identity)
        kind = self.identity[0] if self.identity else ""
        if kind in _SYSTEM:
            set_board_priority(PRIORITY_SYSTEM)

    def remember(self, image) -> None:
        """Hold a snapshot of the scrolling board before leaving it."""
        self.previous = image
        self.on_strip = False

    def mark_strip(self, identity) -> None:
        self.identity = tuple(identity)
        if self.transition is None:
            self.on_strip = True
            self.previous = None

    def needs(self, identity) -> bool:
        identity = tuple(identity)
        if self.transition is not None:
            return True
        return self.identity != identity

    def cancel(self) -> None:
        self.transition = None
        self._outgoing = None

    def show(
        self,
        image,
        identity,
        *,
        now,
        settings=None,
        accent=None,
        animate=True,
        priority=None,
    ):
        try:
            return self._show(
                image,
                tuple(identity),
                now=float(now),
                settings=settings,
                accent=accent,
                animate=animate,
                priority=priority,
            )
        except Exception:
            self.transition = None
            self._outgoing = None
            self.identity = tuple(identity) if identity is not None else None
            self.previous = image
            self.on_strip = False
            self.incoming = image
            return image

    def _priority_for(self, identity, priority):
        if priority is not None:
            return int(priority)
        kind = identity[0] if identity else ""
        if kind in _SYSTEM:
            return PRIORITY_SYSTEM
        if kind == "alert":
            return PRIORITY_ALERT
        if kind == "notice":
            return PRIORITY_NOTICE
        return PRIORITY_TRANSITION

    def _motion_allowed(self, identity, prefs, animate) -> bool:
        # Screens replace each other immediately. Score digits still slide
        # inside the scorecard; that does not use this blend.
        return False

    def _show(self, image, identity, *, now, settings, accent, animate, priority):
        prefs = resolve_animation_settings(settings if isinstance(settings, dict) else {})
        level = self._priority_for(identity, priority)
        set_board_priority(level)

        if image is None:
            return image

        if not self._motion_allowed(identity, prefs, animate):
            self.transition = None
            self._outgoing = None
            self.identity = identity
            self.previous = image
            self.on_strip = False
            self.incoming = image
            return image

        if self.transition is not None and self.transition["identity"] == identity:
            self.incoming = image
            return self._frame(now, image)

        if self.identity == identity and self.transition is None:
            self.previous = image
            self.incoming = image
            self.on_strip = False
            return image

        outgoing = self._outgoing_copy()
        if outgoing is None:
            self.identity = identity
            self.previous = image
            self.incoming = image
            self.on_strip = False
            return image

        self._outgoing = outgoing
        self.incoming = image
        self.identity = identity
        self.on_strip = False
        self.transition = {
            "identity": identity,
            "effect": choose_effect(self._outgoing_identity(outgoing), identity, prefs.expressive),
            "started": now,
            "duration": prefs.transition_seconds(),
            "accent": accent,
            "from": self._from_identity,
        }
        return self._frame(now, image)

    def _outgoing_copy(self):
        # Remember the identity we are leaving before the caller
        # replaces it. A transition already on screen contributes its
        # current pixels, not the frame it started from.
        self._from_identity = self.identity
        if self.transition is not None and self.buffer is not None:
            return self.buffer.copy()
        if self.previous is not None:
            return self.previous.copy()
        return None

    def _outgoing_identity(self, _outgoing):
        return getattr(self, "_from_identity", None)

    def _frame(self, now, image):
        transition = self.transition
        if transition is None:
            return image
        duration = float(transition["duration"])
        elapsed = now - float(transition["started"])
        if duration <= 0.0 or elapsed >= duration:
            self.transition = None
            self._outgoing = None
            self.previous = image
            self.incoming = image
            return image

        progress = ease_out_cubic(elapsed / duration)
        self.buffer = composite(
            transition["effect"],
            self._outgoing,
            image,
            progress,
            accent=transition.get("accent"),
            out=self.buffer,
        )
        return self.buffer
