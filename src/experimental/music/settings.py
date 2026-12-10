"""Developer-only Now Playing settings. Everything starts off."""

from __future__ import annotations

from dataclasses import dataclass

_LAYOUTS = {"premium", "minimal", "visualizer", "ticker"}
_BEHAVIORS = {"manual", "automatic", "rotation", "alert", "standby"}
_ACCENTS = {"auto", "green", "blue", "purple", "amber"}
_KEYS = (
    "enabled",
    "artwork_enabled",
    "karaoke",
    "dynamic_colors",
    "equalizer",
    "progress",
    "timestamps",
    "track_animations",
    "scroll_title",
    "scroll_artist",
    "layout",
    "behavior",
    "show_on_board",
    "music_seconds",
    "sports_seconds",
    "alert_seconds",
    "pause_timeout",
    "scroll_speed",
    "equalizer_speed",
    "accent",
    "hide_preview",
)


@dataclass(frozen=True)
class MusicSettings:
    enabled: bool = False
    artwork_enabled: bool = False
    karaoke: bool = False
    dynamic_colors: bool = True
    equalizer: bool = True
    progress: bool = True
    timestamps: bool = True
    track_animations: bool = True
    scroll_title: bool = True
    scroll_artist: bool = False
    layout: str = "premium"
    behavior: str = "automatic"
    show_on_board: bool = False
    music_seconds: int = 10
    sports_seconds: int = 20
    alert_seconds: int = 5
    pause_timeout: int = 30
    scroll_speed: int = 24
    equalizer_speed: float = 1.0
    accent: str = "auto"
    hide_preview: bool = False

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "artwork_enabled": self.artwork_enabled,
            "karaoke": self.karaoke,
            "dynamic_colors": self.dynamic_colors,
            "equalizer": self.equalizer,
            "progress": self.progress,
            "timestamps": self.timestamps,
            "track_animations": self.track_animations,
            "scroll_title": self.scroll_title,
            "scroll_artist": self.scroll_artist,
            "layout": self.layout,
            "behavior": self.behavior,
            "show_on_board": self.show_on_board,
            "music_seconds": self.music_seconds,
            "sports_seconds": self.sports_seconds,
            "alert_seconds": self.alert_seconds,
            "pause_timeout": self.pause_timeout,
            "scroll_speed": self.scroll_speed,
            "equalizer_speed": self.equalizer_speed,
            "accent": self.accent,
            "hide_preview": self.hide_preview,
        }


def _bool(value, default: bool) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if value is None:
        return default
    return bool(value)


def _choice(value, allowed: set[str], default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in allowed else default


def _int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _speed(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 1.0
    return max(0.4, min(2.5, number))


def normalize(raw) -> MusicSettings:
    source = raw if isinstance(raw, dict) else {}
    return MusicSettings(
        enabled=_bool(source.get("enabled"), False),
        artwork_enabled=_bool(source.get("artwork_enabled"), False),
        karaoke=_bool(source.get("karaoke"), False),
        dynamic_colors=_bool(source.get("dynamic_colors"), True),
        equalizer=_bool(source.get("equalizer"), True),
        progress=_bool(source.get("progress"), True),
        timestamps=_bool(source.get("timestamps"), True),
        track_animations=_bool(source.get("track_animations"), True),
        scroll_title=_bool(source.get("scroll_title"), True),
        scroll_artist=_bool(source.get("scroll_artist"), False),
        layout=_choice(source.get("layout"), _LAYOUTS, "premium"),
        behavior=_choice(source.get("behavior"), _BEHAVIORS, "automatic"),
        show_on_board=_bool(source.get("show_on_board"), False),
        music_seconds=_int(source.get("music_seconds"), 10, 5, 120),
        sports_seconds=_int(source.get("sports_seconds"), 20, 5, 120),
        alert_seconds=_int(source.get("alert_seconds"), 5, 2, 30),
        pause_timeout=_int(source.get("pause_timeout"), 30, 5, 180),
        scroll_speed=_int(source.get("scroll_speed"), 24, 8, 80),
        equalizer_speed=_speed(source.get("equalizer_speed")),
        accent=_choice(source.get("accent"), _ACCENTS, "auto"),
        hide_preview=_bool(source.get("hide_preview"), False),
    )


def load_music_settings(settings=None) -> MusicSettings:
    if settings is None:
        from common.settings import get_settings

        settings = get_settings()
    developer = settings.get("developer") if isinstance(settings, dict) else None
    raw = {}
    if isinstance(developer, dict):
        candidate = developer.get("music")
        if isinstance(candidate, dict):
            raw = candidate
    return normalize(raw)


def save_music_settings(changes: dict) -> MusicSettings:
    current = load_music_settings().as_dict()
    if isinstance(changes, dict):
        for key in _KEYS:
            if key in changes:
                current[key] = changes[key]
    cfg = normalize(current)
    from common.settings import update_settings

    update_settings({"developer": {"music": cfg.as_dict()}})
    return cfg
