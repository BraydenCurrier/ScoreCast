"""Team colors for a transition accent.

Missing leagues and missing clubs fall back to the GameLine blue.
The import is lazy so a sport module that is absent cannot break
the frame.
"""

from __future__ import annotations


_MODULES = {
    "nfl": "nfl.colors",
    "cfb": "cfb.colors",
    "nba": "nba.colors",
    "cbb": "cbb.colors",
    "nhl": "nhl.colors",
    "mlb": "mlb.colors",
}

_cache = {}


def _loader(sport):
    module_name = _MODULES.get(str(sport or "").lower())
    if module_name is None:
        return None
    if module_name not in _cache:
        try:
            module = __import__(module_name, fromlist=["team_color"])
            _cache[module_name] = getattr(module, "team_color", None)
        except Exception:
            _cache[module_name] = None
    return _cache[module_name]


def accents(sport, away, home):
    color_of = _loader(sport)
    if color_of is None:
        return None
    try:
        away_color = color_of(away)
        home_color = color_of(home)
    except Exception:
        return None
    if not isinstance(away_color, tuple) or not isinstance(home_color, tuple):
        return None
    return (away_color, home_color)
