import json
import os
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any


SETTINGS_DIR = Path(
    os.getenv(
        "SCORECAST_CONFIG_DIR",
        "/var/lib/scorecast",
    )
)

SETTINGS_FILE = SETTINGS_DIR / "settings.json"


DEFAULT_SETTINGS = {
    "timezone": "auto",
    "hour_clock": "12",
    "clock_theme": "off",
    "scroll_speed": 30.0,
    "brightness": 40,
    "refresh_interval": 30,
    "fps": 90,
    "hidden_games": [],
    "game_order": [],

    "favorite_teams": {
        "mlb": [],
        "nfl": [],
        "cfb": [],
        "nba": [],
        "cbb": [],
        "nhl": [],
        "soccer": [],
    },

    "alerts": {
        "enabled": False,

        "possession_enabled": True,
        "redzone_enabled": True,
        "touchdown_enabled": True,
        "field_goal_enabled": True,
        "homerun_enabled": True,
        "mlb_win_enabled": True,
        "close_game_enabled": True,
        "player_alerts_enabled": True,

        "teams": {
            "nfl": [],
            "cfb": [],
            "mlb": [],
        },

        "players": {
            "nfl": [],
        },

        "chant_enabled": False,
        "cooldown_seconds": 20,
        "poll_interval_seconds": 3.0,
        "confirmations_required": 2,
        "chant_frame_seconds": 0.65,
        "details_frame_seconds": 5.0,
    },

    "logo_variants": {
        "nfl": {
            "ARI": "current",
            "DEN": "1993",
            "LAR": "classic",
            "MIA": "2002",
            "NE": "classic",
            "PHI": "classic",
            "PIT": "classic",
            "TEN": "classic",
            "WSH": "1983",
        }
    },

    "music": {
        "enabled": False,
        "provider": "spotify",
        "poll_interval": 5,
        "display_mode": "auto",
    },

    "cfb": {
        "selected_conferences": ["80"],
    },

    "cbb": {
        "selected_conferences": ["50"],
    },

    "soccer": {
        "selected_leagues": [
            "eng.1",
            "uefa.champions",
            "usa.1",
        ],
    },

    "stocks": {
        "symbols": [
            "SPY",
            "QQQ",
            "AAPL",
            "NVDA",
            "MSFT",
        ],
        "names": {
            "SPY": "S&P 500",
            "QQQ": "Nasdaq 100",
            "AAPL": "Apple",
            "NVDA": "Nvidia",
            "MSFT": "Microsoft",
        },
    },

    "fantasy": {
        "enabled": False,
        "provider": "sleeper",
        "username": "",
        "user_id": "",
        "season": "2026",
        "refresh_interval": 120,
        "selected_leagues": [],
        "espn_sport": "ffl",
        "espn_leagues": [],
        "espn_swid": "",
        "espn_s2": "",
    },

    "player_cards": {
        "enabled": True,
        "players": [],
    },

    "modes": {
        "enabled": [],
        "custom": [],
    },

    "focus_mode": {
        "enabled": False,
        "nfl_game_ids": [],
        "cfb_game_ids": [],
        "mlb_game_ids": [],
        "nba_game_ids": [],
        "cbb_game_ids": [],
        "nhl_game_ids": [],
        "rotation_seconds": 30,
    },

    "bets": {
        "ticker_enabled": True,
        "notifications_enabled": True,
    },

    "weather": {
        "location": "",
    },

    "countdown": {
        "game_id": "",
        "away": "",
        "home": "",
        "start_at": "",
    },

    "message": {
        "enabled": False,
        "scroll": True,
        "speed": 30,
        "background": "#000000",
        "items": [],
    },

    "developer": {
        "test_games": False,
        "score_slide": True,
        # 6 is the full chain. 3 is the short board.
        "panels": 6,
    },

    # Balanced is the default so an older settings file keeps smooth
    # motion without a reset. Off and Broadcast are chosen in the app.
    "animations": {
        "preset": "balanced",
        "transitions": True,
        "scores": True,
        "alerts": True,
        "startup": True,
        "speed": "normal",
        "reduced_motion": False,
    },

    "developer_unlocked": False,

}


_settings_lock = threading.RLock()

_cached_settings: dict[str, Any] | None = None
_cached_mtime_ns: int | None = None


def ensure_settings_directory() -> None:
    SETTINGS_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )


def clear_settings_cache() -> None:
    global _cached_settings, _cached_mtime_ns
    with _settings_lock:
        _cached_settings = None
        _cached_mtime_ns = None


def deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
) -> dict[str, Any]:
   
    result = deepcopy(base)

    for key, value in override.items():
        existing_value = result.get(key)

        if isinstance(existing_value, dict) and isinstance(value, dict):
            result[key] = deep_merge(
                existing_value,
                value,
            )
        else:
            result[key] = deepcopy(value)

    return result


def _get_settings_mtime_ns() -> int | None:
    try:
        return SETTINGS_FILE.stat().st_mtime_ns
    except OSError:
        return None


def _sync_directory(directory: Path) -> None:
    directory_fd: int | None = None

    try:
        directory_fd = os.open(
            directory,
            os.O_RDONLY,
        )
        os.fsync(directory_fd)
    except OSError:
        # Some filesystems may not support syncing a directory.
        pass
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def _write_json_atomic(
    path: Path,
    data: dict[str, Any],
) -> None:
    
    ensure_settings_directory()

    temporary_path = path.with_name(
        f".{path.name}.tmp"
    )

    try:
        with temporary_path.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                data,
                file,
                indent=2,
                ensure_ascii=False,
            )
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())

        os.replace(
            temporary_path,
            path,
        )

        _sync_directory(path.parent)

    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass


def _ensure_settings_file() -> None:
    ensure_settings_directory()

    if SETTINGS_FILE.exists():
        return

    _write_json_atomic(
        SETTINGS_FILE,
        deepcopy(DEFAULT_SETTINGS),
    )


def _load_saved_settings() -> dict[str, Any]:
    try:
        with SETTINGS_FILE.open(
            "r",
            encoding="utf-8",
        ) as file:
            loaded = json.load(file)

        if not isinstance(loaded, dict):
            raise ValueError(
                "The settings file must contain a JSON object."
            )

        return loaded

    except FileNotFoundError:
        return {}

    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(
            f"Unable to load settings from {SETTINGS_FILE}: {error}"
        )
        try:
            from common.error_log import record_error
            record_error("SETTINGS-LOAD", error, source="settings")
        except Exception:
            pass

        corrupt_path = SETTINGS_FILE.with_suffix(
            SETTINGS_FILE.suffix + ".corrupt"
        )

        try:
            os.replace(
                SETTINGS_FILE,
                corrupt_path,
            )
            print(
                f"Corrupt settings were moved to {corrupt_path}"
            )
        except OSError:
            pass

        return {}


def load_settings() -> dict[str, Any]:
    global _cached_settings
    global _cached_mtime_ns

    with _settings_lock:
        _ensure_settings_file()

        current_mtime_ns = _get_settings_mtime_ns()

        if (
            _cached_settings is not None
            and _cached_mtime_ns == current_mtime_ns
        ):
            return deepcopy(_cached_settings)

        saved_settings = _load_saved_settings()

        settings = deep_merge(
            DEFAULT_SETTINGS,
            saved_settings,
        )

        if settings != saved_settings:
            _write_json_atomic(
                SETTINGS_FILE,
                settings,
            )
            current_mtime_ns = _get_settings_mtime_ns()

        _cached_settings = deepcopy(settings)
        _cached_mtime_ns = current_mtime_ns

        return deepcopy(settings)


def save_settings(
    settings: dict[str, Any],
) -> dict[str, Any]:
    
    global _cached_settings
    global _cached_mtime_ns

    if not isinstance(settings, dict):
        raise TypeError("settings must be a dictionary")

    with _settings_lock:
        clean_settings = deep_merge(
            DEFAULT_SETTINGS,
            settings,
        )

        _write_json_atomic(
            SETTINGS_FILE,
            clean_settings,
        )

        _cached_settings = deepcopy(clean_settings)
        _cached_mtime_ns = _get_settings_mtime_ns()

        return deepcopy(clean_settings)


def get_settings() -> dict[str, Any]:
    return load_settings()


def update_settings(
    new_values: dict[str, Any],
) -> dict[str, Any]:

    if not isinstance(new_values, dict):
        raise TypeError("new_values must be a dictionary")

    with _settings_lock:
        current_settings = load_settings()

        updated_settings = deep_merge(
            current_settings,
            new_values,
        )

        return save_settings(updated_settings)


def get_developer_settings(
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from common.board import normalize_panels

    source = DEFAULT_SETTINGS["developer"]
    current = settings if settings is not None else load_settings()
    override = current.get("developer")

    if not isinstance(override, dict):
        override = {}

    return {
        "test_games": bool(
            override.get("test_games", source["test_games"])
        ),
        "score_slide": bool(
            override.get("score_slide", source["score_slide"])
        ),
        "panels": normalize_panels(
            override.get("panels", source["panels"])
        ),
    }