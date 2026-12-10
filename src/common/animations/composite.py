"""Pixel compositors for the 384x32 matrix.

Wipes and slides use whole pixels. The crossfade is only used for the
short, quiet handoffs. Effects write into a caller-owned buffer when
one is provided so a transition does not allocate a frame every tick.
"""

from __future__ import annotations

from PIL import Image


BRAND_BLUE = (37, 99, 235)
BRAND_CYAN = (0, 212, 255)


def _rgb(color, fallback):
    if (
        isinstance(color, tuple)
        and len(color) >= 3
        and all(isinstance(channel, int) for channel in color[:3])
    ):
        return tuple(int(channel) for channel in color[:3])
    return fallback


def accent_pair(accent):
    if (
        isinstance(accent, tuple)
        and len(accent) == 2
        and isinstance(accent[0], tuple)
    ):
        return (
            _rgb(accent[0], BRAND_BLUE),
            _rgb(accent[1], BRAND_CYAN),
        )
    if isinstance(accent, tuple) and len(accent) >= 3 and isinstance(accent[0], int):
        color = _rgb(accent, BRAND_BLUE)
        return color, color
    return BRAND_BLUE, BRAND_CYAN


def _fit(image: Image.Image, size, mode) -> Image.Image:
    if image is None:
        return Image.new(mode, size)
    if image.size == size and image.mode == mode:
        return image
    canvas = Image.new(mode, size)
    canvas.paste(image, (0, 0))
    return canvas


def _buffer(out, size, mode) -> Image.Image:
    if out is None or out.size != size or out.mode != mode:
        return Image.new(mode, size)
    return out


def composite(effect, outgoing, incoming, progress, accent=None, out=None):
    """Return one frame. Progress 0 is outgoing. Progress 1 is incoming."""
    if incoming is None:
        return outgoing
    progress = 0.0 if progress <= 0.0 else 1.0 if progress >= 1.0 else float(progress)
    if outgoing is None or progress >= 1.0:
        return incoming
    if progress <= 0.0:
        return outgoing

    size = incoming.size
    mode = incoming.mode
    source = _fit(outgoing, size, mode)
    dest = incoming if incoming.size == size and incoming.mode == mode else _fit(incoming, size, mode)
    image = _buffer(out, size, mode)
    name = str(effect or "wipe")

    if name == "vertical":
        _vertical(image, source, dest, progress)
    elif name == "reveal":
        _reveal(image, source, dest, progress)
    elif name == "diagonal":
        _diagonal(image, source, dest, progress, accent)
    elif name == "crossfade":
        _crossfade(image, source, dest, progress)
    else:
        _wipe(image, source, dest, progress)
    return image


def _wipe(image, source, dest, progress):
    width, height = image.size
    cut = int(round(progress * width))
    cut = max(0, min(width, cut))
    if cut <= 0:
        image.paste(source, (0, 0))
        return
    if cut >= width:
        image.paste(dest, (0, 0))
        return
    image.paste(dest.crop((0, 0, cut, height)), (0, 0))
    image.paste(source.crop((cut, 0, width, height)), (cut, 0))


def _vertical(image, source, dest, progress):
    width, height = image.size
    shift = int(round(progress * height))
    shift = max(0, min(height, shift))
    if shift <= 0:
        image.paste(source, (0, 0))
        return
    if shift >= height:
        image.paste(dest, (0, 0))
        return
    image.paste(source.crop((0, shift, width, height)), (0, 0))
    image.paste(dest.crop((0, 0, width, shift)), (0, height - shift))


def _reveal(image, source, dest, progress):
    width, height = image.size
    image.paste(source, (0, 0))
    half = width / 2.0
    reveal = int(round(progress * half))
    if reveal <= 0:
        return
    left = max(0, int(half) - reveal)
    right = min(width, int(half) + reveal)
    if right <= left:
        return
    image.paste(dest.crop((left, 0, right, height)), (left, 0))


def _crossfade(image, source, dest, progress):
    # Quantize so a short fade stays in a few readable steps.
    step = round(progress * 4.0) / 4.0
    if step <= 0.0:
        image.paste(source, (0, 0))
        return
    if step >= 1.0:
        image.paste(dest, (0, 0))
        return
    blended = Image.blend(source, dest, step)
    image.paste(blended, (0, 0))


def _diagonal(image, source, dest, progress, accent):
    width, height = image.size
    primary, _secondary = accent_pair(accent)
    span = max(1, width + height)
    cut = progress * span
    band = 5.0
    source_px = source.load()
    dest_px = dest.load()
    out_px = image.load()
    for y in range(height):
        threshold = cut - y
        band_start = threshold - band
        for x in range(width):
            if x < band_start:
                out_px[x, y] = dest_px[x, y]
            elif x < threshold:
                out_px[x, y] = primary
            else:
                out_px[x, y] = source_px[x, y]


def choose_effect(previous, current, expressive: bool) -> str:
    """Pick one effect from the kind of change. Never random."""
    previous_kind = previous[0] if previous else ""
    current_kind = current[0] if current else ""

    if current_kind == "alert":
        return "diagonal" if expressive else "vertical"
    if previous_kind == "alert":
        return "crossfade" if expressive else "vertical"

    if previous_kind == "focus" and current_kind == "focus":
        previous_sport = previous[1] if len(previous) > 1 else ""
        current_sport = current[1] if len(current) > 1 else ""
        if previous_sport != current_sport:
            return "diagonal" if expressive else "wipe"
        return "vertical"

    if current_kind == "standby":
        return "crossfade" if expressive else "vertical"
    if previous_kind == "standby" or previous_kind == "startup":
        return "reveal" if expressive else "wipe"

    if current_kind == "message":
        return "reveal" if expressive else "wipe"
    if previous_kind == "message":
        return "wipe"

    if current_kind in {"bet", "board"} or previous_kind in {"bet", "board"}:
        return "reveal" if expressive and current_kind == "board" else "wipe"

    if {previous_kind, current_kind} <= {"ticker", "focus", "board"} and (
        "focus" in {previous_kind, current_kind}
    ):
        if expressive and current_kind == "focus":
            return "diagonal"
        return "wipe"

    if previous_kind == "ticker" and current_kind == "ticker":
        return "wipe"

    return "wipe"
