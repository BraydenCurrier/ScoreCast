import contextvars

from PIL import Image, ImageDraw

from common.broadcast import draw_broadcast_logo, game_logo_url
from common.countdown import kickoff_countdown
from common.animations.score import paint_score
from common.fonts import (
    get_4x5_width,
    gfx_5x7_width,
    gfx_7x11_width,
    print_4x5,
    print_4x5_centered,
    print_gfx_5x7,
    print_gfx_5x7_centered,
)
from nba.colors import team_color as _nba_team_color
from nba.nba_renderer import draw_team_logo as _nba_draw_team_logo
from nba.nba_renderer import final_label, is_final, is_halftime, is_scheduled, quarter_label

_focus_league = contextvars.ContextVar("basketball_focus_league", default="nba")


def team_color(team):
    if _focus_league.get() == "cbb":
        from cbb.colors import team_color as college_color
        return college_color(team)
    return _nba_team_color(team)


def draw_team_logo(image, team, x, y, settings):
    if _focus_league.get() == "cbb":
        from cbb.renderer import draw_team_logo as draw_college_logo
        return draw_college_logo(image, team, x, y, settings)
    return _nba_draw_team_logo(image, team, x, y, settings)


FOCUS_WIDTH = 384
FOCUS_HEIGHT = 32
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
YELLOW = (255, 235, 0)
DIM_WHITE = (168, 168, 172)
CENTER_LINE = (32, 32, 36)
CLOCK_AMBER = (255, 214, 70)
LOSING_SCORE = (118, 108, 48)
BONUS_ORANGE = (255, 130, 40)
BONUS_OFF = (96, 96, 102)
BALL_ORANGE = (230, 108, 20)
BALL_SEAM = (118, 40, 10)
BALL_LIGHT = (255, 206, 120)
BALL_SHADE = (176, 72, 12)

RAIL_WIDTH = 3
LOGO_SIZE = 30
LEFT_PANEL_RIGHT = 127
RIGHT_PANEL_LEFT = 256
CENTER_LIMIT = 118
SCORE_Y = 12

TIMEOUT_PIP_W = 4
TIMEOUT_PIP_H = 4
TIMEOUT_PIP_GAP = 2
TIMEOUT_MAX = 7
STATUS_Y = 24
MINI_PIP_W = 3
MINI_PIP_H = 3
MINI_PIP_GAP = 1
MINI_TIMEOUT_Y = 25
BALL_SIZE = 9


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _mix(a, b, t):
    return tuple(
        max(0, min(255, int(a[i] + (b[i] - a[i]) * t)))
        for i in range(3)
    )


_NAME_SUFFIXES = {"JR", "SR", "II", "III", "IV", "V"}
_MAKE_WORDS = {"make", "makes", "made"}
_MISS_WORDS = {"miss", "misses", "missed"}
_NUMBER_WORDS = {"three": "3", "five": "5", "eight": "8", "ten": "10"}


def _last_name(value):
    parts = str(value or "").replace(".", " ").upper().split()
    while parts and parts[-1] in _NAME_SUFFIXES:
        parts.pop()
    return parts[-1] if parts else ""


def _play_words(text):
    words = []
    for raw in str(text or "").split():
        word = raw.strip(".,()[]{}:;\"'`").lower()
        if word:
            words.append(word)
    return words


def _has_word(words, *options):
    return any(word in options for word in words)


def _labeled(name, mark):
    return f"{name} {mark}".strip()


def _seconds_mark(words):
    for index, word in enumerate(words):
        if word not in {"second", "seconds"} or index == 0:
            continue
        previous = words[index - 1]
        if previous.isdigit():
            return f"{previous} SEC"
        mapped = _NUMBER_WORDS.get(previous)
        if mapped:
            return f"{mapped} SEC"
    return ""


def _is_three(words):
    if "second" in words or "seconds" in words:
        return False
    return _has_word(words, "three", "3pt", "3-pointer", "three-pointer")


