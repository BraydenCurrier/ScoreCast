"""Broadcast touchdown intro that plays before the normal alert.

A rounded TOUCHDOWN bar wipes in with the scoring team's logo on both
ends. Condensed letters overlap the bar, fill across in team color, then
the bar settles into team-color end caps. Layout follows the live board
width.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common.board import BOARD_HEIGHT, board_width
from common.fonts import print_gfx_5x7
from common.logo_store import load_logo


INTRO_SECONDS = 3.0

WHITE = (248, 250, 252)
SILVER = (168, 176, 188)
INK = (18, 26, 40)
BLACK = (0, 0, 0)
BAR = (244, 247, 250)
SETTLED = (12, 16, 28)
OUTLINE = (6, 8, 14)

FONT_CANDIDATES = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
)

# Fallback caps if no bold sans font is installed.
GLYPHS = {
    "T": (
        "######",
        "######",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
        "..##..",
    ),
    "O": (
        ".####.",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        ".####.",
    ),
    "U": (
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        ".####.",
    ),
    "C": (
        ".####.",
        "##..##",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##....",
        "##..##",
        ".####.",
    ),
    "H": (
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "######",
        "######",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
    ),
    "D": (
        "#####.",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "#####.",
    ),
    "W": (
        "##....##",
        "##....##",
        "##....##",
        "##....##",
        "##....##",
        "##.##.##",
        "##.##.##",
        "##.##.##",
        "###..###",
        "###..###",
        "##....##",
        "##....##",
        "##....##",
        "##....##",
        "##....##",
    ),
    "N": (
        "##..##",
        "###.##",
        "###.##",
        "##.#.#",
        "##.#.#",
        "##.#.#",
        "##.###",
        "##.###",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
        "##..##",
    ),
}


def _clamp(value, low, high):
    return max(low, min(high, value))


def _mix(start, end, amount):
    amount = _clamp(float(amount), 0.0, 1.0)
    return tuple(
        int(round(left + (right - left) * amount))
        for left, right in zip(start, end)
    )


def _ease(amount):
    amount = _clamp(float(amount), 0.0, 1.0)
    return 1.0 - (1.0 - amount) ** 3


def _attr(alert, name, default):
    if alert is None:
        return default
    value = getattr(alert, name, default)
    return default if value is None else value


def _layout(width):
    wide = width >= 280
    return {
        "side": 56 if wide else 28,
        "bar_h": 12 if wide else 12,
        "radius": 4,
        "logo": 20 if wide else 16,
        "letter_h": 30 if wide else 28,
        "squeeze": 0.68 if wide else 0.58,
        "gap": 10 if wide else 8,
    }


def _font_path():
    for path in FONT_CANDIDATES:
        if path.is_file():
            return path
    return None


def _fallback_stamp(text, height, room):
    gap = 1
    width = sum(len(GLYPHS[ch][0]) for ch in text) + gap * (len(text) - 1)
    mask = Image.new("L", (width, 15), 0)
    pixels = mask.load()
    cursor = 0
    for index, char in enumerate(text):
        glyph = GLYPHS[char]
        for y, row in enumerate(glyph):
            for dx, bit in enumerate(row):
                if bit == "#":
                    pixels[cursor + dx, y] = 255
        cursor += len(glyph[0])
        if index != len(text) - 1:
            cursor += gap
    return mask.resize((room, height), Image.Resampling.NEAREST)


@lru_cache(maxsize=8)
def _letter_mask(width):
    layout = _layout(width)
    room = max(24, width - layout["side"] * 2 - layout["gap"])
    height = layout["letter_h"]
    font_path = _font_path()
    if font_path is None:
        return _fallback_stamp("TOUCHDOWN", height, room)

    font = ImageFont.truetype(str(font_path), 80)
    text = "TOUCHDOWN"
    bbox = font.getbbox(text)
    stamp = Image.new(
        "L",
        (bbox[2] - bbox[0] + 10, bbox[3] - bbox[1] + 10),
        0,
    )
    ImageDraw.Draw(stamp).text(
        (5 - bbox[0], 5 - bbox[1]),
        text,
        font=font,
        fill=255,
    )
    squeezed = max(1, int(round(stamp.width * layout["squeeze"])))
    stamp = stamp.resize((squeezed, stamp.height), Image.Resampling.LANCZOS)
    ink = stamp.getbbox()
    if ink:
        stamp = stamp.crop(ink)
    fitted_w = max(1, int(round(stamp.width * (height / max(1, stamp.height)))))
    stamp = stamp.resize((fitted_w, height), Image.Resampling.LANCZOS)
    if stamp.width > room:
        stamp = stamp.resize((room, height), Image.Resampling.LANCZOS)
    return stamp


def _metal(y, height, base):
    amount = y / max(1, height - 1)
    if amount < 0.14:
        return _mix(base, (255, 255, 255), 0.70)
    if amount < 0.30:
        return _mix(base, (255, 255, 255), 0.22)
    if amount > 0.84:
        return _mix(base, (0, 0, 0), 0.30)
    return base


def _paste_logo(banner, league, team, x, y, size):
    try:
        logo = load_logo(league, team).resize(
            (size, size),
            Image.Resampling.LANCZOS,
        )
    except (FileNotFoundError, ValueError, OSError):
        return False
    banner.paste(logo, (x, y), logo)
    return True


def _draw_banner(
    image,
    *,
    width,
    height,
    primary,
    league,
    team,
    wipe,
    fill,
    brighten,
    settle,
    shine,
):
    if wipe <= 0.0:
        return

    layout = _layout(width)
    side = layout["side"]
    bar_h = layout["bar_h"]
    radius = layout["radius"]
    bar_top = (height - bar_h) // 2
    bar_bot = bar_top + bar_h - 1

    panel = _mix(BAR, primary, settle)
    center = _mix(BAR, SETTLED, min(1.0, settle * 1.15))

    banner = Image.new("RGB", (width, height), BLACK)
    draw = ImageDraw.Draw(banner)
    draw.rounded_rectangle(
        (0, bar_top, width - 1, bar_bot),
        radius=radius,
        fill=center,
    )
    draw.rectangle((radius + 2, bar_top, side - 1, bar_bot), fill=panel)
    draw.rectangle((width - side, bar_top, width - radius - 3, bar_bot), fill=panel)
    tips = Image.new("RGB", (width, height), BLACK)
    tip_draw = ImageDraw.Draw(tips)
    tip_draw.rounded_rectangle(
        (0, bar_top, width - 1, bar_bot),
        radius=radius,
        fill=panel,
    )
    tip_w = radius + 2
    banner.paste(tips.crop((0, bar_top, tip_w, bar_bot + 1)), (0, bar_top))
    banner.paste(
        tips.crop((width - tip_w, bar_top, width, bar_bot + 1)),
        (width - tip_w, bar_top),
    )
    draw.line(
        (radius, bar_top, width - 1 - radius, bar_top),
        fill=_mix(WHITE, panel, 0.28),
    )
    draw.line(
        (radius, bar_bot, width - 1 - radius, bar_bot),
        fill=_mix(center, BLACK, 0.25),
    )

    logo_size = layout["logo"]
    logo_y = (height - logo_size) // 2
    left_logo_x = max(1, (side - logo_size) // 2)
    right_logo_x = width - side + max(1, (side - logo_size) // 2)
    drew_left = bool(league and team) and _paste_logo(
        banner, league, team, left_logo_x, logo_y, logo_size
    )
    drew_right = bool(league and team) and _paste_logo(
        banner, league, team, right_logo_x, logo_y, logo_size
    )
    if not drew_left:
        print_gfx_5x7(draw, str(team)[:3], 3, bar_top + 3, WHITE)
    if not drew_right:
        print_gfx_5x7(draw, str(team)[:3], width - side + 3, bar_top + 3, WHITE)

    mask = _letter_mask(width)
    if mask.height > height:
        mask = mask.resize((mask.width, height), Image.Resampling.LANCZOS)
    text_x = (width - mask.width) // 2
    text_y = (height - mask.height) // 2

    hard = mask.point(lambda value: 255 if value > 70 else 0)
    outline = hard.filter(ImageFilter.MaxFilter(3))
    pixels = banner.load()
    mask_px = mask.load()
    hard_px = hard.load()
    outline_px = outline.load()
    sweep = int(round(fill * (mask.width + 8))) - 4
    shine_x = int(round(-6 + shine * (mask.width + 12)))

    for y in range(mask.height):
        for x in range(mask.width):
            gx = text_x + x
            gy = text_y + y
            if not (0 <= gx < width and 0 <= gy < height):
                continue
            if outline_px[x, y] > 40 and hard_px[x, y] < 128:
                pixels[gx, gy] = _mix(
                    pixels[gx, gy],
                    OUTLINE,
                    min(1.0, outline_px[x, y] / 255.0),
                )

    for y in range(mask.height):
        for x in range(mask.width):
            alpha = mask_px[x, y]
            if alpha < 24:
                continue
            gx = text_x + x
            gy = text_y + y
            if not (0 <= gx < width and 0 <= gy < height):
                continue
            if settle > 0.0:
                base = _mix(SILVER, WHITE, settle)
            elif brighten > 0.0:
                filled = primary if x <= sweep or fill >= 1.0 else INK
                base = _mix(filled, SILVER, brighten)
            elif x <= sweep:
                base = primary
            else:
                base = INK
            color = _metal(y, mask.height, base)
            if 0.0 < shine < 1.0 and abs(x - shine_x) <= 7:
                color = _mix(
                    color,
                    WHITE,
                    0.72 if abs(x - shine_x) <= 2 else 0.34,
                )
            pixels[gx, gy] = _mix(pixels[gx, gy], color, alpha / 255.0)

    if 0.0 < shine < 1.0:
        bar_shine = int(round(-16 + shine * (width + 32)))
        for x in range(bar_shine, bar_shine + 12):
            if 0 <= x < width:
                for y in range(bar_top + 1, bar_bot):
                    mx = x - text_x
                    my = y - text_y
                    if (
                        0 <= mx < mask.width
                        and 0 <= my < mask.height
                        and hard_px[mx, my] >= 128
                    ):
                        continue
                    pixels[x, y] = _mix(
                        pixels[x, y],
                        WHITE,
                        0.55 if abs(x - bar_shine - 6) < 3 else 0.22,
                    )

    visible = int(round(width * _ease(wipe)))
    visible = _clamp(visible, 1, width)
    image.paste(banner.crop((0, 0, visible, height)), (0, 0))


def render_touchdown_intro(
    elapsed,
    *,
    width=None,
    height=None,
    primary=(180, 30, 40),
    accent=(255, 255, 255),
    alert=None,
):
    """One intro frame. `elapsed` is seconds since the touchdown alert began."""
    width = max(32, int(width or board_width()))
    height = max(16, int(height or BOARD_HEIGHT))
    elapsed = _clamp(float(elapsed), 0.0, INTRO_SECONDS)
    primary = tuple(int(channel) for channel in primary[:3])
    del accent

    league = str(_attr(alert, "league", "nfl") or "nfl")
    team = str(_attr(alert, "team", "KC") or "KC").upper()

    image = Image.new("RGB", (width, height), BLACK)
    wipe = _clamp((elapsed + 0.02) / 0.52, 0.0, 1.0)
    fill = _clamp((elapsed - 0.54) / 0.68, 0.0, 1.0)
    brighten = _clamp((elapsed - 1.24) / 0.26, 0.0, 1.0)
    settle = _clamp((elapsed - 1.50) / 0.38, 0.0, 1.0)
    shine = _clamp((elapsed - 1.96) / 0.64, 0.0, 1.0)
    if shine >= 1.0:
        shine = 0.0
    _draw_banner(
        image,
        width=width,
        height=height,
        primary=primary,
        league=league,
        team=team,
        wipe=wipe,
        fill=fill,
        brighten=brighten,
        settle=settle,
        shine=shine,
    )
    return image
