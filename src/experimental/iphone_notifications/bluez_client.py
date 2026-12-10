"""BlueZ peripheral that solicits the Apple Notification Center Service.

The iPhone is the central and the GATT server. This process is the
peripheral and the GATT client. Ordinary pairing does not reveal
notifications. The iPhone shows this device in Bluetooth settings
because the advertisement solicits ANCS. After the phone connects and
bonds, iOS publishes ANCS only if the user allows notification sharing.
The Pi then subscribes to Notification Source and Data Source.

Discoverable and pairable are turned on only for a pairing window.
A bonded phone can reconnect to a connectable advertisement that is
not generally discoverable. This module does not edit BlueZ's system
configuration and does not disconnect unrelated devices.
"""

from __future__ import annotations

import subprocess
import time

import dbus
import dbus.exceptions
import dbus.service
from gi.repository import GLib

ANCS_UUID = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
AMS_UUID = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
AMS_REMOTE_UUID = "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2"
AMS_UPDATE_UUID = "2f7cabce-808d-411f-9a0c-bb92ba96c102"
AMS_ATTRIBUTE_UUID = "c6b2f38c-23ab-46d8-a6ab-a3a870bbd5d7"
NOTIFICATION_SOURCE = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL_POINT = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SOURCE = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"
SERVICE_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"

ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
SERVICE = "org.bluez.GattService1"
CHARACTERISTIC = "org.bluez.GattCharacteristic1"
ADVERT_IFACE = "org.bluez.LEAdvertisement1"
AGENT_IFACE = "org.bluez.Agent1"
PROPERTIES = "org.freedesktop.DBus.Properties"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"

AD_PATH = "/org/gameline/iphone/advertisement0"
AGENT_PATH = "/org/gameline/iphone/agent0"
# Shown in the iPhone's Bluetooth list. "GameLine Pro" does not fit in the
# 31-byte packet next to the notification service, so the phone never lists it.
LOCAL_NAME = "GameLine"


def _unblock_bluetooth() -> None:
    """Clear a software radio block so BlueZ can power the adapter.

    A soft rfkill block leaves the controller present with PowerState
    off-blocked. Setting Adapter1.Powered fails until the block is lifted.
    """

    try:
        subprocess.run(
            ["rfkill", "unblock", "bluetooth"],
            check=False,
            capture_output=True,
            timeout=3,
        )
    except Exception:
        return


PAIRING_SECONDS = 120


class _Rejected(dbus.DBusException):
    _dbus_error_name = "org.bluez.Error.Rejected"


def _bytes(value) -> bytes:
    try:
        return bytes(int(part) & 0xFF for part in value)
    except Exception:
        return b""


def _text(error) -> str:
    message = " ".join(str(error or "").split())
    if len(message) > 160:
        message = message[:160]
    return message


def _auth_failure(error) -> bool:
    text = _text(error).lower()
    return any(token in text for token in (
        "auth",
        "not permitted",
        "encrypt",
        "insufficient",
    ))