def play_line(text, kind, athlete):
    """Short center label for one ESPN play description."""
    kind_u = str(kind or "").upper()
    words = _play_words(text)
    name = _last_name(athlete)
    made = _has_word(words, *_MAKE_WORDS)
    missed = _has_word(words, *_MISS_WORDS)

    if "CHALLENGE" in kind_u or _has_word(words, "challenge"):
        return "CHALLENGE"
    if "REVIEW" in kind_u or _has_word(words, "review"):
        return "REVIEW"
    if "TIMEOUT" in kind_u or _has_word(words, "timeout"):
        return "TIMEOUT"
    if "END GAME" in kind_u or (_has_word(words, "end") and _has_word(words, "game")):
        return "END GAME"
    if (
        "END PERIOD" in kind_u
        or (_has_word(words, "end") and _has_word(words, "quarter", "period"))
    ):
        return "END QTR"
    if "JUMPBALL" in kind_u.replace(" ", "") or (
        _has_word(words, "vs") and _has_word(words, "possession")
    ):
        return "JUMP BALL"
    if "SUBSTITUTION" in kind_u or _has_word(words, "enters"):
        return _labeled(name, "IN") if name else "SUB"
    if "EJECTION" in kind_u or _has_word(words, "ejected"):
        return _labeled(name, "EJECTED")
    if "DELAY" in kind_u or (_has_word(words, "delay") and _has_word(words, "game")):
        return "DELAY"
    if "KICK" in kind_u or _has_word(words, "kicked"):
        return _labeled(name, "KICK")
    if "CHARGE" in kind_u or _has_word(words, "charge"):
        return _labeled(name, "CHARGE")
    if "GOALTEND" in kind_u or _has_word(words, "goaltending"):
        return _labeled(name, "GOAL")
    if "FOUL" in kind_u or _has_word(words, "foul"):
        return _labeled(name, "FOUL")
    if "FREE THROW" in kind_u or (_has_word(words, "free") and _has_word(words, "throw")):
        mark = "FT" if made or not missed else "FT MISS"
        return _labeled(name, mark)
    if "TURNOVER" in kind_u or _has_word(words, "turnover"):
        if ("SHOT" in kind_u and "CLOCK" in kind_u) or (
            _has_word(words, "shot") and _has_word(words, "clock")
        ):
            return "SHOT CLOCK"
        if "TRAVEL" in kind_u or _has_word(words, "traveling"):
            return _labeled(name, "TRAVEL")
        seconds = _seconds_mark(words)
        if seconds:
            return _labeled(name, seconds)
        return _labeled(name, "TO")
    if made or missed:
        if _is_three(words):
            return _labeled(name, "3PT" if made else "MISS 3")
        return _labeled(name, "MAKE" if made else "MISS")
    if _has_word(words, "steal", "steals"):
        return _labeled(name, "STL")
    if _has_word(words, "block", "blocks", "blocked"):
        return _labeled(name, "BLK")
    if _has_word(words, "rebound", "rebounds"):
        if _has_word(words, "team"):
            return "TEAM REB"
        return _labeled(name, "REB")
    return ""


def _fit_gfx(text, max_width):
    text = str(text or "").upper().strip()
    while text and gfx_5x7_width(text) > max_width:
        text = text[:-1].rstrip()
    return text


def _fit_4x5(text, max_width):
    """Fit a play line in the small font, keeping the result after the name."""
    text = str(text or "").upper().strip()
    if not text or get_4x5_width(text) <= max_width:
        return text
    name, split, detail = text.partition(" ")
    if split:
        while name and get_4x5_width(f"{name} {detail}") > max_width:
            name = name[:-1]
        fitted = f"{name} {detail}".strip() if name else detail
        if get_4x5_width(fitted) <= max_width:
            return fitted
        text = fitted
    while text and get_4x5_width(text) > max_width:
        text = text[:-1].rstrip()
    return text


