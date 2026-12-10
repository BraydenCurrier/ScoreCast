"""LED layout for one experimental notification.

The board is 384 by 32. Text uses the same 5x7 font as the rest of the
ticker. Long lines scroll inside this frame. The display loop still owns
the transition back to the ticker.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from common.fonts import GFX_5X7, gfx_5x7_width, print_gfx_5x7

BOARD_WIDTH = 384
BOARD_HEIGHT = 32
TEXT_X = 16
TEXT_LIMIT = BOARD_WIDTH - TEXT_X - 2
SCROLL_SPEED = 24

_ICONS = {
    "message": (
        "01111110",
        "10000001",
        "10111101",
        "10000001",
        "10111101",
        "10000001",
        "01111110",
        "00011000",
    ),
    "phone": (
        "00011100",
        "00100010",
        "00100010",
        "00011100",
        "00001000",
        "00011100",
        "00100010",
        "00111110",
    ),
    "mail": (
        "01111110",
        "11111111",
        "10011001",
        "10011001",
        "10111101",
        "11000011",
        "11111111",
        "01111110",
    ),
    "calendar": (
        "01111110",
        "11111111",
        "10000001",
        "11111111",
        "10101001",
        "10101001",
        "10101001",
        "01111110",
    ),
    "teams": (
        "01100110",
        "01100110",
        "00000000",
        "01100110",
        "11100111",
        "01100110",
        "00100100",
        "00100100",
    ),
    "generic": (
        "00011000",
        "00111100",
        "01111110",
        "01111110",
        "00111100",
        "00011000",
        "00000000",
        "00011000",
    ),
}


@dataclass(frozen=True)
class RenderJob:
    label: str
    line: str
    accent: tuple[int, int, int]
    icon: str
    started: float
    identity: tuple


@dataclass
class RenderedNotice:
    image: Image.Image
    identity: tuple
    accent: tuple[int, int, int]


def board_text(value: str) -> str:
    """Keep characters the 5x7 font can draw."""

    kept = []
    for char in str(value or "").upper():
        if char in GFX_5X7:
            kept.append(char)
        elif char.isspace():
            kept.append(" ")
    return " ".join("".join(kept).split())[:96]


def _color(value) -> tuple[int, int, int]:
    if isinstance(value, tuple) and len(value) >= 3:
        try:
            return tuple(max(0, min(255, int(part))) for part in value[:3])
        except (TypeError, ValueError):
            pass
    return (90, 160, 255)


def _icon(draw, icon: str, color, x: int, y: int) -> None:
    rows = _ICONS.get(icon) or _ICONS["generic"]
    for row, bits in enumerate(rows):
        for col, bit in enumerate(bits):
            if bit == "1":
                draw.point((x + col, y + row), fill=color)


def _text_width(text: str) -> int:
    if not text:
        return 0
    return max(0, gfx_5x7_width(text))


def _draw_line(image, draw, text, x, y, color, now, started, limit) -> None:
    text = board_text(text)
    if not text:
        return
    width = _text_width(text)
    if width <= limit:
        print_gfx_5x7(draw, text, x, y, color)
        return
    gap = 24
    span = width + gap
    offset = int(max(0.0, float(now) - float(started)) * SCROLL_SPEED) % span
    strip = Image.new("RGB", (span + width + 2, 7), (0, 0, 0))
    strip_draw = ImageDraw.Draw(strip)
    print_gfx_5x7(strip_draw, text, 0, 0, color)
    print_gfx_5x7(strip_draw, text, span, 0, color)
    view = strip.crop((offset, 0, offset + limit, 7))
    image.paste(view, (x, y))


def _board_width() -> int:
    from common.board import board_width

    return board_width()


def fallback_image(accent) -> Image.Image:
    """A readable stand-in when the font cannot be drawn."""

    color = _color(accent)
    width = _board_width()
    image = Image.new("RGB", (width, BOARD_HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1, BOARD_HEIGHT - 1), fill=color)
    draw.rectangle((16, 6, min(width - 4, 92), 12), fill=color)
    draw.rectangle((16, 18, min(width - 4, 150), 24), fill=(255, 255, 255))
    return image


def render_notice(job: RenderJob, now: float) -> Image.Image:
    try:
        return _render(job, now)
    except Exception:
        return fallback_image(job.accent)


def _render(job: RenderJob, now: float) -> Image.Image:
    accent = _color(job.accent)
    width = _board_width()
    text_limit = width - TEXT_X - 2
    image = Image.new("RGB", (width, BOARD_HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1, BOARD_HEIGHT - 1), fill=accent)
    _icon(draw, job.icon, accent, 4, 12)
    _draw_line(
        image,
        draw,
        job.label,
        TEXT_X,
        4,
        accent,
        now,
        job.started,
        text_limit,
    )
    _draw_line(
        image,
        draw,
        job.line,
        TEXT_X,
        18,
        (255, 255, 255),
        now,
        job.started,
        text_limit,
    )
    return image
