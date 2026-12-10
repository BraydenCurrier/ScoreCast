"""Privacy filter for notification text.

Private is the default. Detailed text stays in memory only long enough
to build the filtered line. Callers must not log the title or message.
The sensitive-code check is a best effort, not a guarantee.
"""

from __future__ import annotations

import re

from experimental.iphone_notifications.apps import app_for_bundle, known_bundle_ids
from experimental.iphone_notifications.models import (
    CATEGORY_EMAIL,
    CATEGORY_INCOMING_CALL,
    CATEGORY_MISSED_CALL,
    CATEGORY_SCHEDULE,
    PRIVACY_DETAILED,
    PRIVACY_STANDARD,
    IncomingNotification,
    Presentation,
    category_label,
)

_CODE_WORD = re.compile(
    r"\b("
    r"verification|passcode|one[- ]time|otp|2fa|two[- ]factor|"
    r"security code|login code|confirmation code|"
    r"auth(?:entication)? code|your code|use code|code is|code:"
    r")\b",
    re.IGNORECASE,
)
_GOOGLE_CODE = re.compile(r"\bG-\d{5,8}\b", re.IGNORECASE)
_ONLY_CODE = re.compile(r"(?:code[:\s-]*)?\d{4,8}", re.IGNORECASE)
_DIGITS = re.compile(r"\d{3,8}")

_CATEGORY_ICONS = {
    CATEGORY_INCOMING_CALL: "phone",
    CATEGORY_MISSED_CALL: "phone",
    CATEGORY_EMAIL: "mail",
    CATEGORY_SCHEDULE: "calendar",
}


def known_app_ids() -> set[str]:
    return known_bundle_ids()


def looks_sensitive(title: str, subtitle: str, message: str) -> bool:
    """True when the text is likely a login or verification code."""

    parts = [str(title or ""), str(subtitle or ""), str(message or "")]
    blob = " ".join(part for part in parts if part).strip()
    if not blob:
        return False
    if _GOOGLE_CODE.search(blob):
        return True
    if _CODE_WORD.search(blob) and _DIGITS.search(blob):
        return True
    for part in (title, message):
        text = " ".join(str(part or "").split())
        if text and _ONLY_CODE.fullmatch(text):
            return True
    return False


def _profile(app_id: str, category_id: int) -> tuple[str, tuple[int, int, int], str]:
    if category_id == CATEGORY_INCOMING_CALL:
        return "INCOMING CALL", (48, 209, 88), "phone"
    if category_id == CATEGORY_MISSED_CALL:
        return "MISSED CALL", (48, 209, 88), "phone"
    app = app_for_bundle(app_id)
    if app is not None:
        return app.board_label, app.accent, app.icon
    icon = _CATEGORY_ICONS.get(category_id, "generic")
    accent = (90, 160, 255)
    return category_label(category_id), accent, icon


def _clean(value: str, limit: int) -> str:
    text = " ".join(str(value or "").replace("\x00", " ").split())
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text


def present(notification: IncomingNotification, privacy: str) -> Presentation:
    """Build the display and monitor text allowed for this privacy level."""

    label, accent, icon = _profile(notification.app_id, int(notification.category_id))
    title = _clean(notification.title, 80)
    subtitle = _clean(notification.subtitle, 80)
    message = _clean(notification.message, 140)
    sensitive = looks_sensitive(title, subtitle, message)
    level = privacy if privacy in {PRIVACY_STANDARD, PRIVACY_DETAILED} else "private"
    show_body = level == PRIVACY_DETAILED and not sensitive
    show_title = level in {PRIVACY_STANDARD, PRIVACY_DETAILED} and not sensitive

    if not show_title and not show_body:
        line = "NOTIFICATION"
        detail = ""
    elif show_body:
        if title and message:
            line = f"{title}: {message}"
        else:
            line = message or title or subtitle or "NOTIFICATION"
        detail = line
    else:
        line = title or subtitle or "NOTIFICATION"
        detail = title

    if len(line) > 160:
        line = line[:160].rstrip()
    if len(detail) > 120:
        detail = detail[:120].rstrip()

    app = label
    if level != "private" and notification.app_id and not sensitive:
        app = f"{label} · {notification.app_id}"
        if len(app) > 80:
            app = app[:80]

    suppressed = "sensitive" if sensitive else ""
    return Presentation(
        label=label,
        line=line,
        accent=accent,
        icon=icon,
        app=app,
        detail=detail,
        suppressed=suppressed,
        sensitive=sensitive,
    )