def _draw_side_chrome(draw, team, is_home):
    color = team_color(team)
    fill = _mix(BLACK, color, 0.14)
    if is_home:
        draw.rectangle(
            [RIGHT_PANEL_LEFT, 0, FOCUS_WIDTH - 1, FOCUS_HEIGHT - 1],
            fill=fill,
        )
        draw.rectangle(
            [FOCUS_WIDTH - RAIL_WIDTH, 0, FOCUS_WIDTH - 1, FOCUS_HEIGHT - 1],
            fill=color,
        )
        draw.line(
            [(RIGHT_PANEL_LEFT, 0), (RIGHT_PANEL_LEFT, FOCUS_HEIGHT - 1)],
            fill=CENTER_LINE,
        )
        return
    draw.rectangle([0, 0, LEFT_PANEL_RIGHT, FOCUS_HEIGHT - 1], fill=fill)
    draw.rectangle([0, 0, RAIL_WIDTH - 1, FOCUS_HEIGHT - 1], fill=color)
    draw.line(
        [(LEFT_PANEL_RIGHT, 0), (LEFT_PANEL_RIGHT, FOCUS_HEIGHT - 1)],
        fill=CENTER_LINE,
    )


def _anchors(is_home):
    if is_home:
        logo_x = FOCUS_WIDTH - RAIL_WIDTH - 2 - LOGO_SIZE
        text_x = RIGHT_PANEL_LEFT + 2
        return logo_x, text_x, False
    logo_x = RAIL_WIDTH + 2
    text_x = LEFT_PANEL_RIGHT - 2
    return logo_x, text_x, True


def _timeout_slots(game):
    try:
        slots = int(getattr(game, "timeout_slots", TIMEOUT_MAX))
    except (TypeError, ValueError):
        slots = TIMEOUT_MAX
    return max(1, min(TIMEOUT_MAX, slots))


def _timeout_width(slots=TIMEOUT_MAX):
    return slots * TIMEOUT_PIP_W + (slots - 1) * TIMEOUT_PIP_GAP


def _draw_timeouts(draw, x, y, remaining, slots=TIMEOUT_MAX):
    remaining = max(0, min(slots, _safe_int(remaining, 0)))
    step = TIMEOUT_PIP_W + TIMEOUT_PIP_GAP
    for index in range(slots):
        bx = x + index * step
        box = [bx, y, bx + TIMEOUT_PIP_W - 1, y + TIMEOUT_PIP_H - 1]
        if index < remaining:
            draw.rectangle(box, fill=WHITE)
        else:
            draw.rectangle(box, outline=(78, 78, 84))


def _mini_timeout_width(slots):
    return slots * MINI_PIP_W + (slots - 1) * MINI_PIP_GAP


def _draw_mini_timeouts(draw, text_x, *, align_right, remaining, slots):
    """Timeout marks under the score. The short column cannot hold BONUS too."""
    width = _mini_timeout_width(slots)
    x = text_x - width + 1 if align_right else text_x
    remaining = max(0, min(slots, _safe_int(remaining, 0)))
    step = MINI_PIP_W + MINI_PIP_GAP
    for index in range(slots):
        bx = x + index * step
        box = [bx, MINI_TIMEOUT_Y, bx + MINI_PIP_W - 1, MINI_TIMEOUT_Y + MINI_PIP_H - 1]
        if index < remaining:
            draw.rectangle(box, fill=WHITE)
        else:
            draw.rectangle(box, outline=(78, 78, 84))


def _draw_basketball(draw, x, y):
    """Round 9px ball. Seams stay one pixel wide so the silhouette holds."""
    rows = (
        "  #*###  ",
        " ###+### ",
        "#+##+##+#",
        "#+##+##+#",
        "#+##+##+#",
        "#+##+##+#",
        "#+##+##+#",
        " ###+#o# ",
        "  #####  ",
    )
    fills = {
        "#": BALL_ORANGE,
        "+": BALL_SEAM,
        "*": BALL_LIGHT,
        "o": BALL_SHADE,
    }
    for row, pattern in enumerate(rows):
        for col, mark in enumerate(pattern):
            color = fills.get(mark)
            if color:
                draw.point((x + col, y + row), fill=color)


def _team_in_bonus(game, team, is_home):
    if str(getattr(game, "bonus", "") or "").upper() == team:
        return True
    flag = "home_in_bonus" if is_home else "away_in_bonus"
    return bool(getattr(game, flag, False))


