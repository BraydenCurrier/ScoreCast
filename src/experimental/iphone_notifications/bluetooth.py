"""Start the BlueZ worker without importing D-Bus until the feature is on."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

_PACKAGES = ("bluez", "python3-dbus", "python3-gi")


def _load_serve():
    from experimental.iphone_notifications.bluez_client import serve

    return serve


def _package_script() -> Path:
    return (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "install-iphone-notifications.sh"
    )


def ensure_bluetooth_packages() -> bool:
    """Install BlueZ when an update left the system packages behind.

    The updater that switches to this release may be the previous
    version, which does not know about these packages. The service
    runs as root, so it can install them once the import fails.
    """
    if os.geteuid() != 0:
        return False
    environment = os.environ.copy()
    environment["DEBIAN_FRONTEND"] = "noninteractive"
    script = _package_script()
    try:
        if script.is_file():
            subprocess.run(
                ["bash", str(script)],
                check=True,
                env=environment,
                timeout=300,
            )
        else:
            subprocess.run(
                ["apt-get", "update"],
                check=True,
                env=environment,
                timeout=180,
            )
            subprocess.run(
                ["apt-get", "install", "-y", *_PACKAGES],
                check=True,
                env=environment,
                timeout=300,
            )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _missing_message(error: BaseException) -> str:
    return (
        "Install bluez, python3-dbus, and python3-gi "
        f"({type(error).__name__})"
    )


def run_bluez(stop_event: threading.Event, controller) -> None:
    """Own the Bluetooth thread until the feature is turned off.

    Missing BlueZ packages leave the sports ticker running. The thread
    installs them once, then waits quietly if they still cannot load.
    """

    try:
        serve = _load_serve()
    except Exception as error:
        if not ensure_bluetooth_packages():
            controller.note_dependencies(False, _missing_message(error))
            stop_event.wait()
            return
        try:
            serve = _load_serve()
        except Exception as retry_error:
            controller.note_dependencies(False, _missing_message(retry_error))
            stop_event.wait()
            return
    serve(stop_event, controller)
