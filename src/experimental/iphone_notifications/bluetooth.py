"""Start the BlueZ worker without importing D-Bus until the feature is on."""

from __future__ import annotations

import threading


def run_bluez(stop_event: threading.Event, controller) -> None:
    """Own the Bluetooth thread until the feature is turned off.

    Missing BlueZ packages leave the sports ticker running. The thread
    waits quietly instead of polling.
    """

    try:
        from experimental.iphone_notifications.bluez_client import serve
    except Exception as error:
        controller.note_dependencies(
            False,
            "Install bluez, python3-dbus, and python3-gi "
            f"({type(error).__name__})",
        )
        stop_event.wait()
        return
    serve(stop_event, controller)
