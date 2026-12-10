"""Branded opening while the board actually starts up.

The sweep and wordmark run on a side thread. Initialization stays on
the caller. When initialization finishes, the thread stops immediately.
Nothing here waits out a fixed intro.
"""

from __future__ import annotations

import threading
import time

from PIL import Image, ImageDraw

from common.animations.easing import ease_out_cubic
from common.fonts import (
    get_4x5_width,
    gfx_5x7_width,
    print_4x5_centered,
    print_gfx_5x7,
)
from common.splash import render_idle_splash


NAVY = (11, 17, 32)
BLUE = (37, 99, 235)
CYAN = (0, 212, 255)
WHITE = (248, 250, 252)
RULE = (32, 48, 72)
SWEEP = (170, 226, 255)

_WORD_SECONDS = 0.7
_SWEEP_SECONDS = 1.8
_wordmark = None


def _wordmark_image():
    global _wordmark
    if _wordmark is not None:
        return _wordmark

    name = "GAMELINE"
    mark = "PRO"
    gap = 4
    name_w = gfx_5x7_width(name)
    mark_w = gfx_5x7_width(mark)
    width = name_w + gap + mark_w
    image = Image.new("RGB", (width, 9), NAVY)
    draw = ImageDraw.Draw(image)
    draw.line([(0, 0), (width - 1, 0)], fill=CYAN)
    print_gfx_5x7(draw, name, 0, 2, BLUE)
    print_gfx_5x7(draw, mark, name_w + gap, 2, CYAN)
    _wordmark = image
    return image


def _fit_status(text, width):
    label = " ".join(str(text or "").upper().split())
    if not label:
        label = "STARTING"
    while label and get_4x5_width(label) > max(8, width - 8):
        label = label[:-1].strip()
    return label or "STARTING"


def render_startup_frame(width, height, status="", elapsed=0.0, animated=True):
    """One  opening frame. `elapsed` is seconds since the intro began."""
    width = max(1, int(width))
    height = max(1, int(height))
    elapsed = max(0.0, float(elapsed))
    image = Image.new("RGB", (width, height), NAVY)
    draw = ImageDraw.Draw(image)

    if height >= 28:
        rule_y = 4
        word_y = 8
        status_y = 22
    elif height >= 16:
        rule_y = 1
        word_y = 3
        status_y = height - 6
    else:
        rule_y = 0
        word_y = 0
        status_y = max(0, height - 5)

    if animated:
        reveal = ease_out_cubic(min(1.0, elapsed / _WORD_SECONDS))
        phase = (elapsed % _SWEEP_SECONDS) / _SWEEP_SECONDS
        head = int(round(phase * (width + 24))) - 24
    else:
        reveal = 1.0
        head = None

    if head is not None and 0 <= rule_y < height:
        draw.line([(0, rule_y), (width - 1, rule_y)], fill=RULE)
        band_left = max(0, head)
        band_right = min(width - 1, head + 22)
        if band_right > band_left:
            draw.line([(band_left, rule_y), (band_right, rule_y)], fill=SWEEP)

    mark = _wordmark_image()
    if mark.height + word_y <= height and reveal > 0:
        visible = max(1, int(round(reveal * mark.width)))
        left = max(0, (width - mark.width) // 2)
        crop = mark.crop((0, 0, visible, mark.height))
        image.paste(crop, (left, word_y))

    if status_y < height:
        print_4x5_centered(
            draw,
            _fit_status(status, width),
            width // 2,
            status_y,
            WHITE if animated or status else CYAN,
        )
    return image


def run_startup(present, width, height, prefs, work):
    """Show the intro while `work(report)` runs.

    Returns `(last_frame, work_result)`. The last frame is None when
    the panel could not be drawn. `work` still runs.
    """
    animated = bool(getattr(prefs, "startup_motion", False))
    holder = {"status": "STARTING", "frame": None}
    stop = threading.Event()
    failed = []

    def report(text):
        holder["status"] = str(text or "").strip() or holder["status"]

    if not animated:
        try:
            frame = render_idle_splash(width, height)
            present(frame)
            holder["frame"] = frame
        except Exception as error:
            failed.append(error)
        result = work(report)
        return holder["frame"], result

    def play():
        started = time.monotonic()
        while not stop.is_set():
            began = time.monotonic()
            try:
                frame = render_startup_frame(
                    width,
                    height,
                    holder["status"],
                    began - started,
                    animated=True,
                )
                holder["frame"] = frame
                present(frame)
            except Exception as error:
                failed.append(error)
                return
            remaining = (1.0 / 30.0) - (time.monotonic() - began)
            if remaining > 0:
                stop.wait(remaining)

    thread = threading.Thread(target=play, name="gameline-startup", daemon=True)
    thread.start()
    try:
        result = work(report)
    finally:
        stop.set()
        thread.join(1.0)

    try:
        final = render_startup_frame(
            width,
            height,
            holder["status"] or "READY",
            elapsed=_WORD_SECONDS,
            animated=True,
        )
        present(final)
        return final, result
    except Exception:
        return holder["frame"], result
