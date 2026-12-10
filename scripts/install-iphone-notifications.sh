#!/usr/bin/env bash
# Bluetooth packages for the experimental iPhone notification test.
# scripts/install.sh installs these on every new GameLine Pro setup.
# Use this script on a board that was installed before that change.
# The feature stays off until a root developer enables it.
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this with sudo, for example: sudo bash scripts/install-iphone-notifications.sh" >&2
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y bluez python3-dbus python3-gi
systemctl enable bluetooth.service
if [[ -f /etc/bluetooth/main.conf ]]; then
    python3 - /etc/bluetooth/main.conf <<'PY'
import sys
from pathlib import Path
path = Path(sys.argv[1])
wanted = {
    "ControllerMode": "dual",
    "FastConnectable": "true",
    "JustWorksRepairing": "always",
    "Privacy": "off",
}
lines = []
seen = set()
for line in path.read_text(encoding="utf-8").splitlines():
    stripped = line.strip()
    key = stripped[1:].strip() if stripped.startswith("#") else stripped
    replaced = False
    for name, value in wanted.items():
        if key.startswith(name + " ") or key.startswith(name + "="):
            lines.append(f"{name} = {value}")
            seen.add(name)
            replaced = True
            break
    if not replaced:
        lines.append(line)
if seen != set(wanted):
    lines.append("")
    for name, value in wanted.items():
        if name not in seen:
            lines.append(f"{name} = {value}")
path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
PY
fi
systemctl restart bluetooth.service

echo
echo "Optional Bluetooth packages are installed."
echo "The iPhone notification test is still off."
echo "Open Developer Settings on this display and turn it on there."
echo "The GameLine Pro service already runs as root, so it can use BlueZ."
echo "If you later run the app as a normal user, add that user to the bluetooth group."
