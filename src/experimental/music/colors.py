"""Accent colors chosen so they stay visible on the LED matrix."""

from __future__ import annotations

FALLBACKS = {
    "green": (80, 200, 140),
    "blue": (70, 140, 255),
    "purple": (170, 120, 255),
    "amber": (255, 170, 60),
    "auto": (80, 200, 140),
}


def fallback_color(name: str) -> tuple[int, int, int]:
    return FALLBACKS.get(str(name or "auto"), FALLBACKS["auto"])


def _luminance(red: int, green: int, blue: int) -> float:
    return (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255.0


def _saturation(red: int, green: int, blue: int) -> float:
    peak = max(red, green, blue)
    floor = min(red, green, blue)
    if peak <= 0:
        return 0.0
    return (peak - floor) / peak


def accent_from_image(image) -> tuple[int, int, int]:
    """Pick a saturated mid-tone. Near-black and near-white pixels are ignored."""

    if image is None:
        return FALLBACKS["auto"]
    sample = image.convert("RGB").resize((16, 16))
    buckets: dict[int, list[int]] = {}
    pixels = sample.get_flattened_data() if hasattr(sample, "get_flattened_data") else sample.getdata()
    for red, green, blue in pixels:
        if _luminance(red, green, blue) < 0.16 or _luminance(red, green, blue) > 0.90:
            continue
        if _saturation(red, green, blue) < 0.18:
            continue
        hue = int((red * 3 + green * 5 + blue * 7) / 32)
        weights = buckets.setdefault(hue, [0, 0, 0, 0])
        weights[0] += red
        weights[1] += green
        weights[2] += blue
        weights[3] += 1
    if not buckets:
        return FALLBACKS["auto"]
    red, green, blue, count = max(buckets.values(), key=lambda item: item[3])
    color = (red // count, green // count, blue // count)
    if _luminance(*color) < 0.22:
        return FALLBACKS["auto"]
    return color
