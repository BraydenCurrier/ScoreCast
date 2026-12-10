"""Now Playing frames for the 384×32 matrix.

One player layout: cover, title, artist, elapsed time, and a progress bar.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from common.fonts import gfx_5x7_width, print_gfx_5x7
from experimental.iphone_notifications.renderer import board_text
from experimental.music.lyrics.parse import LyricLine, active_index, line_end
from experimental.music.playback import Playback

WIDTH = 384
HEIGHT = 32
ART = 32
TEXT_X = 38
MARGIN = 4
GAP = 6
TITLE_Y = 1
ARTIST_Y = 11
TIME_Y = 23
BAR_Y = 25
BAR_H = 3


@dataclass
class MusicFrame:
    image: Image.Image
    identity: tuple
    accent: tuple[int, int, int]
    animate: bool


def _width(text: str) -> int:
    if not text:
        return 0
    return max(0, gfx_5x7_width(text))


def _fit(text: str, limit: int, now: float, started: float, speed: int) -> tuple[str, int, bool]:
    label = board_text(text) or "-"
    width = _width(label)
    if width <= limit:
        return label, 0, False
    pause = 1.2
    elapsed = max(0.0, float(now) - float(started) - pause)
    offset = int(elapsed * max(8, int(speed)))
    return label, offset, True


def _fade_edge(image, x, y, columns, scale) -> None:
    for column in range(columns):
        px = x + column
        if px < 0 or px >= WIDTH:
            continue
        factor = scale[column]
        for row in range(7):
            py = y + row
            if py < 0 or py >= HEIGHT:
                continue
            red, green, blue = image.getpixel((px, py))
            image.putpixel((px, py), (int(red * factor), int(green * factor), int(blue * factor)))


def _draw_text(image, text, x, y, color, limit, offset, scrolling) -> None:
    if limit <= 0 or not text:
        return
    width = _width(text)
    if not scrolling:
        print_gfx_5x7(ImageDraw.Draw(image), text[:96], x, y, color)
        return
    gap = 24
    span = width + gap
    shift = offset % span
    strip = Image.new("RGB", (span + width + 2, 7), (0, 0, 0))
    pen = ImageDraw.Draw(strip)
    print_gfx_5x7(pen, text, 0, 0, color)
    print_gfx_5x7(pen, text, span, 0, color)
    image.paste(strip.crop((shift, 0, shift + limit, 7)), (x, y))
    if offset > 0:
        _fade_edge(image, x, y, 3, (0.15, 0.45, 0.75))
    _fade_edge(image, x + limit - 3, y, 3, (0.75, 0.45, 0.15))


def _clock(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = max(0, int(seconds))
    return f"{total // 60}:{total % 60:02d}"


def _bright(color: tuple[int, int, int]) -> tuple[int, int, int]:
    return tuple(min(255, max(214, int(channel * 0.3 + 190))) for channel in color)


def _progress(draw, x, y, width, ratio, color) -> None:
    if width <= 4 or ratio is None:
        return
    draw.rectangle((x, y, x + width - 1, y + BAR_H - 1), fill=(42, 42, 48))
    fill = max(0, min(width, int(round(width * ratio))))
    if fill > 0:
        draw.rectangle((x, y, x + fill - 1, y + BAR_H - 1), fill=color)
    head = x + max(0, fill - 1)
    head = min(head, x + width - 2)
    draw.rectangle((head, y - 1, head + 1, y + BAR_H), fill=_bright(color))


def _art(canvas, playback: Playback) -> None:
    if isinstance(playback.artwork, Image.Image):
        art = playback.artwork
        if art.size != (ART, ART):
            art = art.resize((ART, ART), Image.Resampling.BOX)
        if art.mode != "RGB":
            art = art.convert("RGB")
        canvas.paste(art, (0, 0))
        return
    plate = Image.new("RGB", (ART, ART), (8, 8, 10))
    pen = ImageDraw.Draw(plate)
    accent = playback.accent
    pen.ellipse((1, 1, 30, 30), outline=accent)
    pen.ellipse((7, 7, 24, 24), outline=accent)
    pen.ellipse((13, 13, 18, 18), fill=accent)
    pen.ellipse((15, 15, 16, 16), fill=(8, 8, 10))
    canvas.paste(plate, (0, 0))


def render_playback(playback: Playback, now: float, settings) -> MusicFrame:
    global WIDTH
    from common.board import board_width

    previous = WIDTH
    WIDTH = board_width()
    try:
        layout = getattr(settings, "layout", "premium")
        karaoke = bool(getattr(settings, "karaoke", False)) and bool(getattr(playback, "lyrics", ()))
        image = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
        accent = playback.accent or (80, 200, 140)
        ratio = playback.progress_ratio(now)
        if karaoke:
            _render_karaoke(image, playback, now, accent)
        else:
            _render_player(image, playback, now, settings, accent, ratio)
        # The lyric line is not part of the identity. A new line must not
        # replay the transition, and lyrics arriving must not either.
        mode = "karaoke" if getattr(settings, "karaoke", False) else layout
        return MusicFrame(
            image=image,
            identity=("music", playback.track_id or "idle", mode),
            accent=accent,
            animate=bool(getattr(settings, "track_animations", True)),
        )
    finally:
        WIDTH = previous


def _current_line(playback, now) -> tuple[LyricLine | None, bool]:
    lines = tuple(getattr(playback, "lyrics", ()) or ())
    if not lines:
        return None, False
    index = active_index(lines, playback.position(now) or 0.0)
    if index < 0:
        return lines[0], False
    return lines[index], True


def _render_player(image, playback, now, settings, accent, ratio) -> None:
    _art(image, playback)
    limit = WIDTH - TEXT_X - MARGIN
    started = playback.track_changed_at or playback.updated_at
    speed = getattr(settings, "scroll_speed", 24)
    has_bar = ratio is not None
    title_y = TITLE_Y if has_bar else 8
    artist_y = ARTIST_Y if has_bar else 18
    title, title_offset, title_scroll = _fit(
        playback.title or "Not playing",
        limit,
        now,
        started,
        speed,
    )
    _draw_text(image, title, TEXT_X, title_y, (255, 255, 255), limit, title_offset, title_scroll)
    line, _active = _current_line(playback, now)
    # The short board keeps the artist. Lyrics stay on the full player and in karaoke.
    if WIDTH < 384:
        line = None
    artist_label = board_text(playback.artist) if playback.artist else ""
    gap = 8 if artist_label and line else 0
    artist_limit = max(0, limit - 64 - gap) if line else limit
    if artist_label and _width(artist_label) > artist_limit:
        artist_label = _clip(playback.artist, artist_limit)
    if artist_label:
        _draw_text(image, artist_label, TEXT_X, artist_y, accent, limit, 0, False)
    if line:
        lyric_x = TEXT_X + (_width(artist_label) + gap if artist_label else 0)
        _draw_plain_line(
            image, line, playback, now, lyric_x, artist_y,
            max(0, WIDTH - MARGIN - lyric_x), (255, 255, 255), speed,
        )
    if not has_bar:
        return
    elapsed = _clock(playback.position(now))
    total = _clock(playback.duration)
    slot = max(_width(elapsed), _width(total))
    time = (214, 214, 220)
    print_gfx_5x7(ImageDraw.Draw(image), elapsed, TEXT_X, TIME_Y, time)
    right = WIDTH - MARGIN
    print_gfx_5x7(ImageDraw.Draw(image), total, right - _width(total), TIME_Y, time)
    bar_x = TEXT_X + slot + GAP
    bar_w = right - slot - GAP - bar_x
    _progress(ImageDraw.Draw(image), bar_x, BAR_Y, bar_w, ratio, accent)


def _draw_plain_line(image, line, playback, now, x, y, limit, color, speed) -> None:
    position = playback.position(now) or 0.0
    label = board_text(line.text)
    if position + 0.08 < line.at:
        print_gfx_5x7(ImageDraw.Draw(image), _clip(line.text, limit), x, y, (150, 150, 160))
        return
    scrolling = _width(label) > limit
    offset = int(max(0.0, position - line.at - 1.2) * max(8, int(speed))) if scrolling else 0
    _draw_text(image, label, x, y, color, limit, offset, scrolling)


def _clip(text: str, limit: int) -> str:
    label = board_text(text)
    while label and _width(label) > limit:
        label = label[:-1]
    return label


def _spread(line: LyricLine, end: float) -> tuple[tuple[float, float, str], ...]:
    """Word spans only when the line has its own word times."""

    if not line.words:
        return ()
    marks = []
    for index, word in enumerate(line.words):
        nxt = line.words[index + 1].at if index + 1 < len(line.words) else end
        marks.append((word.at, max(word.at + 0.12, nxt), word.text))
    return tuple(marks)


def _paint_current(line: LyricLine, position: float, end: float, accent) -> tuple[Image.Image, int]:
    pieces = _spread(line, end)
    total = 1
    measured = []
    for index, (start, stop, text) in enumerate(pieces):
        label = board_text(text)
        if label and index + 1 < len(pieces):
            label += " "
        width = _width(label)
        measured.append((start, stop, label, width))
        total += width
    strip = Image.new("RGB", (max(total, 1), 7), (0, 0, 0))
    pen = ImageDraw.Draw(strip)
    cursor = 0
    playhead = 0
    for start, stop, label, width in measured:
        if not label or width <= 0:
            continue
        if position >= stop:
            print_gfx_5x7(pen, label, cursor, 0, (255, 255, 255))
            playhead = cursor + width
        elif position >= start:
            print_gfx_5x7(pen, label, cursor, 0, (168, 168, 176))
            span = max(0.12, stop - start)
            sung = int(width * max(0.0, min(1.0, (position - start) / span)))
            if sung > 0:
                word = Image.new("RGB", (width, 7), (0, 0, 0))
                print_gfx_5x7(ImageDraw.Draw(word), label, 0, 0, accent)
                strip.paste(word.crop((0, 0, sung, 7)), (cursor, 0))
            playhead = cursor + sung
        else:
            print_gfx_5x7(pen, label, cursor, 0, (150, 150, 160))
        cursor += width
    return strip, playhead


def _render_karaoke(image, playback, now, accent) -> None:
    _art(image, playback)
    lines = tuple(playback.lyrics or ())
    if not lines:
        return
    position = playback.position(now) or 0.0
    index = active_index(lines, position)
    limit = WIDTH - TEXT_X - MARGIN
    if index < 0:
        print_gfx_5x7(ImageDraw.Draw(image), _clip(playback.title or "", limit), TEXT_X, 4, accent)
        print_gfx_5x7(ImageDraw.Draw(image), _clip(lines[0].text, limit), TEXT_X, 16, (150, 150, 160))
        return
    if index > 0:
        print_gfx_5x7(ImageDraw.Draw(image), _clip(lines[index - 1].text, limit), TEXT_X, 1, (96, 96, 104))
    current = lines[index]
    if current.words:
        strip, playhead = _paint_current(current, position, line_end(lines, index), accent)
        view = 0
        if playhead > int(limit * 0.62) and strip.width > limit:
            view = min(strip.width - limit, int(playhead - limit * 0.35))
        image.paste(strip.crop((view, 0, min(strip.width, view + limit), 7)), (TEXT_X, 12))
        if view > 0:
            _fade_edge(image, TEXT_X, 12, 3, (0.15, 0.45, 0.75))
    else:
        label = board_text(current.text)
        scrolling = _width(label) > limit
        offset = int(max(0.0, position - current.at - 1.2) * 24) if scrolling else 0
        _draw_text(image, label, TEXT_X, 12, accent, limit, offset, scrolling)
    if index + 1 < len(lines):
        print_gfx_5x7(ImageDraw.Draw(image), _clip(lines[index + 1].text, limit), TEXT_X, 23, (150, 150, 160))
