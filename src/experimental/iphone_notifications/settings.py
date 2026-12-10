"""Saved switches for the experimental iPhone notification test.

Notification text is not a setting and is not written here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from experimental.iphone_notifications.apps import normalize_allowed_apps
from experimental.iphone_notifications.models import (
    PRIVACY_DETAILED,
    PRIVACY_LEVELS,
    PRIVACY_PRIVATE,
    PRIVACY_STANDARD,
)

_MAC = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_KEYS = (
    "enabled",
    "display_on_led",
    "privacy",
    "duration_seconds",
    "paired_address",
    "paired_name",
    "allow_all_apps",
    "allowed_apps",
)


@dataclass(frozen=True)
class IPhoneSettings:
    enabled: bool = False
    display_on_led: bool = True
    privacy: str = PRIVACY_PRIVATE
    duration_seconds: int = 5
    paired_address: str = ""
    paired_name: str = ""
    allow_all_apps: bool = True
    allowed_apps: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "display_on_led": self.display_on_led,
            "privacy": self.privacy,
            "duration_seconds": self.duration_seconds,
            "paired_address": self.paired_address,
            "paired_name": self.paired_name,
            "allow_all_apps": self.allow_all_apps,
            "allowed_apps": list(self.allowed_apps),
        }


def _bool(value, default: bool) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if value is None:
        return default
    return bool(value)


def _privacy(value) -> str:
    text = str(value or "").strip().lower()
    if text in PRIVACY_LEVELS:
        return text
    return PRIVACY_PRIVATE


def _duration(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 5
    return max(2, min(30, number))


def _address(value) -> str:
    text = str(value or "").strip().upper()
    if _MAC.fullmatch(text):
        return text
    return ""


def _name(value) -> str:
    text = "".join(char for char in str(value or "") if char.isprintable())
    return " ".join(text.split())[:64]


def _allow_all(value) -> bool:
    if value is None:
        return True
    return _bool(value, True)


def normalize(raw) -> IPhoneSettings:
    source = raw if isinstance(raw, dict) else {}
    return IPhoneSettings(
        enabled=_bool(source.get("enabled"), False),
        display_on_led=_bool(source.get("display_on_led"), True),
        privacy=_privacy(source.get("privacy")),
        duration_seconds=_duration(source.get("duration_seconds")),
        paired_address=_address(source.get("paired_address")),
        paired_name=_name(source.get("paired_name")),
        allow_all_apps=_allow_all(source.get("allow_all_apps")),
        allowed_apps=normalize_allowed_apps(source.get("allowed_apps")),
    )


def load_iphone_settings(settings=None) -> IPhoneSettings:
    if settings is None:
        from common.settings import get_settings

        settings = get_settings()
    developer = settings.get("developer") if isinstance(settings, dict) else None
    raw = {}
    if isinstance(developer, dict):
        candidate = developer.get("iphone_notifications")
        if isinstance(candidate, dict):
            raw = candidate
    return normalize(raw)


def save_iphone_settings(changes: dict) -> IPhoneSettings:
    current = load_iphone_settings().as_dict()
    if isinstance(changes, dict):
        for key in _KEYS:
            if key in changes:
                current[key] = changes[key]
    cfg = normalize(current)
    from common.settings import update_settings

    update_settings({"developer": {"iphone_notifications": cfg.as_dict()}})
    return cfg


def privacy_rank(level: str) -> int:
    if level == PRIVACY_DETAILED:
        return 2
    if level == PRIVACY_STANDARD:
        return 1
    return 0
