# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the daemon on a private D-Bus with BlueZ's GATT server calling convention."""
import ctypes
import errno
import fcntl
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop

DBusGMainLoop(set_as_default=True)
glib = ctypes.CDLL("libglib-2.0.so.0")
glib.g_main_context_iteration.argtypes = (ctypes.c_void_p, ctypes.c_int)
glib.g_main_context_iteration.restype = ctypes.c_int
bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
props = "org.freedesktop.DBus.Properties"
manager = "org.freedesktop.DBus.ObjectManager"
bluez = "org.bluez"
adapter = "/org/bluez/hci0"
device = "org.bluez.Device1"
characteristic = "org.bluez.GattCharacteristic1"
descriptor = "org.bluez.GattDescriptor1"
peer = "02:00:00:00:00:01"
other_peer = "02:00:00:00:00:02"
test_evdev = "--evdev" in sys.argv[2:]


def input_pair():
    paths = {}
    for event in Path("/sys/class/input").glob("event*"):
        try:
            phys = (event / "device/phys").read_text().strip()
        except FileNotFoundError:
            continue
        if phys in ("w202-zsk/keyboard", "w202-zsk/touchpad"):
            paths[phys] = Path("/dev/input") / event.name
    return [paths[f"w202-zsk/{device}"] for device in ("keyboard", "touchpad")]


def can_grab(path):
    # _IOW('E', 0x90, int), EVIOCGRAB on ARM64 and x86-64.
    grab = 0x40044590
    with path.open("rb", buffering=0) as device:
        try:
            fcntl.ioctl(device, grab, 1)
        except OSError as e:
            if e.errno == errno.EBUSY:
                return False
            raise
        fcntl.ioctl(device, grab, 0)
    return True


def device_path(addr):
    return adapter + "/dev_" + addr.replace(":", "_")


def wait_for(done, child=None):
    end = time.monotonic() + 8
    while not done():
        while glib.g_main_context_iteration(None, 0):
            pass
        if child is not None and child.poll() is not None:
            raise RuntimeError(f"Bridge exited with status {child.returncode}")
        if time.monotonic() > end:
            raise TimeoutError("Timed out on private D-Bus")
        time.sleep(0.005)


