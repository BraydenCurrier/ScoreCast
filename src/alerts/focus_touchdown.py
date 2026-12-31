"""Play the touchdown animation on a focused football game.

A full touchdown alert still owns the board when alerts are on for the
scoring team. Otherwise focus mode plays only the team-color animation.
"""

from __future__ import annotations

from alerts.manager import PossessionAlertManager
from alerts.teams import get_team_alert
from alerts.touchdown_intro import INTRO_SECONDS, render_touchdown_intro


class _FocusTeam:
    def __init__(self, league, team):
        self.league = league
        self.team = team


class FocusTouchdownFrame:
    def __init__(self, image, identity, accent):
        self.image = image
        self.identity = identity
        self.accent = accent


class FocusTouchdownController:
    def __init__(self):
        self._scores = {}
        self._active = None

    def dismiss(self):
        """Drop a running animation without forgetting the last scores."""
        self._active = None

    def frame(self, games, settings, now):
        if self._active is not None:
            elapsed = float(now) - self._active["started"]
            if elapsed < INTRO_SECONDS:
                return self._render(self._active, elapsed)
            self._active = None

        event = self._next_event(games, settings)
        if event is None:
            return None

        event["started"] = float(now)
        self._active = event
        return self._render(event, 0.0)

    def _next_event(self, games, settings):
        for game in games or ():
            event = self._observe(game, settings)
            if event is not None:
                return event
        return None

    def _observe(self, game, settings):
        league = _league(game)
        if not league:
            return None

        key = _game_key(game, league)
        away = str(getattr(game, "away", "") or "").upper()
        home = str(getattr(game, "home", "") or "").upper()
        away_score = _score(getattr(game, "away_score", 0))
        home_score = _score(getattr(game, "home_score", 0))
        previous = self._scores.get(key)
        self._scores[key] = (away_score, home_score)
        if previous is None:
            return None

        previous_away, previous_home = previous
        away_delta = away_score - previous_away
        home_delta = home_score - previous_home
        if away_delta > 0 and home_delta <= 0:
            team = away
            points = away_delta
        elif home_delta > 0 and away_delta <= 0:
            team = home
            points = home_delta
        else:
            return None

        play_text = str(getattr(game, "last_play_text", "") or "")
        if PossessionAlertManager._scoring_type(play_text, points) != "TOUCHDOWN":
            return None
        if _touchdown_alerts_on(settings, league, team):
            return None

        definition = get_team_alert(team, league=league)
        if definition is None:
            return None

        return {
            "league": league,
            "team": team,
            "game_key": key,
            "primary": definition.primary,
            "accent": definition.accent,
        }

    def _render(self, event, elapsed):
        image = render_touchdown_intro(
            elapsed,
            primary=event["primary"],
            accent=event["accent"],
            alert=_FocusTeam(event["league"], event["team"]),
        )
        return FocusTouchdownFrame(
            image,
            (
                "focus-touchdown",
                event["league"],
                event["team"],
                event["game_key"],
                event["started"],
            ),
            (event["primary"], event["accent"]),
        )


def _league(game):
    name = game.__class__.__name__
    if name == "FootballGame":
        return "nfl"
    if name == "CollegeFootballGame":
        return "cfb"
    return ""


def _game_key(game, league):
    event_id = str(getattr(game, "event_id", "") or "").strip()
    if event_id:
        return f"{league}:{event_id}"
    away = str(getattr(game, "away", "") or "").upper()
    home = str(getattr(game, "home", "") or "").upper()
    return f"{league}:{away}@{home}"


def _score(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _touchdown_alerts_on(settings, league, team):
    alerts = settings.get("alerts") if isinstance(settings, dict) else None
    if not isinstance(alerts, dict) or not alerts.get("enabled"):
        return False
    if not alerts.get("touchdown_enabled", True):
        return False

    teams_by_league = alerts.get("teams")
    if not isinstance(teams_by_league, dict):
        teams_by_league = {}

    if league == "nfl" and "nfl" not in teams_by_league:
        watched = alerts.get("possession_teams") or []
    else:
        watched = teams_by_league.get(league) or []

    return team in {str(item).strip().upper() for item in watched}


focus_touchdowns = FocusTouchdownController()
