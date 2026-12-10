"""Easing curves for LED motion.

Every curve accepts any number and returns a value in 0..1.
Progress 0 and 1 stay exactly 0 and 1 so a finished frame can match
the static picture.
"""

from __future__ import annotations


def clamp(progress: float) -> float:
    if progress <= 0.0:
        return 0.0
    if progress >= 1.0:
        return 1.0
    return float(progress)


def linear(progress: float) -> float:
    return clamp(progress)


def ease_out_quad(progress: float) -> float:
    progress = clamp(progress)
    return 1.0 - (1.0 - progress) ** 2


def ease_out_cubic(progress: float) -> float:
    """The score-slide curve already used on the focus boards."""
    progress = clamp(progress)
    return 1.0 - (1.0 - progress) ** 3


def ease_in_out_cubic(progress: float) -> float:
    progress = clamp(progress)
    if progress < 0.5:
        return 4.0 * progress * progress * progress
    return 1.0 - ((-2.0 * progress + 2.0) ** 3) / 2.0
