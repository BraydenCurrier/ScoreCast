"""Canned notifications for the LED renderer.

These are marked simulated. They use the same filter and queue as a
notification that arrived over Bluetooth.
"""

from __future__ import annotations

from experimental.iphone_notifications.models import (
    CATEGORY_EMAIL,
    CATEGORY_INCOMING_CALL,
    CATEGORY_OTHER,
    CATEGORY_SCHEDULE,
    CATEGORY_SOCIAL,
    SOURCE_SIMULATION,
    IncomingNotification,
)

_LONG = (
    "This is a long scrolling message meant to travel across the LED board "
    "so the renderer can be checked without a phone"
)


def _note(uid: int, **kwargs) -> IncomingNotification:
    return IncomingNotification(
        source=SOURCE_SIMULATION,
        uid=int(uid),
        event="added",
        simulated=True,
        **kwargs,
    )


def build_simulations(kind: str, first_uid: int) -> list[IncomingNotification] | None:
    """Return the notices for one developer test, or None when unknown."""

    uid = int(first_uid)
    kind = str(kind or "").strip().lower()
    catalog = {
        "message": [_note(
            uid,
            category_id=CATEGORY_SOCIAL,
            app_id="com.apple.MobileSMS",
            title="John",
            message="Hey, are you available?",
        )],
        "call": [_note(
            uid,
            category_id=CATEGORY_INCOMING_CALL,
            app_id="com.apple.mobilephone",
            title="John Smith",
        )],
        "outlook": [_note(
            uid,
            category_id=CATEGORY_EMAIL,
            app_id="com.microsoft.Office.Outlook",
            title="New email received",
        )],
        "gmail": [_note(
            uid,
            category_id=CATEGORY_EMAIL,
            app_id="com.google.Gmail",
            title="New email received",
        )],
        "calendar": [_note(
            uid,
            category_id=CATEGORY_SCHEDULE,
            app_id="com.apple.mobilecal",
            title="Practice at 6:00",
        )],
        "teams": [_note(
            uid,
            category_id=CATEGORY_SOCIAL,
            app_id="com.microsoft.teams",
            title="Alex",
            message="Standup is starting",
        )],
        "generic": [_note(
            uid,
            category_id=CATEGORY_OTHER,
            app_id="com.example.Demo",
            title="New notification received",
        )],
        "long": [_note(
            uid,
            category_id=CATEGORY_SOCIAL,
            app_id="com.apple.MobileSMS",
            title="Jordan",
            message=_LONG,
        )],
    }
    if kind == "burst":
        return [
            _note(uid, category_id=CATEGORY_OTHER, app_id="com.example.Demo", title="First notice"),
            _note(uid + 1, category_id=CATEGORY_OTHER, app_id="com.example.Demo", title="Second notice"),
            _note(uid + 2, category_id=CATEGORY_OTHER, app_id="com.example.Demo", title="Third notice"),
        ]
    notes = catalog.get(kind)
    if notes is None:
        return None
    return notes
