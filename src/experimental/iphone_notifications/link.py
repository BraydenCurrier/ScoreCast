"""Bluetooth link state for the experimental ANCS session.

Pairing, a live ACL connection, and a working ANCS subscription are
separate. This module never reports the link as ready only because the
phone is paired.
"""

from __future__ import annotations

MAX_ATTEMPTS = 8


def backoff_seconds(attempt: int) -> float:
    """2, 4, 8, 16, then 30 seconds."""

    power = max(1, int(attempt))
    return float(min(30, 2 ** power))


# A classic connection can stay up after a restart without ANCS or AMS.
# Drop that link a couple of times so the phone connects to the
# solicitation. A link that already has those services is left alone.
_UNUSABLE_LINK_WAITS = (12.0, 30.0, 60.0)


def should_drop_unusable_link(
    *,
    connected: bool,
    pairing: bool,
    gatt_live: bool,
    stalled_for: float,
    attempts: int,
) -> bool:
    if pairing or not connected or gatt_live:
        return False
    if attempts < 0 or attempts >= len(_UNUSABLE_LINK_WAITS):
        return False
    return float(stalled_for) >= _UNUSABLE_LINK_WAITS[attempts]


class LinkSupervisor:
    def __init__(self):
        self.attempts = 0
        self.phase = "idle"
        self.next_retry = 0.0
        self.connected = False
        self.ancs_discovered = False
        self.notification_source = False
        self.data_source = False
        self.authorization = "unknown"

    def reset_attempts(self) -> None:
        self.attempts = 0
        if self.phase == "gave_up":
            self.phase = "reconnecting"
        self.next_retry = 0.0

    def on_subscribed(self) -> None:
        self.attempts = 0
        self.connected = True
        self.ancs_discovered = True
        self.notification_source = True
        self.data_source = True
        self.authorization = "authorized"
        self.phase = "subscribed"
        self.next_retry = 0.0

    def on_services(self, has_ancs: bool, subscribed: bool) -> None:
        self.connected = True
        self.ancs_discovered = bool(has_ancs)
        if subscribed and has_ancs:
            self.on_subscribed()
            return
        if has_ancs:
            self.authorization = "pending"
            self.phase = "discovering"
            return
        self.notification_source = False
        self.data_source = False
        self.authorization = "pending"
        self.phase = "waiting-for-ancs"

    def on_transport_down(self, now: float, *, expected: bool) -> str:
        self.connected = False
        self.ancs_discovered = False
        self.notification_source = False
        self.data_source = False
        if self.authorization == "authorized":
            self.authorization = "unknown"
        if expected:
            self.phase = "idle"
            return "idle"
        self.attempts += 1
        if self.attempts > MAX_ATTEMPTS:
            self.phase = "gave_up"
            self.next_retry = 0.0
            return "gave_up"
        self.phase = "reconnecting"
        self.next_retry = float(now) + backoff_seconds(self.attempts)
        return "reconnecting"

    def retry_due(self, now: float) -> bool:
        if self.phase != "reconnecting":
            return False
        return float(now) >= self.next_retry


def describe_link(
    *,
    enabled: bool,
    bluez_available: bool,
    adapter_present: bool,
    adapter_powered: bool,
    pairing: bool,
    paired: bool,
    connected: bool,
    ancs_discovered: bool,
    notification_source: bool,
    data_source: bool,
    phase: str,
) -> str:
    """Short status that keeps pairing, connection, and ANCS apart."""

    if not enabled:
        return "Disabled"
    if not bluez_available:
        return "BlueZ is unavailable"
    if not adapter_present:
        return "Bluetooth adapter not found"
    if not adapter_powered:
        return "Bluetooth adapter is off"
    if phase == "gave_up":
        return "Reconnecting paused"
    if phase == "reconnecting":
        return "Reconnecting"
    if connected and notification_source and data_source:
        return "Receiving notifications"
    if connected and ancs_discovered:
        return "ANCS found, subscription incomplete"
    if connected:
        return "Connected, ANCS not available yet"
    if pairing:
        return "Waiting for the iPhone to pair"
    if paired:
        return "Paired, iPhone not connected"
    return "Idle"
