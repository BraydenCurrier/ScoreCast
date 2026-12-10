"""Notification records that are not tied to one phone platform.

Apple notifications are the first source. A later Android or mail
source can build the same record and reuse the filter, queue, and
LED renderer.
"""

from __future__ import annotations

from dataclasses import dataclass


SOURCE_IPHONE = "iphone"
SOURCE_SIMULATION = "simulation"

EVENT_ADDED = "added"
EVENT_MODIFIED = "modified"
EVENT_REMOVED = "removed"

PRIVACY_PRIVATE = "private"
PRIVACY_STANDARD = "standard"
PRIVACY_DETAILED = "detailed"
PRIVACY_LEVELS = (PRIVACY_PRIVATE, PRIVACY_STANDARD, PRIVACY_DETAILED)

CATEGORY_OTHER = 0
CATEGORY_INCOMING_CALL = 1
CATEGORY_MISSED_CALL = 2
CATEGORY_VOICEMAIL = 3
CATEGORY_SOCIAL = 4
CATEGORY_SCHEDULE = 5
CATEGORY_EMAIL = 6
CATEGORY_NEWS = 7
CATEGORY_HEALTH = 8
CATEGORY_BUSINESS = 9
CATEGORY_LOCATION = 10
CATEGORY_ENTERTAINMENT = 11

CATEGORY_LABELS = {
    CATEGORY_OTHER: "NOTIFICATION",
    CATEGORY_INCOMING_CALL: "INCOMING CALL",
    CATEGORY_MISSED_CALL: "MISSED CALL",
    CATEGORY_VOICEMAIL: "VOICEMAIL",
    CATEGORY_SOCIAL: "SOCIAL",
    CATEGORY_SCHEDULE: "CALENDAR",
    CATEGORY_EMAIL: "EMAIL",
    CATEGORY_NEWS: "NEWS",
    CATEGORY_HEALTH: "HEALTH",
    CATEGORY_BUSINESS: "FINANCE",
    CATEGORY_LOCATION: "LOCATION",
    CATEGORY_ENTERTAINMENT: "ENTERTAINMENT",
}


def category_label(category_id: int) -> str:
    try:
        number = int(category_id)
    except (TypeError, ValueError):
        number = CATEGORY_OTHER
    return CATEGORY_LABELS.get(number, "NOTIFICATION")


@dataclass
class IncomingNotification:
    """One notification from any source, before privacy filtering."""

    source: str
    uid: int
    event: str
    category_id: int
    app_id: str = ""
    title: str = ""
    subtitle: str = ""
    message: str = ""
    pre_existing: bool = False
    simulated: bool = False


@dataclass(frozen=True)
class Presentation:
    """What may be shown after the privacy filter runs."""

    label: str
    line: str
    accent: tuple[int, int, int]
    icon: str
    app: str
    detail: str
    suppressed: str
    sensitive: bool
