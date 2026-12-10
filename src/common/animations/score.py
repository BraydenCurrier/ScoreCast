"""Animated numbers for every sport scoreboard.

The state machine is the football focus slide, generalized:

- The first time a score is seen, it snaps. Startup and a newly
  selected game do not celebrate.
- A repeated value does not restart the slide.
- A new value slides the old one out and the new one in.
- A lower value is a correction: it still slides, without the
  team-color emphasis.
- One slide plays at a time per number. A newer value waits and
  plays when the current slide finishes.

Keys for the main score stay `(game_id, "away"|"home")` so the
existing focus tests keep working. Other numbers use
`(game_id, component, part)` and can reuse `paint_score`.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

from common.animations.easing import ease_out_cubic
from common.animations.engine import request_celebration
from common.animations.settings import resolve_animation_settings
from PIL import ImageDraw

from common.fonts import gfx_5x7_width, gfx_7x11_width, print_gfx_5x7, print_gfx_7x11
from common.settings import get_developer_settings, get_settings


SCORE_SLIDE_SECONDS = 0.38
_GAP_SECONDS = 0.12
_MAX_STATES = 128
_STALE_SECONDS = 180.0

_FONTS = {
    "7x11": (print_gfx_7x11, gfx_7x11_width, 11),
    "5x7": (print_gfx_5x7, gfx_5x7_width, 7),
}

_SKIPPED_CLASSES = {
    "BetTicket",
    "PlayerCard",
    "StockQuote",
    "GolfTournament",
    "FantasyMatchup",
}

slides: dict[tuple, dict[str, Any]] = {}
_lock = threading.Lock()
_any_playing = False
_suppress = False
_clock = time.monotonic
_events = None


def _deduper():
    global _events
    if _events is None:
        from common.animations.engine import EventDeduper

        _events = EventDeduper(limit=256)
    return _events


def set_clock(clock) -> None:
    """Tests pass a callable. None restores time.monotonic."""
    global _clock
    _clock = clock if clock is not None else time.monotonic


def monotonic() -> float:
    return float(_clock())


def reset_scores() -> None:
    global _any_playing, _suppress
    with _lock:
        slides.clear()
        _any_playing = False
        _suppress = False
        deduper = _events
    if deduper is not None:
        deduper.clear()


def suppress_score_animations() -> None:
    """The next published snapshot snaps instead of sliding.

    Used when the panel sleeps or wakes, so a pile of changes that
    happened off-screen does not all animate at once.
    """
    global _suppress
    with _lock:
        _suppress = True
        for state in slides.values():
            state["shown"] = state.get("target", state.get("shown", 0))
            state["from"] = state["shown"]
            state["to"] = state["shown"]
            state["playing"] = False
            state["celebrate"] = False
        _recount_locked()


def _expire(now=None) -> None:
    """Finish slides whose time has passed, even if nobody painted them.

    A score can change for a game that is not on screen. The slide
    still has to end, or the ticker would stay off its fast path.
    """
    now = monotonic() if now is None else float(now)
    with _lock:
        changed = True
        guard = 0
        while changed and guard < 8:
            changed = False
            guard += 1
            for state in slides.values():
                if not state.get("playing"):
                    continue
                elapsed = now - float(state.get("start", now))
                duration = float(state.get("duration") or SCORE_SLIDE_SECONDS)
                if elapsed < duration:
                    continue
                state["shown"] = state["to"]
                state["playing"] = False
                state["celebrate"] = False
                if state["target"] != state["shown"]:
                    _start_locked(state, now, state.get("duration"))
                    changed = True
        _recount_locked()


def animations_active() -> bool:
    if not _any_playing:
        return False
    _expire()
    return _any_playing


def _key(game_id, part, component="score"):
    if part in (True, "home"):
        side = "home"
    else:
        side = "away"
    if component == "score":
        return (str(game_id or ""), side)
    return (str(game_id or ""), str(component), side)


def _coerce(value) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _blank(score, now, glyph_h):
    return {
        "shown": score,
        "target": score,
        "from": score,
        "to": score,
        "start": now,
        "playing": False,
        "primed": False,
        "last_seen": now,
        "celebrate": False,
        "duration": SCORE_SLIDE_SECONDS,
        "glyph_h": glyph_h,
    }


def _recount_locked() -> None:
    global _any_playing
    _any_playing = any(state.get("playing") for state in slides.values())


def _start_locked(state, now, duration) -> None:
    state["playing"] = True
    state["from"] = state["shown"]
    state["to"] = state["target"]
    state["start"] = now
    state["celebrate"] = state["to"] > state["from"]
    state["duration"] = duration if duration and duration > 0 else SCORE_SLIDE_SECONDS


def observe(
    game_id,
    part,
    score,
    now=None,
    *,
    component="score",
    duration=None,
    glyph_h=None,
):
    """Return shown, incoming, eased progress, and whether to emphasize.

    `incoming` is None when the number should be drawn still.
    """
    score = _coerce(score)
    now = monotonic() if now is None else float(now)
    key = _key(game_id, part, component)
    height = int(glyph_h or _FONTS["7x11"][2])
    started = False
    result = (score, None, 1.0, False)

    with _lock:
        state = slides.get(key)
        if state is None:
            slides[key] = _blank(score, now, height)
            _trim_locked(now)
        else:
            if glyph_h:
                state["glyph_h"] = height

            gap = now - float(state.get("last_seen", now))
            state["last_seen"] = now

            if not state.get("primed"):
                state["shown"] = score
                state["target"] = score
                state["from"] = score
                state["to"] = score
                state["playing"] = False
                state["primed"] = True
                state["celebrate"] = False
                _recount_locked()
                result = (score, None, 1.0, False)
            else:
                if score != state["target"]:
                    state["target"] = score

                became_visible = gap > _GAP_SECONDS
                needs_slide = state["target"] != state["shown"]

                if became_visible:
                    if needs_slide:
                        _start_locked(state, now, duration)
                        started = bool(state["celebrate"])
                    else:
                        state["playing"] = False
                elif needs_slide and not state["playing"]:
                    _start_locked(state, now, duration)
                    started = bool(state["celebrate"])

                if not state["playing"]:
                    _recount_locked()
                    result = (state["shown"], None, 1.0, False)
                else:
                    elapsed = now - float(state["start"])
                    slide_duration = float(state.get("duration") or SCORE_SLIDE_SECONDS)
                    if elapsed >= slide_duration:
                        state["shown"] = state["to"]
                        state["playing"] = False
                        if state["target"] != state["shown"]:
                            _start_locked(state, now, duration)
                            started = bool(state["celebrate"])
                            _recount_locked()
                            result = (state["from"], state["to"], 0.0, bool(state["celebrate"]))
                        else:
                            _recount_locked()
                            result = (state["shown"], None, 1.0, False)
                    else:
                        progress = ease_out_cubic(elapsed / slide_duration)
                        _recount_locked()
                        result = (
                            state["from"],
                            state["to"],
                            progress,
                            bool(state["celebrate"]),
                        )

    if started:
        request_celebration(
            "score-change",
            game_id,
            part=key[-1],
            component=component,
            score=score,
        )
    return result


def score_slide_state(game_id, is_home, score, now=None):
    """Compatibility wrapper. Returns old, new, progress."""
    shown, incoming, progress, _emphasized = observe(
        game_id,
        "home" if is_home else "away",
        score,
        now=now,
    )
    return shown, incoming, progress


def snap_score(game_id, part, score, *, component="score") -> None:
    score = _coerce(score)
    now = monotonic()
    key = _key(game_id, part, component)
    with _lock:
        state = slides.get(key)
        if state is None:
            slides[key] = _blank(score, now, 11)
            slides[key]["primed"] = True
        else:
            state["shown"] = score
            state["target"] = score
            state["from"] = score
            state["to"] = score
            state["playing"] = False
            state["primed"] = True
            state["celebrate"] = False
            state["last_seen"] = now
        _recount_locked()


def cancel_score(game_id, part=None, *, component="score") -> None:
    """Stop motion and leave the latest value in place."""
    with _lock:
        keys = []
        if part is None:
            prefix = (str(game_id or ""),) if component == "score" else (
                str(game_id or ""),
                str(component),
            )
            keys = [key for key in slides if key[: len(prefix)] == prefix]
        else:
            keys = [_key(game_id, part, component)]
        for key in keys:
            state = slides.get(key)
            if state is None:
                continue
            latest = state.get("target", state.get("shown", 0))
            state["shown"] = latest
            state["from"] = latest
            state["to"] = latest
            state["playing"] = False
            state["celebrate"] = False
        _recount_locked()


def _trim_locked(now: float) -> None:
    if len(slides) <= _MAX_STATES:
        return
    ranked = sorted(
        slides.items(),
        key=lambda item: (
            bool(item[1].get("playing")),
            float(item[1].get("last_seen", 0.0)),
        ),
    )
    extra = len(slides) - _MAX_STATES
    for key, state in ranked:
        if extra <= 0:
            break
        if state.get("playing"):
            continue
        slides.pop(key, None)
        extra -= 1


def retain_scores(active_ids, now=None) -> None:
    now = monotonic() if now is None else float(now)
    active = {str(game_id) for game_id in active_ids}
    with _lock:
        for key, state in list(slides.items()):
            if key[0] in active or state.get("playing"):
                continue
            if now - float(state.get("last_seen", now)) < _STALE_SECONDS:
                continue
            slides.pop(key, None)
        _trim_locked(now)
        _recount_locked()


def _touch(game_id, now) -> None:
    for part in ("away", "home"):
        state = slides.get(_key(game_id, part))
        if state is not None:
            state["last_seen"] = now


def note_published_scores(games, settings=None) -> None:
    """Prime or start slides from a fresh API snapshot.

    Safe to call from the refresh thread. Drawing stays on the display
    thread. Repeated snapshots of the same score are ignored.
    """
    global _suppress
    if settings is None:
        try:
            settings = get_settings()
        except Exception:
            settings = {}
    enabled = scores_enabled(settings)
    duration = resolve_animation_settings(settings).score_seconds()
    now = monotonic()
    active = set()

    with _lock:
        suppress = _suppress
        _suppress = False

    for game in games or ():
        if game.__class__.__name__ in _SKIPPED_CLASSES:
            continue
        if not hasattr(game, "away_score") or not hasattr(game, "home_score"):
            continue
        try:
            from common.game_ids import game_id as shared_game_id

            game_key = shared_game_id(game)
        except Exception:
            continue
        away = _coerce(getattr(game, "away_score", 0))
        home = _coerce(getattr(game, "home_score", 0))
        active.add(str(game_key))
        token = (away, home)
        if not _deduper().accept(("score", game_key), token) and not suppress:
            with _lock:
                _touch(game_key, now)
            continue
        if suppress or not enabled:
            snap_score(game_key, "away", away)
            snap_score(game_key, "home", home)
            continue
        for part, value in (("away", away), ("home", home)):
            # The first snapshot of a game is the baseline. A later
            # change is what slides. This does not depend on a paint
            # having happened between two API responses.
            with _lock:
                missing = _key(game_key, part) not in slides
            if missing:
                snap_score(game_key, part, value)
            else:
                observe(
                    game_key,
                    part,
                    value,
                    now=now,
                    duration=duration,
                )

    retain_scores(active, now)


def scores_enabled(settings) -> bool:
    source = settings if isinstance(settings, dict) else {}
    try:
        developer = get_developer_settings(source)
    except Exception:
        return True
    return bool(developer.get("score_slide", True))


def _phase(state, now) -> int:
    elapsed = now - float(state.get("start", now))
    duration = float(state.get("duration") or SCORE_SLIDE_SECONDS)
    if duration <= 0:
        return 0
    progress = ease_out_cubic(min(1.0, max(0.0, elapsed / duration)))
    height = max(1, int(state.get("glyph_h") or 8))
    return int(progress * height)


def score_frame_token(now=None):
    """None while every score is still. Changes when a digit moves a pixel."""
    if not _any_playing:
        return None
    now = monotonic() if now is None else float(now)
    _expire(now)
    if not _any_playing:
        return None
    with _lock:
        parts = []
        for key, state in slides.items():
            if not state.get("playing"):
                continue
            parts.append((key, _phase(state, now)))
    if not parts:
        return None
    parts.sort(key=lambda item: (str(item[0]), item[1]))
    return tuple(parts)


def card_phase(game_id, now=None):
    if not _any_playing:
        return None
    now = monotonic() if now is None else float(now)
    _expire(now)
    if not _any_playing:
        return None
    game_id = str(game_id or "")
    with _lock:
        phases = []
        for part in ("away", "home"):
            state = slides.get((game_id, part))
            if state is None or not state.get("playing"):
                continue
            phases.append((part, _phase(state, now)))
    if not phases:
        return None
    return tuple(phases)


def _font(name):
    return _FONTS.get(name, _FONTS["5x7"])


def _tint(color, team, amount):
    if not team or amount <= 0.0:
        return color
    amount = max(0.0, min(1.0, float(amount))) * 0.4
    tinted = []
    for index in range(3):
        channel = int(round(color[index] + (int(team[index]) - color[index]) * amount))
        tinted.append(max(0, min(255, channel)))
    return tuple(tinted)


def _static(draw, text, x, y, color, align, font):
    print_glyph, measure, _height = _font(font)
    text = str(text)
    width = measure(text)
    glyph_x = x - width if align == "right" else x
    print_glyph(draw, text, glyph_x, y, color)
    return width


def _slide(image, old, new, progress, x, y, color, align, font):
    print_glyph, measure, height = _font(font)
    old_text = str(old)
    new_text = str(new)
    old_w = measure(old_text)
    new_w = measure(new_text)
    clip_w = max(old_w, new_w, 1)
    clip_h = height
    clip_x = x - clip_w if align == "right" else x
    clip_y = y
    width, board_h = image.size
    left = max(0, int(clip_x))
    top = max(0, int(clip_y))
    right = min(width, int(clip_x) + clip_w)
    bottom = min(board_h, int(clip_y) + clip_h)
    if right <= left or bottom <= top:
        return
    clip = image.crop((left, top, right, bottom))
    clip_draw = ImageDraw.Draw(clip)
    offset = int(round(progress * clip_h))
    old_x = (right - left) - old_w if align == "right" else 0
    new_x = (right - left) - new_w if align == "right" else 0
    # The crop origin may be to the right of the anchor when the
    # number sits against the edge of the matrix.
    shift = left - int(clip_x)
    old_x += shift
    new_x += shift
    print_glyph(clip_draw, old_text, old_x, -offset, color)
    print_glyph(clip_draw, new_text, new_x, clip_h - offset, color)
    image.paste(clip, (left, top))


def paint_score(
    image,
    draw,
    *,
    game_id,
    part,
    score,
    x,
    y,
    color,
    align="left",
    font="7x11",
    team_color=None,
    settings=None,
    component="score",
    enabled=None,
):
    """Draw one number, sliding only when that number changed.

    Failures fall back to the plain glyphs. They do not escape.
    """
    try:
        _paint(
            image,
            draw,
            game_id=game_id,
            part=part,
            score=score,
            x=x,
            y=y,
            color=color,
            align=align,
            font=font,
            team_color=team_color,
            settings=settings,
            component=component,
            enabled=enabled,
        )
    except Exception:
        try:
            _static(draw, _coerce(score), x, y, color, align, font)
        except Exception:
            return


def _paint(
    image,
    draw,
    *,
    game_id,
    part,
    score,
    x,
    y,
    color,
    align,
    font,
    team_color,
    settings,
    component,
    enabled,
):
    allow = scores_enabled(settings) if enabled is None else bool(enabled)
    if not allow:
        snap_score(game_id, part, score, component=component)
        _static(draw, _coerce(score), x, y, color, align, font)
        return

    _print, _measure, height = _font(font)
    duration = resolve_animation_settings(
        settings if isinstance(settings, dict) else {}
    ).score_seconds()
    shown, incoming, progress, celebrate = observe(
        game_id,
        part,
        score,
        component=component,
        duration=duration,
        glyph_h=height,
    )
    if incoming is None or progress >= 1.0 or image is None:
        _static(draw, shown, x, y, color, align, font)
        return

    amount = math.sin(math.pi * progress) if celebrate else 0.0
    ink = _tint(color, team_color, amount)
    _slide(image, shown, incoming, progress, x, y, ink, align, font)


def draw_score_slide(image, *, old, new, progress, text_x, y, color, align, font="7x11"):
    """Lower-level slide used by older call sites and tests."""
    _slide(image, old, new, progress, text_x, y, color, align, font)