def _draw_status_row(draw, text_x, *, align_right, timeouts, in_bonus, slots=TIMEOUT_MAX):
    label = "BONUS"
    label_w = get_4x5_width(label)
    label_color = BONUS_ORANGE if in_bonus else BONUS_OFF
    gap = 4
    pip_y = STATUS_Y + 1
    if timeouts is None:
        label_x = text_x - label_w if align_right else text_x
        print_4x5(draw, label, label_x, STATUS_Y, label_color)
        return

    pip_w = _timeout_width(slots)
    if align_right:
        pip_x = text_x - pip_w
        label_x = pip_x - gap - label_w
    else:
        pip_x = text_x
        label_x = pip_x + pip_w + gap
    _draw_timeouts(draw, pip_x, pip_y, timeouts, slots)
    print_4x5(draw, label, label_x, STATUS_Y, label_color)


def _draw_team_column(
    image,
    draw,
    game,
    team,
    is_home,
    settings,
    *,
    score=None,
    score_color=YELLOW,
    show_possession=False,
    show_status=False,
    in_bonus=False,
    timeouts=None,
    lineup=(),
    game_id="",
):
    team = str(team).upper()
    color = team_color(team)
    _draw_side_chrome(draw, team, is_home)
    logo_x, text_x, align_right = _anchors(is_home)
    draw_team_logo(image, team, logo_x, 1, settings)

    record = (
        f"{_safe_int(game.home_wins)}-{_safe_int(game.home_losses)}"
        if is_home
        else f"{_safe_int(game.away_wins)}-{_safe_int(game.away_losses)}"
    )
    record_width = get_4x5_width(record)
    abbr_width = gfx_5x7_width(team)
    if is_home:
        record_x = logo_x - 4 - record_width
        record_fits = record_x >= text_x + abbr_width + 2
    else:
        record_x = logo_x + LOGO_SIZE + 4
        record_fits = record_x + record_width <= text_x - abbr_width - 2
    if record_fits:
        print_4x5(draw, record, record_x, 4, DIM_WHITE)

    abbr_x = text_x - abbr_width if align_right else text_x
    print_gfx_5x7(draw, team, abbr_x, 2, color)
    draw.line(
        [(abbr_x, 10), (abbr_x + abbr_width - 1, 10)],
        fill=_mix(BLACK, color, 0.72),
    )

    if show_possession:
        if align_right:
            ball_x = abbr_x - 2 - BALL_SIZE
            if ball_x >= logo_x + LOGO_SIZE + 1:
                _draw_basketball(draw, ball_x, 1)
        else:
            ball_x = abbr_x + abbr_width + 2
            if ball_x + BALL_SIZE <= logo_x - 1:
                _draw_basketball(draw, ball_x, 1)

    if score is not None:
        paint_score(
            image,
            draw,
            game_id=game_id,
            part="home" if is_home else "away",
            score=score,
            x=text_x,
            y=SCORE_Y,
            color=score_color,
            align="right" if align_right else "left",
            font="7x11",
            team_color=color,
            settings=settings,
        )

    if lineup:
        score_width = gfx_7x11_width(str(score)) if score is not None else 0
        if align_right:
            gap_left = logo_x + LOGO_SIZE + 3
            gap_right = text_x - score_width - 3
        else:
            gap_left = text_x + score_width + 3
            gap_right = logo_x - 3
        _draw_jersey_row(
            draw,
            lineup,
            gap_left,
            gap_right,
            16,
            _ink_on_black(color),
        )

    if show_status:
        slots = _timeout_slots(game)
        label_w = get_4x5_width("BONUS")
        row_w = label_w if timeouts is None else label_w + 4 + _timeout_width(slots)
        if align_right:
            status_fits = text_x - row_w >= logo_x + LOGO_SIZE + 1
        else:
            status_fits = text_x + row_w <= logo_x - 1
        if status_fits:
            _draw_status_row(
                draw,
                text_x,
                align_right=align_right,
                timeouts=timeouts,
                in_bonus=in_bonus,
                slots=slots,
            )
        elif timeouts is not None and FOCUS_WIDTH < 384:
            width = _mini_timeout_width(slots)
            if align_right:
                clears_logo = text_x - width + 1 >= logo_x + LOGO_SIZE
            else:
                clears_logo = text_x + width <= logo_x
            if clears_logo:
                _draw_mini_timeouts(
                    draw,
                    text_x,
                    align_right=align_right,
                    remaining=timeouts,
                    slots=slots,
                )


