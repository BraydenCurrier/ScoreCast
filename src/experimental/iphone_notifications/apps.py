"""Apps a customer can allow onto the board.

Bundle ids are matched case-insensitively. An app that is not in this
list stays off unless the customer allows every notification.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PhoneApp:
    key: str
    label: str
    bundle_ids: tuple[str, ...]
    accent: tuple[int, int, int]
    icon: str

    @property
    def board_label(self) -> str:
        return self.label.upper()


PHONE_APPS: tuple[PhoneApp, ...] = (
    PhoneApp("messages", "Messages", ("com.apple.mobilesms",), (52, 199, 89), "message"),
    PhoneApp("phone", "Phone", ("com.apple.mobilephone",), (48, 209, 88), "phone"),
    PhoneApp("instagram", "Instagram", ("com.burbn.instagram",), (225, 48, 108), "message"),
    PhoneApp("x", "X", ("com.atebits.tweetie2",), (232, 232, 232), "message"),
    PhoneApp("espn", "ESPN", ("com.espn.scorecenter",), (224, 24, 24), "generic"),
    PhoneApp("snapchat", "Snapchat", ("com.toyopagroup.picaboo",), (255, 252, 0), "message"),
    PhoneApp("tiktok", "TikTok", ("com.zhiliaoapp.musically",), (255, 255, 255), "message"),
    PhoneApp("whatsapp", "WhatsApp", ("net.whatsapp.whatsapp",), (37, 211, 102), "message"),
    PhoneApp("facebook", "Facebook", ("com.facebook.facebook",), (24, 119, 242), "message"),
    PhoneApp("messenger", "Messenger", ("com.facebook.messenger",), (0, 132, 255), "message"),
    PhoneApp("youtube", "YouTube", ("com.google.ios.youtube",), (255, 0, 0), "generic"),
    PhoneApp("gmail", "Gmail", ("com.google.gmail",), (234, 67, 53), "mail"),
    PhoneApp("mail", "Mail", ("com.apple.mobilemail",), (0, 122, 255), "mail"),
    PhoneApp(
        "outlook",
        "Outlook",
        ("com.microsoft.office.outlook", "com.microsoft.outlook"),
        (0, 120, 212),
        "mail",
    ),
    PhoneApp(
        "teams",
        "Teams",
        ("com.microsoft.teams", "com.microsoft.skype.teams"),
        (98, 100, 167),
        "teams",
    ),
    PhoneApp("slack", "Slack", ("com.tinyspeck.chatlyio",), (224, 30, 90), "message"),
    PhoneApp("discord", "Discord", ("com.hammerandchisel.discord",), (88, 101, 242), "message"),
    PhoneApp("spotify", "Spotify", ("com.spotify.client",), (30, 215, 96), "generic"),
    PhoneApp("reddit", "Reddit", ("com.reddit.reddit",), (255, 69, 0), "message"),
    PhoneApp("calendar", "Calendar", ("com.apple.mobilecal",), (255, 59, 48), "calendar"),
)

_BY_KEY = {app.key: app for app in PHONE_APPS}
_BY_BUNDLE = {
    bundle: app
    for app in PHONE_APPS
    for bundle in app.bundle_ids
}


def known_bundle_ids() -> set[str]:
    return set(_BY_BUNDLE)


def app_for_bundle(app_id: str) -> PhoneApp | None:
    return _BY_BUNDLE.get(str(app_id or "").strip().lower())


def normalize_allowed_apps(value) -> tuple[str, ...]:
    """Keep only known app keys, in the order shown in settings."""

    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, (list, tuple)):
        return ()
    wanted = {str(item or "").strip().lower() for item in value}
    return tuple(app.key for app in PHONE_APPS if app.key in wanted)


def allows_app(app_id: str, allow_all: bool, allowed: tuple[str, ...] | list[str]) -> bool:
    """True when this notification may reach the board."""

    if allow_all:
        return True
    app = app_for_bundle(app_id)
    if app is None:
        return False
    return app.key in set(allowed)