class Bluez(dbus.service.Object):
    def __init__(self, name):
        super().__init__(name, adapter)
        self.ready = False

    @dbus.service.method(props, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        assert (interface, name) == (bluez + ".Adapter1", "Powered")
        return dbus.Boolean(True)

    @dbus.service.method(bluez + ".GattManager1", in_signature="oa{sv}", sender_keyword="sender")
    def RegisterApplication(self, path, options, sender):
        assert not options
        self.owner = sender
        self.hid = str(path) + "/hid"
        self.battery = str(path) + "/battery"
        self.device_info = str(path) + "/device_info"
        get = bus.get_object(sender, path, introspect=False)
        self.tree = get.GetManagedObjects(dbus_interface=manager, timeout=3)
        assert self.tree[self.hid][bluez + ".GattService1"]["UUID"].startswith("00001812-")
        assert self.tree[self.battery + "/level"][characteristic]["Service"] == self.battery
        assert self.tree[self.device_info + "/pnp"][characteristic]["Service"] == self.device_info
        for suffix in ("/keyboard", "/pointer", "/consumer"):
            flags = self.tree[self.hid + suffix][characteristic]["Flags"]
            assert "encrypt-read" in flags and "encrypt-notify" in flags

    @dbus.service.method(bluez + ".LEAdvertisingManager1", in_signature="oa{sv}", sender_keyword="sender")
    def RegisterAdvertisement(self, path, options, sender):
        assert self.owner == sender and not options
        get = bus.get_object(sender, path, introspect=False)
        adv = get.GetAll(bluez + ".LEAdvertisement1", dbus_interface=props, timeout=3)
        assert adv["Type"] == "peripheral" and adv["LocalName"] == "W202DS HID"
        assert adv["ServiceUUIDs"][0].startswith("00001812-")
        self.timeout = int(adv["Timeout"])
        assert bool(adv["Discoverable"]) == bool(self.timeout)
        self.ready = True

    def call(self, suffix, member, interface, args, expect_error=False, connection=bus):
        result = []
        get = connection.get_object(self.owner, self.hid + suffix, introspect=False)
        getattr(get, member)(*args, dbus_interface=interface, timeout=5,
                             reply_handler=lambda *values: result.append(values),
                             error_handler=result.append)
        wait_for(lambda: result)
        if expect_error:
            assert isinstance(result[0], dbus.DBusException), result[0]
            assert result[0].get_dbus_name() == "org.bluez.Error.Failed", result[0]
            return None
        if isinstance(result[0], dbus.DBusException):
            raise result[0]
        return result[0]

    def subscribe(self, suffix, addr, size, reject=False, connection=bus, hold=False):
        args = dbus.Dictionary(dict(device=dbus.ObjectPath(device_path(addr)),
                                    link=dbus.String("LE"), mtu=dbus.UInt16(23)), signature="sv")
        output = self.call(suffix, "AcquireNotify", characteristic, [args], reject, connection)
        if not reject:
            fd, mtu = output
            assert mtu == 23
            channel = socket.socket(fileno=fd.take())
            try:
                channel.settimeout(2)
                assert channel.recv(32) == bytes(size)
                if hold:
                    return channel
            except BaseException:
                channel.close()
                raise
            channel.close()


class Device(dbus.service.Object):
    def __init__(self, name, addr):
        super().__init__(name, device_path(addr))
        self.addr, self.bonded = addr, True

    @dbus.service.method(props, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        assert interface == device
        return {"Address": dbus.String(self.addr), "Bonded": dbus.Boolean(self.bonded),
                "Paired": dbus.Boolean(True)}[name]


name = dbus.service.BusName(bluez, bus, do_not_queue=True)
mock = Bluez(name)
selected = Device(name, peer)
other = Device(name, other_peer)
outsider = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
env = {**os.environ, "DBUS_SYSTEM_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"]}
for flags in (["--pair"], ["--peer", peer]):
    mock.ready = False
    child = subprocess.Popen([sys.argv[1], *flags], env=env)
    try:
        wait_for(lambda: mock.ready, child)
        assert mock.timeout == (120 if flags[0] == "--pair" else 0)
        empty = dbus.Dictionary(signature="sv")
        (report_map,) = mock.call("/map", "ReadValue", characteristic, [empty])
        (tail,) = mock.call("/map", "ReadValue", characteristic,
                            [dbus.Dictionary(dict(offset=dbus.UInt16(22)), signature="sv")])
        assert len(report_map) > 100 and report_map[22:] == tail
        (reference,) = mock.call("/pointer/ref", "ReadValue", descriptor, [empty])
        assert bytes(reference) == b"\x02\x01"
        if test_evdev:
            paths = input_pair()
            assert all(can_grab(path) for path in paths)
        if flags[0] == "--pair":
            # Permit discovery and the host's first encrypted subscription
            # during pairing, while exposing only neutral input.
            mock.subscribe("/keyboard", peer, 8)
        else:
            mock.subscribe("/keyboard", other_peer, 8, reject=True)
            mock.subscribe("/keyboard", peer, 8, reject=True, connection=outsider)
            selected.bonded = False
            mock.subscribe("/keyboard", peer, 8, reject=True)
            selected.bonded = True
            for suffix, size in (("/keyboard", 8), ("/pointer", 4), ("/consumer", 1)):
                mock.subscribe(suffix, peer, size)
        if test_evdev:
            with mock.subscribe("/keyboard", peer, 8, hold=True), \
                 mock.subscribe("/pointer", peer, 4, hold=True):
                if flags[0] == "--pair":
                    assert all(can_grab(path) for path in paths)
                else:
                    wait_for(lambda: not any(can_grab(path) for path in paths), child)
            wait_for(lambda: all(can_grab(path) for path in paths), child)
    finally:
        child.terminate()
        assert child.wait(timeout=5) == 0
mock.ready = False
selected.bonded = False
child = subprocess.Popen([sys.argv[1], "--peer", peer], env=env)
try:
    wait_for(lambda: child.poll() is not None)
    assert child.returncode == 1 and not mock.ready
finally:
    if child.poll() is None:
        child.kill()
        child.wait()
print("PASS: GATT registration, reports and offset, advertising, and peer-gated notification FDs")
if test_evdev:
    print("PASS: real W202DS evdev devices become exclusive on subscription and release on disconnect")