def _bluez_version() -> str:
    try:
        completed = subprocess.run(
            ["bluetoothctl", "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except Exception:
        return ""
    text = (completed.stdout or completed.stderr or "").strip()
    if not text:
        return ""
    return text.splitlines()[0][:80]


def _empty_options():
    return dbus.Dictionary({}, signature="sv")


def _hci_status(output: str) -> int | None:
    """Return the HCI status byte from hcitool, or None if it was not printed."""

    for line in reversed(str(output or "").splitlines()):
        parts = line.strip().split()
        if len(parts) == 4 and all(len(part) == 2 for part in parts):
            try:
                return int(parts[-1], 16)
            except ValueError:
                continue
    return None


def advertising_packet(name: str = LOCAL_NAME, solicit: str = ANCS_UUID) -> bytes:
    """Build the packet the iPhone reads before it asks for a scan response.

    BlueZ puts the name only in the scan response, and this Pi's kernel then
    never loads the solicited service into the packet the phone scans.
    Flags, one 128-bit solicitation, and the name have to travel together.
    Two 128-bit solicits do not fit in a 31-byte legacy packet.
    """

    service = bytes.fromhex(str(solicit).replace("-", ""))[::-1]
    text = name.encode("ascii", "ignore")[:8]
    # 0x02 is general discoverable. Leaving classic discovery enabled is what
    # puts the board in the iPhone's Bluetooth list.
    packet = bytes([0x02, 0x01, 0x02, 0x11, 0x15]) + service + bytes([len(text) + 1, 0x09]) + text
    if len(packet) > 31:
        raise ValueError("Bluetooth advertisement is longer than 31 bytes")
    return packet


def scan_response_packet(solicit: str | None = None) -> bytes:
    """Optional second service solicitation. The name already rides in the primary packet."""

    if not solicit:
        text = LOCAL_NAME.encode("ascii", "ignore")[:8]
        packet = bytes([len(text) + 1, 0x09]) + text
    else:
        service = bytes.fromhex(str(solicit).replace("-", ""))[::-1]
        packet = bytes([0x11, 0x15]) + service
    if len(packet) > 31:
        raise ValueError("Bluetooth scan response is longer than 31 bytes")
    # The controller wants a full 31-byte payload. Zeros after the last
    # structure are padding, not another field.
    return packet + bytes(31 - len(packet))


def advertising_parameters(interval_min: int = 32, interval_max: int = 64) -> bytes:
    """Connectable undirected advertising on this adapter's public address.

    Intervals are in 0.625 ms slots. 32–64 is 20–40 ms, which is the window
    an iPhone actually scans. The controller rejects an enable at the 1.28 s
    default, so the fast interval is the one that turns the radio on.
    """

    return (
        int(interval_min).to_bytes(2, "little")
        + int(interval_max).to_bytes(2, "little")
        + bytes([0x00, 0x00, 0x00, 0, 0, 0, 0, 0, 0, 0x07, 0x00])
    )


class _Advertisement(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(bus, AD_PATH)
        self.discoverable = None
        self.solicit = ANCS_UUID

    def _properties(self):
        props = {
            "Type": dbus.String("peripheral"),
            "LocalName": dbus.String(LOCAL_NAME),
            "SolicitUUIDs": dbus.Array([self.solicit or ANCS_UUID], signature="s"),
            # 20–40 ms is the range an iPhone actually scans during discovery.
            "MinInterval": dbus.UInt32(20),
            "MaxInterval": dbus.UInt32(40),
        }
        if self.discoverable is not None:
            props["Discoverable"] = dbus.Boolean(bool(self.discoverable))
        return props

    @dbus.service.method(PROPERTIES, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != ADVERT_IFACE:
            return dbus.Dictionary({}, signature="sv")
        return dbus.Dictionary(self._properties(), signature="sv")

    @dbus.service.method(PROPERTIES, in_signature="ss", out_signature="v")
    def Get(self, interface, prop):
        return self._properties()[prop]

    @dbus.service.method(ADVERT_IFACE, in_signature="", out_signature="")
    def Release(self):
        return


class _Agent(dbus.service.Object):
    """Just Works agent. The iPhone still asks the user to confirm."""

    def __init__(self, bus):
        super().__init__(bus, AGENT_PATH)

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Release(self):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        raise _Rejected("This display has no keyboard")

    @dbus.service.method(AGENT_IFACE, in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        raise _Rejected("This display has no keyboard")

    @dbus.service.method(AGENT_IFACE, in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Cancel(self):
        return


class Session:
    def __init__(self, bus, controller, stop_event):
        self.bus = bus
        self.controller = controller
        self.stop_event = stop_event
        self.loop = None
        self.adapter = ""
        self.adapter_props = None
        self.advert = None
        self.agent = None
        self._advert_on = False
        self._agent_on = False
        self._advert_retried = False
        self._discoverable_advert = False
        self._pairing = False
        self._pair_deadline = 0.0
        self._phone = ""
        self._ancs_service = ""
        self._ancs_announced = False
        self._candidate = ""
        self._baseline: set[str] = set()
        self._devices: dict[str, dict] = {}
        self._control = ""
        self._notification = ""
        self._data = ""
        self._notified: set[str] = set()
        self._pair_sent = False
        self._expect_down = False
        self._ticks = 0
        self._closed = False
        self._alias = None
        self._alias_changed = False
        self._powered_changed = False
        self._powered_was = None
        self._discoverable_was = None
        self._pairable_was = None
        self._ams_service = ""
        self._ams_update = ""
        self._ams_attribute = ""
        self._ams_remote = ""
        self._ams_update_on = False
        self._ams_attribute_on = False
        self._ams_subscribed = False
        self._ams_out: list[tuple[str, bytes]] = []
        self._ams_inflight = False
        self._ams_live_at = 0.0
        self._ams_asked_at = 0.0
        self._gatt_busy = False
        self._gatt_gen = 0
        self._gatt_since = 0.0
        self._gatt_path = ""
        self._gatt_wait: list = []
        self._gatt_pending: set[str] = set()
        self._gatt_live = False
        self._gatt_failed = False
        self._drop_when_advertised = False
        self._silenced = False
        self._stale_since = 0.0
        self._refresh_count = 0
        self._refreshing = False
        self._prompt_until = 0.0
        self._revive_tries = 0
        self._restored_link = False

    def run(self) -> None:
        self.advert = _Advertisement(self.bus)
        self.agent = _Agent(self.bus)
        self.bus.add_signal_receiver(
            self._interfaces_added,
            signal_name="InterfacesAdded",
            dbus_interface=OBJECT_MANAGER,
            bus_name="org.bluez",
        )
        self.bus.add_signal_receiver(
            self._properties_changed,
            signal_name="PropertiesChanged",
            dbus_interface=PROPERTIES,
            bus_name="org.bluez",
            path_keyword="path",
        )
        self.bus.add_signal_receiver(
            self._name_owner,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
        )
        self.loop = GLib.MainLoop()
        GLib.idle_add(self._startup)
        GLib.timeout_add(250, self._tick)
        self.loop.run()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._drop_advertisement()
        except Exception:
            pass
        try:
            self._drop_agent()
        except Exception:
            pass
        self._restore_adapter()
        for method, kwargs in (
            (self._interfaces_added, {"signal_name": "InterfacesAdded"}),
            (self._properties_changed, {"signal_name": "PropertiesChanged"}),
            (self._name_owner, {"signal_name": "NameOwnerChanged"}),
        ):
            try:
                self.bus.remove_signal_receiver(method, **kwargs)
            except Exception:
                pass
        for obj in (self.advert, self.agent):
            try:
                if obj is not None:
                    obj.remove_from_connection()
            except Exception:
                pass

    def _startup(self):
        try:
            self._find_adapter()
            self._register_agent()
            if not self.controller.link_wanted():
                return False
            if self.controller.paired_address:
                # The iPhone is the central. It reconnects to a bonded,
                # connectable advertisement on its own. Deleting the bond
                # here is what made the Bluetooth screen ask every boot.
                # A link that was already up when this process started is
                # not usable: BlueZ still says Connected, but writes return
                # "Not connected" and music notifications never arm.
                self._keep_reconnectable()
                if self._phone or self._restored_link:
                    self._restored_link = False
                    print("iPhone notifications: refreshing the saved iPhone link")
                    self._disconnect_phone(expected=True)
                else:
                    self._advertise(False)
                    print("iPhone notifications: waiting for the saved iPhone")
            else:
                self._prompt_until = time.monotonic() + 600
                self.controller.start_pairing()
        except Exception as error:
            self.controller.note_error(
                f"Bluetooth setup failed ({type(error).__name__})",
                log=True,
            )
        return False

    def _tick(self):
        if self.stop_event.is_set() or self._closed:
            self.shutdown()
            if self.loop is not None:
                self.loop.quit()
            return False
        try:
            self._drain()
            now = time.monotonic()
            if self._gatt_busy and now - self._gatt_since > 8:
                self._gatt_pending.discard(self._gatt_path)
                self._notified.discard(self._gatt_path)
                self._ams_inflight = False
                self._gatt_gen += 1
                self._gatt_busy = False
                self._gatt_path = ""
                self._gatt_pump()
            if self._pairing and now >= self._pair_deadline:
                self._end_pairing(reopen=True)
            self.controller.poll_protocol(now)
            self._pump()
            self._ams_pump()
            self._ticks += 1
            if self._features_ready():
                self._stale_since = 0.0
                self._revive_tries = 0
            if self._ticks % 12 == 0:
                self._refresh_adapter()
                self._revive_dead_link(now)
                if self.controller.paired_address and not self._pairing:
                    self._keep_reconnectable()
                if self._advert_on and not self._phone:
                    self._publish_advertising_packet(restart=False)
                if not self._phone and self.controller.paired_address and not self._pairing:
                    self._adopt_bonded()
                if self._phone and not self._features_ready():
                    self._inspect(self._phone)
                if self._music_enabled() and self._ams_update_on and not self._ams_subscribed:
                    self._queue_ams_subscriptions()
                elif (
                    self._music_enabled()
                    and self._ams_update_on
                    and self._ams_subscribed
                    and self._ams_live_at <= 0
                    and self._ams_asked_at
                    and now - self._ams_asked_at > 15
                ):
                    self._ams_subscribed = False
                    self._ams_out.clear()
                    self._queue_ams_subscriptions()
                if (
                    self.controller.paired_address
                    and not self._pairing
                    and not self._advert_on
                    and not self._phone
                ):
                    self._advertise(False)
            if (
                self.controller.retry_due(now)
                and self.controller.paired_address
                and not self._advert_on
            ):
                self._advertise(False)
        except Exception as error:
            self.controller.note_error(f"Bluetooth worker error ({type(error).__name__})")
        return True

    def _drain(self) -> None:
        while True:
            command = self.controller.pop_command()
            if not command:
                return
            kind = command[0]
            if kind == "stop":
                self.stop_event.set()
            elif kind == "pairing_start":
                self._begin_pairing()
            elif kind == "pairing_stop":
                self._end_pairing()
            elif kind == "disconnect":
                self._disconnect_phone(expected=True)
            elif kind == "forget":
                address = command[1] if len(command) > 1 else ""
                self._forget(str(address or ""))
            elif kind == "reconnect":
                self._reconnect()
            elif kind == "refresh_advert":
                reconnect = bool(command[1]) if len(command) > 1 else False
                if self._phone and self._gatt_live and not self._pairing:
                    pass
                elif self._advert_on:
                    self._publish_advertising_packet()
                elif self.controller.paired_address or self.controller.link_wanted():
                    self._keep_reconnectable()
                    self._advertise(False)
                if reconnect and self._phone:
                    self._disconnect_phone(expected=True)

    def _managed(self):
        manager = dbus.Interface(
            self.bus.get_object("org.bluez", "/"),
            OBJECT_MANAGER,
        )
        return manager.GetManagedObjects()

    def _find_adapter(self) -> None:
        objects = self._managed()
        chosen = ""
        for path, ifaces in objects.items():
            if ADAPTER not in ifaces:
                continue
            if str(path).endswith("/hci0"):
                chosen = str(path)
                break
            if not chosen:
                chosen = str(path)
        self.adapter = chosen
        self._baseline.clear()
        self._devices.clear()
        if not chosen:
            self.controller.update_radio(
                adapter_present=False,
                adapter_powered=False,
                bluez_version=_bluez_version(),
                bluez_available=True,
            )
            self.controller.note_error("Bluetooth adapter not found")
            return
        self.adapter_props = dbus.Interface(
            self.bus.get_object("org.bluez", chosen),
            PROPERTIES,
        )
        powered = self._ensure_powered()
        self.controller.update_radio(
            adapter_present=True,
            adapter_powered=powered,
            bluez_version=_bluez_version(),
            bluez_available=True,
        )
        if self.controller.last_error == "Bluetooth adapter not found":
            self.controller.note_error("")
        for path, ifaces in objects.items():
            device = ifaces.get(DEVICE)
            if not device or str(device.get("Adapter") or "") != chosen:
                continue
            self._devices[str(path)] = device
            if bool(device.get("Connected")):
                self._baseline.add(str(path))
                if self._address_matches(device):
                    # Remember it, but do not subscribe yet. This ACL was
                    # restored by BlueZ and its ATT bearer is stale.
                    self._phone = str(path)
                    self._restored_link = True
                    self._gatt_live = False
                    self._notified.clear()

    def _refresh_adapter(self) -> None:
        if not self.adapter or self.adapter_props is None:
            self._find_adapter()
            return
        try:
            powered = self._ensure_powered()
        except Exception:
            self.adapter = ""
            self.controller.update_radio(adapter_present=False, adapter_powered=False)
            self.controller.note_error("Bluetooth adapter disappeared")
            return
        self.controller.update_radio(adapter_present=True, adapter_powered=powered)

    def _ensure_powered(self) -> bool:
        """Turn the adapter on, clearing an rfkill block when that is why it is off."""

        if self.adapter_props is None:
            return False
        try:
            powered = bool(self.adapter_props.Get(ADAPTER, "Powered"))
        except Exception:
            raise
        if self._powered_was is None:
            self._powered_was = powered
        if powered:
            return True
        _unblock_bluetooth()
        try:
            self.adapter_props.Set(ADAPTER, "Powered", dbus.Boolean(True))
            self._powered_changed = True
        except Exception as error:
            self.controller.note_error(
                f"Could not power the Bluetooth adapter ({_text(error)})"
            )
            return False
        for _ in range(6):
            try:
                powered = bool(self.adapter_props.Get(ADAPTER, "Powered"))
            except Exception:
                powered = False
            if powered:
                if str(self.controller.last_error).startswith("Could not power"):
                    self.controller.note_error("")
                return True
            time.sleep(0.2)
        state = ""
        try:
            state = str(self.adapter_props.Get(ADAPTER, "PowerState"))
        except Exception:
            state = ""
        if "block" in state.lower():
            self.controller.note_error(
                "Bluetooth adapter is blocked by rfkill and could not be turned on."
            )
        else:
            self.controller.note_error("Bluetooth adapter stayed off")
        return False

    def _register_agent(self) -> None:
        if self._agent_on:
            return
        manager = dbus.Interface(
            self.bus.get_object("org.bluez", "/org/bluez"),
            "org.bluez.AgentManager1",
        )
        manager.RegisterAgent(AGENT_PATH, "NoInputNoOutput", **{
            "reply_handler": self._agent_ok,
            "error_handler": self._agent_err,
            "timeout": 10,
        })

    def _agent_ok(self):
        self._agent_on = True
        try:
            manager = dbus.Interface(
                self.bus.get_object("org.bluez", "/org/bluez"),
                "org.bluez.AgentManager1",
            )
            manager.RequestDefaultAgent(AGENT_PATH, timeout=5)
        except Exception as error:
            self.controller.note_error(f"Bluetooth agent was not selected ({_text(error)})")
        if self._pairing and not self._advert_on:
            self._advertise(True)

    def _agent_err(self, error):
        text = _text(error).lower()
        if "already exists" in text:
            self._agent_on = True
            return
        self.controller.note_error(f"Bluetooth pairing agent failed ({_text(error)})")

    def _drop_agent(self) -> None:
        if not self._agent_on:
            return
        manager = dbus.Interface(
            self.bus.get_object("org.bluez", "/org/bluez"),
            "org.bluez.AgentManager1",
        )
        manager.UnregisterAgent(AGENT_PATH, timeout=5)
        self._agent_on = False

    def _advertise(self, discoverable: bool) -> None:
        # Re-registering the advert while the iPhone is attached makes it
        # keep the radio link and stop sending notifications and songs.
        if self._phone and not self._pairing:
            return
        if not self.adapter:
            self._find_adapter()
        if not self.adapter:
            return
        self._remember_adapter_flags()
        self._use_alias()
        self._discoverable_advert = bool(discoverable)
        self.advert.discoverable = bool(discoverable)
        primary, _scan = self._solicit_plan()
        self.advert.solicit = primary
        self._advert_retried = False
        self._send_advertisement()

    def _send_advertisement(self) -> None:
        manager = dbus.Interface(
            self.bus.get_object("org.bluez", self.adapter),
            "org.bluez.LEAdvertisingManager1",
        )
        if self._advert_on:
            try:
                manager.UnregisterAdvertisement(AD_PATH, timeout=5)
            except Exception:
                pass
            self._advert_on = False
        manager.RegisterAdvertisement(AD_PATH, _empty_options(), **{
            "reply_handler": self._advert_ok,
            "error_handler": self._advert_err,
            "timeout": 15,
        })

    def _advert_ok(self):
        self._advert_on = True
        if self.controller.last_error.startswith("Bluetooth advertising failed"):
            self.controller.note_error("")
        self._publish_advertising_packet(restart=True)
        print("iPhone notifications: advertising as GameLine")

    def _music_enabled(self) -> bool:
        try:
            from experimental.music.service import controller as music
        except Exception:
            return False
        return bool(music.settings.enabled)

    def _solicit_plan(self) -> tuple[str, str | None]:
        """One 128-bit solicit fits with the name. The other goes in the scan response.

        Apple accepts a service solicitation in the scan response. This adapter's
        longest legacy packet is 31 bytes, so notifications stay in the packet
        the phone scans first and Now Playing rides in the scan response.
        Turning Now Playing on drops the link once so the iPhone reads that packet.
        """

        notes = bool(self.controller.enabled)
        music = self._music_enabled()
        if music and not notes:
            return AMS_UUID, None
        if music and notes:
            return ANCS_UUID, AMS_UUID
        return ANCS_UUID, None

    def _publish_advertising_packet(self, restart: bool = False) -> None:
        if self._phone and not self._pairing:
            return
        primary, scan = self._solicit_plan()
        if self.advert is not None:
            self.advert.solicit = primary
        packet = advertising_packet(solicit=primary)
        scan_packet = scan_response_packet(scan)
        # Turning advertising off every few seconds makes the iPhone miss
        # the board. Only the first enable, or a failed one, restarts it.
        if restart and not self._phone:
            self._hci("0x000A", b"\x00", report=False, prefix_length=False)
            self._hci("0x0006", advertising_parameters(), report=False, prefix_length=False)
        if not self._hci("0x0008", packet, report=False):
            return
        self._hci("0x0009", scan_packet, report=False)
        if not restart:
            return
        if self._hci("0x000A", b"\x01", report=False, prefix_length=False) or self._phone:
            return
        # 20 ms was rejected. 100 ms is the interval this controller will enable.
        self._hci("0x000A", b"\x00", report=False, prefix_length=False)
        self._hci("0x0006", advertising_parameters(0xA0, 0xC0), report=False, prefix_length=False)
        self._hci("0x0008", packet, report=False)
        self._hci("0x0009", scan_packet, report=False)
        self._hci("0x000A", b"\x01", report=False, prefix_length=False)

    def _hci(self, opcode: str, packet: bytes, report: bool = True, prefix_length: bool = True) -> bool:
        device = "hci0"
        if self.adapter:
            candidate = self.adapter.rsplit("/", 1)[-1]
            if candidate.startswith("hci"):
                device = candidate
        command = ["hcitool", "-i", device, "cmd", "0x08", opcode]
        if prefix_length:
            command.append(f"{len(packet):02x}")
        command.extend(f"{byte:02x}" for byte in packet)
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except Exception as error:
            if report:
                self.controller.note_error(
                    f"Could not make the board visible to the iPhone ({type(error).__name__})"
                )
            return False
        if completed.returncode != 0 or _hci_status(completed.stdout) not in (None, 0):
            if report:
                self.controller.note_error("Could not make the board visible to the iPhone.")
            return False
        if self.controller.last_error.startswith("Could not make the board visible"):
            self.controller.note_error("")
        return True

    def _advert_err(self, error):
        text = _text(error)
        if not self._advert_retried and self.advert is not None and self.advert.discoverable is not None:
            self._advert_retried = True
            self.advert.discoverable = None
            try:
                self._send_advertisement()
            except Exception as retry_error:
                self.controller.note_error(f"Bluetooth advertising failed ({_text(retry_error)})")
            return
        lowered = text.lower()
        if "already exists" in lowered:
            self._advert_on = True
            self._publish_advertising_packet()
            return
        self.controller.note_error(f"Bluetooth advertising failed ({text})")

    def _drop_advertisement(self) -> None:
        if not self.adapter:
            self._advert_on = False
            return
        manager = dbus.Interface(
            self.bus.get_object("org.bluez", self.adapter),
            "org.bluez.LEAdvertisingManager1",
        )
        try:
            manager.UnregisterAdvertisement(AD_PATH, timeout=5)
        except Exception:
            pass
        self._advert_on = False

    def _remember_adapter_flags(self) -> None:
        if self.adapter_props is None:
            return
        if self._discoverable_was is None:
            try:
                self._discoverable_was = bool(self.adapter_props.Get(ADAPTER, "Discoverable"))
            except Exception:
                self._discoverable_was = False
        if self._pairable_was is None:
            try:
                self._pairable_was = bool(self.adapter_props.Get(ADAPTER, "Pairable"))
            except Exception:
                self._pairable_was = False

    def _use_alias(self) -> None:
        if self.adapter_props is None or self._alias_changed:
            return
        try:
            self._alias = str(self.adapter_props.Get(ADAPTER, "Alias"))
            self.adapter_props.Set(ADAPTER, "Alias", dbus.String(LOCAL_NAME))
            self._alias_changed = True
        except Exception as error:
            self.controller.note_error(f"Could not name the Bluetooth adapter ({_text(error)})")

    def _restore_adapter(self) -> None:
        if self.adapter_props is None:
            return
        try:
            if self._discoverable_was is not None:
                self.adapter_props.Set(ADAPTER, "Discoverable", dbus.Boolean(self._discoverable_was))
            if self._pairable_was is not None:
                self.adapter_props.Set(ADAPTER, "Pairable", dbus.Boolean(self._pairable_was))
            if self._alias_changed and self._alias is not None:
                self.adapter_props.Set(ADAPTER, "Alias", dbus.String(self._alias))
            # Leave the radio on. Powering it off during a restart makes
            # the iPhone drop and wait through a full reconnect.
        except Exception:
            pass

    def _begin_pairing(self) -> None:
        if not self.adapter:
            self._find_adapter()
        if not self.adapter or self.adapter_props is None:
            self.controller.update_radio(pairing=False)
            return
        self._pairing = True
        self._pair_deadline = time.monotonic() + PAIRING_SECONDS
        if self._prompt_until <= 0:
            self._prompt_until = self._pair_deadline
        self._candidate = ""
        self._pair_sent = False
        self._drop_stale_bond()
        try:
            # The iPhone's Bluetooth list only shows this board while the
            # adapter is discoverable. Leave classic inquiry off after the
            # pairing window; _end_pairing turns it off again.
            self.adapter_props.Set(ADAPTER, "DiscoverableTimeout", dbus.UInt32(PAIRING_SECONDS))
            self.adapter_props.Set(ADAPTER, "PairableTimeout", dbus.UInt32(PAIRING_SECONDS))
            self.adapter_props.Set(ADAPTER, "Pairable", dbus.Boolean(True))
            self.adapter_props.Set(ADAPTER, "Discoverable", dbus.Boolean(True))
        except Exception as error:
            self.controller.note_error(f"Could not open Bluetooth pairing ({_text(error)})")
        if self._agent_on:
            self._advertise(True)
        else:
            self._register_agent()
        self.controller.pairing_deadline = self._pair_deadline
        self.controller.update_radio(pairing=True)
        print("iPhone notifications: pairing window open")

    def _end_pairing(self, reopen: bool = False) -> None:
        self._pairing = False
        self.controller.update_radio(pairing=False)
        if (
            reopen
            and not self.controller.paired_address
            and self.controller.link_wanted()
            and not self._closed
            and time.monotonic() < self._prompt_until
        ):
            self._begin_pairing()
            return
        self._prompt_until = 0.0
        if self.adapter_props is not None:
            try:
                self.adapter_props.Set(ADAPTER, "Discoverable", dbus.Boolean(False))
                if not self.controller.paired_address:
                    pairable = self._pairable_was if self._pairable_was is not None else False
                    self.adapter_props.Set(ADAPTER, "Pairable", dbus.Boolean(bool(pairable)))
            except Exception:
                pass
        if self.controller.paired_address:
            self._keep_reconnectable()
            self._advertise(False)
        else:
            try:
                self._drop_advertisement()
            except Exception:
                pass
        print("iPhone notifications: pairing window closed")

    def _keep_reconnectable(self) -> None:
        """Stay visible until the saved iPhone is back, then hide again.

        A bonded iPhone reconnects when it can see GameLine. Turning
        discovery off while it is away is what left the radio link up
        with notifications and music dead, or kept the phone from
        returning after that stale link was dropped.
        """

        if self.adapter_props is None:
            return
        waiting = bool(self.controller.paired_address) and not self._phone and not self._pairing
        try:
            self.adapter_props.Set(ADAPTER, "Pairable", dbus.Boolean(True))
            self.adapter_props.Set(ADAPTER, "PairableTimeout", dbus.UInt32(0))
            if waiting:
                self.adapter_props.Set(ADAPTER, "DiscoverableTimeout", dbus.UInt32(0))
            self.adapter_props.Set(ADAPTER, "Discoverable", dbus.Boolean(waiting))
        except Exception:
            pass

    def _reconnect(self) -> None:
        self.controller.note_error("")
        self._revive_tries = 0
        self._stale_since = 0.0
        if self.controller.paired_address:
            self._keep_reconnectable()
            if self._phone:
                self._disconnect_phone(expected=True)
            self._advertise(False)
            return
        self._prompt_until = time.monotonic() + 600
        self._begin_pairing()

    def _bond_needs_refresh(self) -> bool:
        """True when the phone is up but neither feature is receiving.

        A working notification link is left alone when only Now Playing
        is still catching up. That channel retries on its own.
        """

        if not self._phone or self._pairing or self._refreshing:
            return False
        if not self.controller.paired_address:
            return False
        if self._gatt_failed:
            return True
        notes = bool(self.controller.enabled)
        music = self._music_enabled()
        if notes and self._ready():
            return False
        if notes and not self._ready():
            return True
        return bool(music and not self._ams_ready())

    def _revive_dead_link(self, now: float) -> None:
        """Drop a stuck radio link without deleting the bond.

        iOS reconnects to the same advertisement and keeps the
        notification permission. Three tries, then we wait.
        """

        if not self._bond_needs_refresh():
            self._stale_since = 0.0
            return
        if self._stale_since <= 0:
            self._stale_since = now
            return
        if now - self._stale_since < 5 or self._revive_tries >= 3:
            return
        self._revive_tries += 1
        self._stale_since = 0.0
        print("iPhone notifications: refreshing the saved iPhone link")
        self._disconnect_phone(expected=True)

    def _forget(self, address: str) -> None:
        self._expect_down = True
        path = self._phone or self._candidate
        if not path and address and self.adapter:
            path = self.adapter + "/dev_" + address.replace(":", "_")
        self._pairing = False
        self.controller.update_radio(pairing=False)
        try:
            self._drop_advertisement()
        except Exception:
            pass
        if path and self.adapter_props is not None:
            try:
                adapter = dbus.Interface(
                    self.bus.get_object("org.bluez", self.adapter),
                    ADAPTER,
                )
                adapter.RemoveDevice(dbus.ObjectPath(path), timeout=10)
            except Exception as error:
                lowered = _text(error).lower()
                if "does not exist" not in lowered:
                    self.controller.note_error(f"Could not forget the iPhone ({_text(error)})")
        self._phone = ""
        self._ancs_service = ""
        self._ancs_announced = False
        self._candidate = ""
        self._control = ""
        self._notification = ""
        self._data = ""
        self._notified.clear()
        self._reset_ams()
        self.controller.mark_down(time.monotonic(), expected=True)

    def _disconnect_phone(self, expected: bool) -> None:
        path = self._phone or self._candidate
        if not path:
            self._refreshing = False
            return
        self._expect_down = expected
        try:
            device = dbus.Interface(self.bus.get_object("org.bluez", path), DEVICE)
            device.Disconnect(**{
                "reply_handler": self._disconnect_finished,
                "error_handler": self._disconnect_finished,
                "timeout": 10,
            })
        except Exception as error:
            self._refreshing = False
            self.controller.note_error(f"Disconnect failed ({_text(error)})")

    def _disconnect_finished(self, error=None) -> None:
        refreshing = self._refreshing
        self._refreshing = False
        if error is not None and not refreshing:
            self.controller.note_error(f"Disconnect failed ({_text(error)})")

    def _address_matches(self, props) -> bool:
        bonded = str(self.controller.paired_address or "").upper()
        address = str(props.get("Address") or "").upper()
        return bool(bonded and address and address == bonded)

    def _consider(self, path: str, props, changed=None) -> None:
        path = str(path)
        connected = bool(props.get("Connected"))
        if not connected:
            if path == self._phone:
                expected = self._expect_down
                self._expect_down = False
                self._phone = ""
                self._ancs_service = ""
                self._ancs_announced = False
                self._control = ""
                self._notification = ""
                self._data = ""
                self._notified.clear()
                self._silenced = False
                self._reset_ams()
                self._pair_sent = False
                self._refreshing = False
                self._stale_since = 0.0
                self.controller.mark_down(time.monotonic(), expected=expected)
                if (
                    self.controller.paired_address
                    and not self._pairing
                    and not self._advert_on
                ):
                    self._keep_reconnectable()
                    self._advertise(False)
            return
        bonded = str(self.controller.paired_address or "")
        if self._address_matches(props):
            self._phone = path
        elif self._pairing and not bonded and not self._candidate and path not in self._baseline:
            self._candidate = path
            self._phone = path
        elif self._pairing and self._candidate and path == self._candidate:
            self._phone = path
        elif self._pairing and not bonded and path not in self._baseline and path != self._candidate:
            self._disconnect_path(path)
            return
        else:
            return
        if bool(props.get("Paired")) and path == self._phone:
            self._trust(path)
            self._remember(props)
        self.controller.update_radio(adapter_present=True, adapter_powered=True)
        # The iPhone is the central, so it starts pairing. Calling Pair()
        # at the same time makes iOS report "Pairing Unsuccessful".
        watch = {"Connected", "ServicesResolved", "Paired", "UUIDs"}
        if changed is not None and not watch.intersection(changed):
            return
        if path == self._phone and not self._silenced:
            # BlueZ keeps Notifying set after the radio link is gone. Clear
            # that cache once per connection. Do not do it again later, and
            # do not disconnect: a clean disconnect makes the iPhone stop
            # coming back.
            self._silenced = True
            self._notified.clear()
            self._gatt_live = False
            self._gatt_failed = False
            self._silence_cached_notify(path)
        if bool(props.get("ServicesResolved")) or bool(props.get("Paired")):
            self._inspect(path)

    def _remember(self, props) -> None:
        address = str(props.get("Address") or "")
        name = str(props.get("Alias") or props.get("Name") or "")
        if not address:
            return
        if address.upper() == str(self.controller.paired_address or "").upper() and (
            not name or name == self.controller.paired_name
        ):
            return
        self.controller.remember_bond(address, name)
        print("iPhone notifications: iPhone paired")

    def _drop_stale_bond(self) -> None:
        """Remove this feature's saved phone so a new pair is not rejected."""

        address = str(self.controller.paired_address or "").upper()
        path = self._phone or self._candidate
        if not path and address and self.adapter:
            path = self.adapter + "/dev_" + address.replace(":", "_")
        if path and self.adapter:
            try:
                dbus.Interface(
                    self.bus.get_object("org.bluez", self.adapter),
                    ADAPTER,
                ).RemoveDevice(dbus.ObjectPath(path), timeout=8)
                print("iPhone notifications: cleared previous bond before pairing")
            except Exception as error:
                lowered = _text(error).lower()
                if "does not exist" not in lowered:
                    self.controller.note_error(f"Could not clear the previous iPhone ({_text(error)})")
        if path:
            self._baseline.discard(path)
        self._phone = ""
        self._ancs_service = ""
        self._ancs_announced = False
        self._candidate = ""
        self._control = ""
        self._notification = ""
        self._data = ""
        self._notified.clear()
        self._reset_ams()
        if address:
            self.controller.remember_bond("", "")
            self.controller.mark_down(time.monotonic(), expected=True)

    def _trust(self, path: str) -> None:
        try:
            dbus.Interface(
                self.bus.get_object("org.bluez", path),
                PROPERTIES,
            ).Set(DEVICE, "Trusted", dbus.Boolean(True))
        except Exception:
            pass

    def _pair(self, path: str) -> None:
        try:
            device = dbus.Interface(self.bus.get_object("org.bluez", path), DEVICE)
            device.Pair(**{
                "reply_handler": lambda: self._paired(path),
                "error_handler": self._pair_failed,
                "timeout": 60,
            })
        except Exception as error:
            self.controller.note_error(f"Pairing did not start ({_text(error)})")

    def _paired(self, path: str) -> None:
        props = self._devices.get(path, {})
        props = dict(props)
        props["Paired"] = True
        self._devices[path] = props
        self._trust(path)
        self._remember(self._devices.get(path, {}))
        self._inspect(path)

    def _pair_failed(self, error) -> None:
        text = _text(error).lower()
        if "already exists" in text or "in progress" in text:
            return
        self.controller.note_error(
            "The iPhone rejected pairing. Forget GameLine in the iPhone's "
            "Bluetooth settings, then tap Connect iPhone and try again."
        )

    def _disconnect_path(self, path: str) -> None:
        try:
            dbus.Interface(
                self.bus.get_object("org.bluez", path),
                DEVICE,
            ).Disconnect(timeout=8)
        except Exception:
            pass

    def _inspect(self, device_path: str) -> None:
        try:
            objects = self._managed()
        except Exception as error:
            self.controller.note_error(f"Bluetooth service lookup failed ({_text(error)})")
            return
        ancs = ""
        ams = ""
        changed = ""
        control = ""
        notification = ""
        data = ""
        for path, ifaces in objects.items():
            service = ifaces.get(SERVICE)
            if service and str(service.get("Device") or "") == device_path:
                uuid = str(service.get("UUID") or "").lower()
                if uuid == ANCS_UUID:
                    ancs = str(path)
                elif uuid == AMS_UUID:
                    ams = str(path)
            char = ifaces.get(CHARACTERISTIC)
            if not char:
                continue
            uuid = str(char.get("UUID") or "").lower()
            service_path = str(char.get("Service") or "")
            if uuid == SERVICE_CHANGED and str(path).startswith(device_path):
                changed = str(path)
            if ancs and service_path == ancs:
                if uuid == NOTIFICATION_SOURCE:
                    notification = str(path)
                elif uuid == DATA_SOURCE:
                    data = str(path)
                elif uuid == CONTROL_POINT:
                    control = str(path)
        # The characteristic walk above can miss ANCS chars when the
        # service path is learned in the same pass. Walk once more.
        if ancs and not (notification and data and control):
            for path, ifaces in objects.items():
                char = ifaces.get(CHARACTERISTIC)
                if not char or str(char.get("Service") or "") != ancs:
                    continue
                uuid = str(char.get("UUID") or "").lower()
                if uuid == NOTIFICATION_SOURCE:
                    notification = str(path)
                elif uuid == DATA_SOURCE:
                    data = str(path)
                elif uuid == CONTROL_POINT:
                    control = str(path)
        ams_update, ams_attribute, ams_remote = self._ams_characteristics(objects, ams)
        self._ancs_service = ancs
        self._control = control
        self._notification = notification
        self._data = data
        if self.controller.enabled:
            if data:
                self._notify(data, "data")
            if notification:
                self._notify(notification, "notification")
            self.controller.mark_services(
                bool(ancs),
                bool(notification and data and self._ready()),
            )
            if ancs and not self._ancs_announced:
                self._ancs_announced = True
                print("iPhone notifications: ANCS service found")
            elif self._phone and not ancs:
                self.controller.mark_authorization("pending")
        if changed:
            self._notify(changed, "changed")
        if self._music_enabled():
            self._arm_ams(ams, ams_update, ams_attribute, ams_remote)
        else:
            self._stop_ams()

    def _ams_characteristics(self, objects, ams: str) -> tuple[str, str, str]:
        update = attribute = remote = ""
        if not ams:
            return update, attribute, remote
        for path, ifaces in objects.items():
            char = ifaces.get(CHARACTERISTIC)
            if not char or str(char.get("Service") or "") != ams:
                continue
            uuid = str(char.get("UUID") or "").lower()
            if uuid == AMS_UPDATE_UUID:
                update = str(path)
            elif uuid == AMS_ATTRIBUTE_UUID:
                attribute = str(path)
            elif uuid == AMS_REMOTE_UUID:
                remote = str(path)
        return update, attribute, remote

    def _arm_ams(self, service: str, update: str, attribute: str, remote: str) -> None:
        self._ams_service = service
        self._ams_update = update
        self._ams_attribute = attribute
        self._ams_remote = remote
        try:
            from experimental.music.service import note_bluetooth

            note_bluetooth(
                connected=True,
                ams_discovered=bool(service),
                ams_remote=bool(remote),
            )
        except Exception:
            pass
        if service and not self._ams_announced():
            self._ams_printed = True
            print("iPhone music: AMS service found")
        if update:
            self._notify(update, "ams-update")
        if attribute and self._supports_notify(attribute):
            self._notify(attribute, "ams-attribute")
        elif attribute:
            try:
                from experimental.music.service import note_bluetooth

                note_bluetooth(ams_attribute=True)
            except Exception:
                pass

    def _ams_announced(self) -> bool:
        return bool(getattr(self, "_ams_printed", False))

    def _stop_ams(self) -> None:
        if not (self._ams_update_on or self._ams_attribute_on or self._ams_out or self._ams_subscribed):
            return
        for path in (self._ams_update, self._ams_attribute):
            if not path:
                continue
            try:
                dbus.Interface(
                    self.bus.get_object("org.bluez", path),
                    CHARACTERISTIC,
                ).StopNotify(timeout=5)
            except Exception:
                pass
            self._notified.discard(path)
        self._ams_update_on = False
        self._ams_attribute_on = False
        self._ams_subscribed = False
        self._ams_out.clear()
        self._ams_inflight = False
        self._ams_live_at = 0.0
        self._ams_asked_at = 0.0
        try:
            from experimental.music.service import note_bluetooth

            note_bluetooth(ams_update=False, ams_attribute=False)
        except Exception:
            pass

    def _reset_ams(self) -> None:
        self._ams_service = ""
        self._ams_update = ""
        self._ams_attribute = ""
        self._ams_remote = ""
        self._ams_update_on = False
        self._ams_attribute_on = False
        self._ams_subscribed = False
        self._ams_out.clear()
        self._ams_inflight = False
        self._ams_live_at = 0.0
        self._ams_asked_at = 0.0
        self._gatt_reset()

    def _gatt_reset(self) -> None:
        self._gatt_gen += 1
        self._gatt_busy = False
        self._gatt_since = 0.0
        self._gatt_path = ""
        self._gatt_wait.clear()
        self._gatt_pending.clear()
        self._gatt_live = False
        self._gatt_failed = False
        self._drop_when_advertised = False

    def _gatt_run(self, starter) -> None:
        self._gatt_wait.append(starter)
        self._gatt_pump()

    def _gatt_pump(self) -> None:
        if self._gatt_busy or not self._gatt_wait:
            return
        self._gatt_busy = True
        self._gatt_gen += 1
        gen = self._gatt_gen
        self._gatt_since = time.monotonic()
        starter = self._gatt_wait.pop(0)
        try:
            starter(gen)
        except Exception:
            self._gatt_finish(gen)

    def _gatt_finish(self, gen: int) -> None:
        if gen != self._gatt_gen:
            return
        self._gatt_busy = False
        self._gatt_path = ""
        self._gatt_pump()

    def _ready(self) -> bool:
        return bool(
            self.controller.notification_source and self.controller.data_source
        )

    def _notify(self, path: str, kind: str) -> None:
        if not path or path in self._notified or path in self._gatt_pending:
            return
        self._gatt_pending.add(path)
        self._gatt_run(lambda gen, path=path, kind=kind: self._begin_notify(gen, path, kind))

    def _begin_notify(self, gen: int, path: str, kind: str) -> None:
        self._gatt_path = path
        if self._already_notifying(path) and self._phone_connected():
            self._note_notify_live(path, kind)
            self._gatt_finish(gen)
            return
        if not self._phone_connected():
            self._gatt_pending.discard(path)
            self._gatt_failed = True
            self._gatt_finish(gen)
            return
        try:
            char = dbus.Interface(
                self.bus.get_object("org.bluez", path),
                CHARACTERISTIC,
            )
            char.StartNotify(**{
                "reply_handler": lambda: self._begin_notify_ok(gen, path, kind),
                "error_handler": lambda error: self._begin_notify_err(gen, path, kind, error),
                "timeout": 8,
            })
        except Exception as error:
            self._begin_notify_err(gen, path, kind, error)

    def _begin_notify_ok(self, gen: int, path: str, kind: str) -> None:
        if gen != self._gatt_gen:
            return
        if not self._already_notifying(path):
            # StartNotify returned, but the phone did not arm the
            # characteristic. The radio link is up and the bearer is not.
            self._gatt_pending.discard(path)
            self._gatt_live = False
            self._gatt_failed = True
            self._gatt_finish(gen)
            return
        self._note_notify_live(path, kind)
        self._gatt_finish(gen)

    def _note_notify_live(self, path: str, kind: str) -> None:
        if not self._phone_connected():
            self._gatt_pending.discard(path)
            self._gatt_failed = True
            return
        self._gatt_pending.discard(path)
        self._notified.add(path)
        self._gatt_live = True
        self._gatt_failed = False
        self._refresh_count = 0
        self._notify_ok(kind)

    def _phone_connected(self) -> bool:
        if not self._phone:
            return False
        try:
            value = self.bus.get_object("org.bluez", self._phone).Get(
                DEVICE,
                "Connected",
                dbus_interface=PROPERTIES,
            )
            return bool(value)
        except Exception:
            return False

    def _silence_cached_notify(self, device_path: str) -> None:
        if not device_path:
            return
        try:
            objects = self._managed()
        except Exception:
            return
        for path, ifaces in objects.items():
            char = ifaces.get(CHARACTERISTIC)
            if not char or not str(path).startswith(device_path):
                continue
            if not bool(char.get("Notifying")):
                continue
            try:
                dbus.Interface(
                    self.bus.get_object("org.bluez", path),
                    CHARACTERISTIC,
                ).StopNotify(timeout=2)
            except Exception:
                pass
            self._notified.discard(str(path))

    def _begin_notify_err(self, gen: int, path: str, kind: str, error) -> None:
        if gen != self._gatt_gen:
            return
        self._gatt_pending.discard(path)
        if "not connected" in _text(error).lower():
            self._gatt_live = False
            self._gatt_failed = True
        self._notify_err(path, kind, error)
        self._gatt_finish(gen)

    def _notify_ok(self, kind: str) -> None:
        if kind in {"notification", "data"}:
            self.controller.mark_characteristic(kind, True)
            print(f"iPhone notifications: subscribed {kind} source")
            return
        if kind == "ams-update":
            self._ams_update_on = True
            print("iPhone music: subscribed entity update")
        elif kind == "ams-attribute":
            self._ams_attribute_on = True
            print("iPhone music: subscribed entity attribute")
        else:
            return
        try:
            from experimental.music.service import note_bluetooth

            note_bluetooth(
                connected=True,
                ams_update=self._ams_update_on,
                ams_attribute=self._ams_attribute_on,
                ams_discovered=True,
            )
        except Exception:
            pass
        if kind == "ams-update":
            self._queue_ams_subscriptions()

    def _notify_err(self, path: str, kind: str, error) -> None:
        self._notified.discard(path)
        if _auth_failure(error):
            paired = bool(self._devices.get(self._phone or "", {}).get("Paired"))
            paired = paired or bool(self.controller.paired_address)
            self.controller.mark_authorization("pending")
            if self._phone and not self._pair_sent and not paired:
                self._pair_sent = True
                self._pair(self._phone)
                return
            if not paired:
                self.controller.note_error(
                    "The iPhone has not allowed notification sharing. "
                    "In Bluetooth settings, open GameLine and turn on Share System Notifications."
                )
            return
        if kind == "changed":
            return
        if str(kind).startswith("ams"):
            lowered = _text(error).lower()
            if kind == "ams-update" and "already" in lowered and "progress" not in lowered:
                self._note_notify_live(path, kind)
                return
            if kind == "ams-attribute" and self._ams_update_on:
                self._queue_ams_subscriptions()
            try:
                from experimental.music.service import note_ams_error

                note_ams_error(f"Could not subscribe to AMS ({_text(error)})")
            except Exception:
                pass
            return
        self.controller.note_error(f"Could not subscribe to ANCS ({_text(error)})")

    def _pump(self) -> None:
        if self._gatt_busy or self._gatt_wait or not self._control or not self._phone:
            return
        packet = self.controller.pop_control_packet(time.monotonic(), ready=True)
        if not packet:
            return
        self._gatt_run(lambda gen, packet=packet: self._write_control(gen, packet))

    def _write_control(self, gen: int, packet: bytes) -> None:
        self._gatt_path = self._control
        try:
            char = dbus.Interface(
                self.bus.get_object("org.bluez", self._control),
                CHARACTERISTIC,
            )
            payload = dbus.Array([dbus.Byte(part) for part in packet], signature="y")
            char.WriteValue(payload, _empty_options(), **{
                "reply_handler": lambda: self._gatt_finish(gen),
                "error_handler": lambda error: self._control_write_err(gen, error),
                "timeout": 8,
            })
        except Exception as error:
            self._control_write_err(gen, error)

    def _control_write_err(self, gen: int, error) -> None:
        if gen != self._gatt_gen:
            return
        self._write_err(error)
        self._gatt_finish(gen)

    def _ams_ready(self) -> bool:
        return bool(self._ams_update_on and self._ams_subscribed)

    def _features_ready(self) -> bool:
        """True once every enabled iPhone feature is actually receiving data."""

        notes = bool(self.controller.enabled)
        music = self._music_enabled()
        if notes and not self._ready():
            return False
        if not music:
            return True
        if not self._ams_ready():
            return False
        if self._ams_live_at > 0:
            return True
        if self._ams_asked_at <= 0:
            return False
        return (time.monotonic() - self._ams_asked_at) < 8.0

    def _adopt_bonded(self) -> None:
        """Attach to the saved iPhone when it is already connected at startup."""

        wanted = str(self.controller.paired_address or "").upper()
        if not wanted or not self.adapter:
            return
        try:
            objects = self._managed()
        except Exception:
            return
        for path, ifaces in objects.items():
            device = ifaces.get(DEVICE)
            if not device or str(device.get("Adapter") or "") != self.adapter:
                continue
            self._devices[str(path)] = device
            if str(device.get("Address") or "").upper() != wanted:
                continue
            if not bool(device.get("Connected")):
                continue
            self._phone = str(path)
            self._trust(self._phone)
            self._inspect(self._phone)
            return

    def _apple_link_present(self) -> bool:
        """True when the connected iPhone is publishing the services we need."""

        notes = bool(self.controller.enabled)
        music = self._music_enabled()
        if not notes and not music:
            return False
        if notes and not self._ancs_service:
            return False
        if music and not self._ams_service:
            return False
        return True

    def _drop_unusable_link(self, now: float) -> None:
        """Keep a bonded iPhone connected while its notification channel is down.

        A clean disconnect makes iOS stop reconnecting. The radio keeps
        advertising the notification service until a subscription sticks.
        """

        del now
        if self._gatt_live:
            self._stale_since = 0.0
            self._refresh_count = 0

    def _supports_notify(self, path: str) -> bool:
        try:
            from experimental.music.ams import supports_notify

            char = self._managed().get(path, {}).get(CHARACTERISTIC) or {}
            return supports_notify(char.get("Flags") or [])
        except Exception:
            return False

    def _already_notifying(self, path: str) -> bool:
        try:
            value = self.bus.get_object("org.bluez", path).Get(
                CHARACTERISTIC,
                "Notifying",
                dbus_interface=PROPERTIES,
            )
            return bool(value)
        except Exception:
            return False

    def _queue_ams_subscriptions(self) -> None:
        if self._ams_subscribed or self._ams_out or self._ams_inflight:
            return
        if not self._ams_update_on or not self._ams_update:
            return
        if not self._already_notifying(self._ams_update):
            # The subscription command is rejected until the phone has
            # actually turned notifications on. Writing anyway returns
            # "Not connected" and keeps the radio busy.
            self._ams_update_on = False
            self._ams_subscribed = False
            self._notified.discard(self._ams_update)
            return
        self._ams_subscribed = True
        self._ams_printed = True
        self._ams_asked_at = time.monotonic()
        try:
            from experimental.music.ams import subscriptions
        except Exception:
            self._ams_subscribed = False
            return
        for packet in subscriptions():
            self._ams_enqueue(self._ams_update, packet)
        print("iPhone music: requested player and track updates")

    def _ams_enqueue(self, path: str, packet: bytes) -> None:
        if not path or path == self._ams_remote or len(self._ams_out) >= 8:
            return
        self._ams_out.append((path, bytes(packet)))

    def _ams_pump(self) -> None:
        if not self._music_enabled():
            self._stop_ams()
            return
        if self._gatt_busy or self._gatt_wait or self._ams_inflight or not self._ams_out or not self._phone:
            return
        path, packet = self._ams_out.pop(0)
        if path == self._ams_remote:
            return
        self._gatt_run(lambda gen, path=path, packet=packet: self._ams_write(gen, path, packet))

    def _ams_write(self, gen: int, path: str, packet: bytes) -> None:
        self._gatt_path = path
        self._ams_last_path = path
        self._ams_inflight = True
        try:
            char = dbus.Interface(
                self.bus.get_object("org.bluez", path),
                CHARACTERISTIC,
            )
            payload = dbus.Array([dbus.Byte(part) for part in packet], signature="y")
            char.WriteValue(payload, _empty_options(), **{
                "reply_handler": lambda: self._ams_write_ok(gen),
                "error_handler": lambda error: self._ams_fail(gen, error),
                "timeout": 8,
            })
        except Exception as error:
            self._ams_fail(gen, error)

    def _ams_write_ok(self, gen: int) -> None:
        if gen != self._gatt_gen:
            return
        path = getattr(self, "_ams_last_path", "")
        self._ams_inflight = False
        if path and path == self._ams_attribute and not self._ams_attribute_on:
            self._gatt_run(lambda nxt, path=path: self._ams_read(nxt, path))
        self._gatt_finish(gen)

    def _ams_read(self, gen: int, path: str) -> None:
        self._gatt_path = path
        self._ams_inflight = True
        try:
            char = dbus.Interface(
                self.bus.get_object("org.bluez", path),
                CHARACTERISTIC,
            )
            char.ReadValue(_empty_options(), **{
                "reply_handler": lambda value: self._ams_read_ok(gen, value),
                "error_handler": lambda error: self._ams_fail(gen, error),
                "timeout": 8,
            })
        except Exception as error:
            self._ams_fail(gen, error)

    def _ams_read_ok(self, gen: int, value) -> None:
        if gen != self._gatt_gen:
            return
        self._ams_inflight = False
        try:
            from experimental.music.service import ingest_entity_attribute

            ingest_entity_attribute(bytes(int(part) & 0xFF for part in value))
        except Exception:
            self._gatt_finish(gen)
            return
        self._gatt_finish(gen)

    def _ams_fail(self, gen: int, error) -> None:
        if gen != self._gatt_gen:
            return
        if "not connected" in _text(error).lower():
            self._gatt_live = False
            self._gatt_failed = True
        self._ams_write_err(error)
        self._gatt_finish(gen)

    def _ams_write_err(self, error) -> None:
        self._ams_inflight = False
        if getattr(self, "_ams_last_path", "") == self._ams_update:
            self._ams_out.clear()
            if "not connected" in _text(error).lower():
                # Hold the request and let the normal retry wait elapse
                # instead of writing again every few seconds.
                self._ams_subscribed = True
                self._ams_asked_at = time.monotonic()
                self._notified.discard(self._ams_update)
                self._ams_update_on = False
            else:
                self._ams_subscribed = False
        try:
            from experimental.music.service import note_ams_error

            note_ams_error(f"AMS request failed ({_text(error)})")
        except Exception:
            pass

    def _write_err(self, error) -> None:
        if "not connected" in _text(error).lower() and self._phone_connected():
            self._gatt_live = False
            self._gatt_failed = True
        paired = bool(self.controller.paired_address) or bool(
            self._devices.get(self._phone or "", {}).get("Paired")
        )
        if _auth_failure(error) and self._phone and not self._pair_sent and not paired:
            self._pair_sent = True
            self.controller.fail_write()
            self._pair(self._phone)
            return
        self.controller.fail_write()
        self.controller.note_error(f"ANCS request failed ({_text(error)})")

    def _interfaces_added(self, path, interfaces) -> None:
        try:
            device = interfaces.get(DEVICE)
            if device:
                self._devices[str(path)] = device
                self._consider(str(path), device)
            if self._phone and (SERVICE in interfaces or CHARACTERISTIC in interfaces):
                owner = ""
                service = interfaces.get(SERVICE)
                if service:
                    owner = str(service.get("Device") or "")
                if owner == self._phone or str(path).startswith(self._phone):
                    self._inspect(self._phone)
        except Exception as error:
            self.controller.note_error(f"Bluetooth event failed ({type(error).__name__})")

    def _properties_changed(self, interface, changed, invalidated, path=None) -> None:
        try:
            path = str(path or "")
            if interface == DEVICE:
                props = dict(self._devices.get(path, {}))
                for key, value in dict(changed).items():
                    props[str(key)] = value
                self._devices[path] = props
                self._consider(path, props, set(changed.keys()))
                return
            if interface != CHARACTERISTIC or "Value" not in changed:
                return
            payload = _bytes(changed["Value"])
            if not payload:
                return
            if path == self._notification:
                self.controller.ingest_source_bytes(payload)
            elif path == self._data:
                self.controller.ingest_data_bytes(payload)
            elif path == self._ams_update:
                self._ams_live_at = time.monotonic()
                print("iPhone music: playback update")
                try:
                    from experimental.music.service import ingest_entity_update

                    extra = ingest_entity_update(payload)
                except Exception:
                    extra = None
                if extra and self._ams_attribute:
                    self._ams_enqueue(self._ams_attribute, extra)
            elif path == self._ams_attribute:
                try:
                    from experimental.music.service import ingest_entity_attribute

                    ingest_entity_attribute(payload)
                except Exception:
                    pass
            elif path and path not in {self._notification, self._data, self._ams_update, self._ams_attribute}:
                if self._phone:
                    self._inspect(self._phone)
        except Exception as error:
            self.controller.note_error(f"Bluetooth event failed ({type(error).__name__})")

    def _name_owner(self, name, old, new) -> None:
        if str(name) != "org.bluez":
            return
        if not str(new):
            self.controller.note_error("BlueZ stopped. It will be used again if it restarts.")
            self.controller.update_radio(adapter_present=False, adapter_powered=False, bluez_available=False)
            self._advert_on = False
            self._agent_on = False
            if self._phone:
                self.controller.mark_down(time.monotonic(), expected=False)
                self._phone = ""
                self._ancs_service = ""
                self._ancs_announced = False
                self._reset_ams()
            return
        self.controller.note_error("")
        self.controller.update_radio(bluez_available=True)
        try:
            self._find_adapter()
            self._register_agent()
            if self._pairing:
                try:
                    self.adapter_props.Set(ADAPTER, "DiscoverableTimeout", dbus.UInt32(PAIRING_SECONDS))
                    self.adapter_props.Set(ADAPTER, "PairableTimeout", dbus.UInt32(PAIRING_SECONDS))
                    self.adapter_props.Set(ADAPTER, "Pairable", dbus.Boolean(True))
                    self.adapter_props.Set(ADAPTER, "Discoverable", dbus.Boolean(True))
                except Exception:
                    pass
                self._advertise(True)
            elif self.controller.paired_address:
                self._keep_reconnectable()
                self._advertise(False)
        except Exception as error:
            self.controller.note_error(f"BlueZ restarted but setup failed ({_text(error)})")


def serve(stop_event, controller) -> None:
    from dbus.mainloop.glib import DBusGMainLoop

    DBusGMainLoop(set_as_default=True)
    try:
        bus = dbus.SystemBus(private=True)
    except Exception as error:
        controller.note_dependencies(
            False,
            f"BlueZ system bus is unavailable ({type(error).__name__})",
        )
        stop_event.wait()
        return
    controller.note_dependencies(True, "")
    session = Session(bus, controller, stop_event)
    try:
        session.run()
    except Exception as error:
        controller.note_error(f"Bluetooth worker failed ({type(error).__name__})", log=True)
    finally:
        try:
            session.shutdown()
        except Exception:
            pass
        try:
            bus.close()
        except Exception:
            pass
