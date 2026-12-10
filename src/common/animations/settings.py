"""Animation preferences stored with the rest of the board settings.

Missing keys mean Balanced. An existing settings file gains the block
the next time it is loaded, without clearing anything else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


PRESETS = ("off", "balanced", "broadcast")
SPEEDS = ("faster", "normal", "slower")

_SPEED_SCALE = {
    "faster": 0.85,
    "normal": 1.0,
    "slower": 1.15,
}

# Balanced sits in the middle of the requested ranges.
# Broadcast is a little longer and uses the wider wipes.
_TRANSITION_BASE = {
    "balanced": 0.28,
    "broadcast": 0.32,
}
_SCORE_BASE = {
    "balanced": 0.38,
    "broadcast": 0.42,
}


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _choice(value: Any, options: tuple[str, ...], default: str) -> str:
    text = str(value or "").strip().lower()
    if text in options:
        return text
    return default


@dataclass(frozen=True)
class AnimationPrefs:
    preset: str = "balanced"
    transitions: bool = True
    scores: bool = True
    alerts: bool = True
    startup: bool = True
    speed: str = "normal"
    reduced_motion: bool = False

    @property
    def expressive(self) -> bool:
        return self.preset == "broadcast"

    @property
    def motion(self) -> bool:
        return self.preset != "off" and not self.reduced_motion

    @property
    def transition_motion(self) -> bool:
        return False

    @property
    def score_motion(self) -> bool:
        return self.motion and self.scores

    @property
    def alert_motion(self) -> bool:
        return False

    @property
    def startup_motion(self) -> bool:
        return False

    def transition_seconds(self) -> float:
        base = _TRANSITION_BASE["broadcast" if self.expressive else "balanced"]
        scaled = base * _SPEED_SCALE.get(self.speed, 1.0)
        return max(0.20, min(0.35, scaled))

    def score_seconds(self) -> float:
        base = _SCORE_BASE["broadcast" if self.expressive else "balanced"]
        scaled = base * _SPEED_SCALE.get(self.speed, 1.0)
        return max(0.30, min(0.45, scaled))

    def as_dict(self) -> dict[str, Any]:
        return {
            "preset": self.preset,
            "transitions": self.transitions,
            "scores": self.scores,
            "alerts": self.alerts,
            "startup": self.startup,
            "speed": self.speed,
            "reduced_motion": self.reduced_motion,
        }


def resolve_animation_settings(settings: dict[str, Any] | None) -> AnimationPrefs:
    raw = {}
    if isinstance(settings, dict):
        candidate = settings.get("animations")
        if isinstance(candidate, dict):
            raw = candidate

    preset = _choice(raw.get("preset"), PRESETS, "balanced")
    if preset == "off":
        transitions = False
        scores = False
        alerts = False
        startup = False
    else:
        transitions = _bool(raw.get("transitions"), True)
        scores = _bool(raw.get("scores"), True)
        alerts = _bool(raw.get("alerts"), True)
        startup = _bool(raw.get("startup"), True)

    return AnimationPrefs(
        preset=preset,
        transitions=transitions,
        scores=scores,
        alerts=alerts,
        startup=startup,
        speed=_choice(raw.get("speed"), SPEEDS, "normal"),
        reduced_motion=_bool(raw.get("reduced_motion"), False),
    )


def animation_settings_from_form(form: Any) -> dict[str, Any]:
    """Normalize the settings-page fields. Unchecked boxes are off."""
    preset = _choice(form.get("animation_preset"), PRESETS, "balanced")
    speed = _choice(form.get("animation_speed"), SPEEDS, "normal")
    reduced = form.get("animation_reduced") == "1"
    if preset == "off":
        flags = {
            "transitions": False,
            "scores": False,
            "alerts": False,
            "startup": False,
        }
    else:
        flags = {
            "transitions": form.get("animation_transitions") == "1",
            "scores": form.get("animation_scores") == "1",
            "alerts": form.get("animation_alerts") == "1",
            "startup": form.get("animation_startup") == "1",
        }
    return {
        "preset": preset,
        "speed": speed,
        "reduced_motion": reduced,
        **flags,
    }
