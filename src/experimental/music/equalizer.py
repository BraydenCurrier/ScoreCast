"""Decorative bars. They are not synchronized to the song."""

from __future__ import annotations

import math


def bar_heights(
    now: float,
    *,
    count: int = 7,
    speed: float = 1.0,
    playing: bool = True,
    ceiling: int = 12,
) -> list[int]:
    count = max(5, min(12, int(count)))
    ceiling = max(2, int(ceiling))
    if not playing:
        return [2] * count
    moment = float(now) * max(0.4, min(2.5, float(speed)))
    heights = []
    for index in range(count):
        wave = math.sin(moment * (1.3 + index * 0.17) + index * 0.9)
        swell = math.sin(moment * 0.35 + index)
        amount = 0.5 + 0.5 * (0.65 * wave + 0.35 * swell)
        heights.append(2 + int(amount * (ceiling - 2)))
    return heights