def _period_text(game):
    if is_halftime(game):
        return "HALFTIME"
    label = quarter_label(game)
    clock = str(getattr(game, "clock", "") or "").strip()
    if is_final(game):
        return final_label(game)
    if label and clock:
        return f"{label} {clock}"
    return label or clock


def _ink_on_black(color):
    brightness = (color[0] * 30 + color[1] * 59 + color[2] * 11) // 100
    if brightness >= 110:
        return color
    return _mix(color, WHITE, 0.5)


def _jersey_numbers(numbers):
    chosen = []
    for number in numbers or ():
        text = str(number).strip()
        if text:
            chosen.append(text)
        if len(chosen) == 5:
            break
    return chosen


def _draw_jersey_row(draw, numbers, left, right, y, color):
    """Five jersey numbers, centered in the open gap beside the score."""
    nums = _jersey_numbers(numbers)
    if not nums or right - left < 8:
        return

    def span(gap):
        return sum(get_4x5_width(number) for number in nums) + gap * (len(nums) - 1)

    while len(nums) > 1 and span(2) > right - left:
        nums.pop()
    gap = 4 if span(4) <= right - left else 2
    row_w = span(gap)
    x = left + max(0, (right - left - row_w) // 2)
    label = "LINEUP"
    label_w = get_4x5_width(label)
    label_x = x + (row_w - label_w) // 2
    label_x = max(left, min(label_x, right - label_w))
    print_4x5(draw, label, label_x, y - 6, DIM_WHITE)
    for number in nums:
        print_4x5(draw, number, x, y + 1, color)
        x += get_4x5_width(number) + gap


def _draw_play_player(draw, game):
    """Name, then points, rebounds, and assists, on one line."""
    name = _last_name(getattr(game, "play_player", ""))
    if not name:
        return
    chunks = []
    for value, label in (
        (getattr(game, "play_player_points", ""), "PTS"),
        (getattr(game, "play_player_rebounds", ""), "REB"),
        (getattr(game, "play_player_assists", ""), "AST"),
    ):
        text = str(value or "").strip()
        if text:
            chunks.append((text, label))
    team = str(getattr(game, "play_player_team", "") or "")
    name_color = _ink_on_black(team_color(team)) if team else WHITE
    left = LEFT_PANEL_RIGHT + 2
    right = RIGHT_PANEL_LEFT - 2
    y = 24

    def fit(text, max_width):
        text = str(text or "").upper().strip()
        while text and get_4x5_width(text) > max_width:
            text = text[:-1].rstrip()
        return text

    if not chunks:
        name = fit(name, right - left)
        print_4x5_centered(draw, name, (left + right) // 2, y, name_color)
        return
    gap = 4
    chunk_gap = 4
    widths = [
        get_4x5_width(value) + 2 + get_4x5_width(label)
        for value, label in chunks
    ]
    stats_w = sum(widths) + chunk_gap * (len(chunks) - 1)
    name = fit(name, max(0, right - left - gap - stats_w))
    name_w = get_4x5_width(name) if name else 0
    total = name_w + (gap if name else 0) + stats_w
    x = left + max(0, (right - left - total) // 2)
    if name:
        print_4x5(draw, name, x, y, name_color)
        x += name_w + gap
    for (value, label), width in zip(chunks, widths):
        print_4x5(draw, value, x, y, YELLOW)
        print_4x5(draw, label, x + get_4x5_width(value) + 2, y, DIM_WHITE)
        x += width + chunk_gap


def _draw_scheduled(image, draw, game, settings):
    _draw_team_column(
        image, draw, game, game.away, False, settings,
    )
    _draw_team_column(
        image, draw, game, game.home, True, settings,
    )
    cx = FOCUS_WIDTH // 2
    date = str(getattr(game, "date", "") or "").strip()
    if date:
        print_4x5_centered(draw, date, cx, 2, DIM_WHITE)
    start = kickoff_countdown(game) or str(
        getattr(game, "start_time", "") or ""
    ).strip()
    if start:
        print_gfx_5x7_centered(draw, start, cx, 11, WHITE)
    broadcast = str(getattr(game, "broadcast", "") or "").strip()
    if broadcast and not draw_broadcast_logo(
        image, broadcast, cx, 25, settings, game_logo_url(game),
    ):
        print_4x5_centered(draw, broadcast, cx, 24, DIM_WHITE)


def _draw_live_or_final(image, draw, game, settings):
    away_score = _safe_int(game.away_score)
    home_score = _safe_int(game.home_score)
    final = is_final(game)
    away_color = YELLOW
    home_color = YELLOW
    if final and away_score != home_score:
        if away_score < home_score:
            away_color = LOSING_SCORE
        else:
            home_color = LOSING_SCORE

    possession = str(getattr(game, "possession", "") or "").upper()
    live = not final and not is_scheduled(game)
    game_id = "nba:" + (
        str(getattr(game, "event_id", "") or "")
        or f"{game.away}@{game.home}"
    )
    _draw_team_column(
        image,
        draw,
        game,
        game.away,
        False,
        settings,
        score=away_score,
        score_color=away_color,
        show_possession=live and possession == str(game.away).upper(),
        show_status=live,
        in_bonus=_team_in_bonus(game, str(game.away).upper(), False),
        timeouts=getattr(game, "away_timeouts", None) if live else None,
        lineup=getattr(game, "away_lineup", ()) if live else (),
        game_id=game_id,
    )
    _draw_team_column(
        image,
        draw,
        game,
        game.home,
        True,
        settings,
        score=home_score,
        score_color=home_color,
        show_possession=live and possession == str(game.home).upper(),
        show_status=live,
        in_bonus=_team_in_bonus(game, str(game.home).upper(), True),
        timeouts=getattr(game, "home_timeouts", None) if live else None,
        lineup=getattr(game, "home_lineup", ()) if live else (),
        game_id=game_id,
    )

    cx = FOCUS_WIDTH // 2
    period = _period_text(game)
    if period:
        color = WHITE if final or is_halftime(game) else CLOCK_AMBER
        print_gfx_5x7_centered(draw, _fit_gfx(period, CENTER_LIMIT), cx, 1, color)

    if live and not is_halftime(game):
        label = play_line(
            getattr(game, "last_play_text", ""),
            getattr(game, "last_play_type", ""),
            getattr(game, "last_play_athlete", ""),
        )
        play_color = YELLOW if _safe_int(getattr(game, "last_play_points", 0)) > 0 else WHITE
        if FOCUS_WIDTH < 384:
            span = RIGHT_PANEL_LEFT - LEFT_PANEL_RIGHT - 3
            label = _fit_4x5(label, span)
            if label:
                print_4x5_centered(draw, label, cx, 10, play_color)
        else:
            label = _fit_gfx(label, CENTER_LIMIT)
            if label:
                print_gfx_5x7_centered(draw, label, cx, 10, play_color)

    if live and FOCUS_WIDTH >= 384:
        _draw_play_player(draw, game)


def render_nba_focus(game, settings):
    from common.board import install_focus, restore_focus

    install_focus(globals(), left=127, right=256, center_limit=118, settings=settings)
    league = (
        "cbb"
        if game.__class__.__name__ == "CollegeBasketballGame"
        else "nba"
    )
    token = _focus_league.set(league)
    try:
        image = Image.new("RGB", (FOCUS_WIDTH, FOCUS_HEIGHT), BLACK)
        draw = ImageDraw.Draw(image)
        if is_scheduled(game):
            _draw_scheduled(image, draw, game, settings)
        else:
            _draw_live_or_final(image, draw, game, settings)
        return image
    finally:
        _focus_league.reset(token)
        restore_focus(globals(), left=127, right=256, center_limit=118)


def render_cbb_focus(game, settings):
    return render_nba_focus(game, settings)
