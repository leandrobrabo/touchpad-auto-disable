from __future__ import annotations

import sys

import pytest

from touchpad_auto_disable.detector import (
    DeviceSnapshot,
    DetectorUnavailableError,
    InputDevice,
    UdevDetector,
    classify_properties,
    device_from_udev,
    normalize_bus,
)


class FakeParent:
    def __init__(self, name):
        self.properties = {"NAME": name}


class FakeUdevDevice:
    def __init__(self, node="/dev/input/event5", sys_path="/devices/usb/input/event5", props=None, parent_name=None, action="add", sys_name="event5"):
        self.device_node = node
        self.sys_path = sys_path
        self.properties = props or {}
        self.action = action
        self.sys_name = sys_name
        self._parent = FakeParent(parent_name) if parent_name else None

    def find_parent(self, subsystem):
        return self._parent if subsystem == "input" else None


def test_classify_mouse_touchpad_and_exclusions():
    assert classify_properties({"ID_INPUT_MOUSE": "1"}) == "mouse"
    assert classify_properties({"ID_INPUT_MOUSE": "1", "ID_INPUT_TOUCHPAD": "1"}) == "touchpad"
    assert classify_properties({"ID_INPUT_TOUCHPAD": "1"}) == "touchpad"
    assert classify_properties({"ID_INPUT_MOUSE": "1", "ID_INPUT_POINTINGSTICK": "1"}) is None
    assert classify_properties({"ID_INPUT_MOUSE": "1", "ID_INPUT_TOUCHSCREEN": "1"}) is None
    assert classify_properties({"ID_INPUT_MOUSE": "1", "ID_INPUT_TABLET": "1"}) is None
    assert classify_properties({"ID_INPUT_MOUSE": "1", "ID_INPUT_JOYSTICK": "1"}) is None
    assert classify_properties({"ID_INPUT": "1"}) is None
    assert classify_properties({}) is None


def test_device_from_udev_filters_non_event_and_resolves_name():
    props = {"ID_INPUT_MOUSE": "1", "ID_BUS": "usb", "ID_VENDOR_ID": "046d", "ID_MODEL_ID": "c077"}
    dev = FakeUdevDevice(props=props, parent_name="Logitech USB Optical Mouse")
    info = device_from_udev(dev)
    assert info is not None
    assert info.kind == "mouse"
    assert info.name == "Logitech USB Optical Mouse"
    assert info.bus == "usb"
    assert info.path == "/dev/input/event5"
    assert info.id == "/devices/usb/input/event5"
    assert info.vendor_id == "046d" and info.product_id == "c077"

    # Nós "inputN" e dispositivos sem device_node são ignorados.
    assert device_from_udev(FakeUdevDevice(node=None, sys_name="input5")) is None
    assert device_from_udev(FakeUdevDevice(node="/dev/input/mouse0", sys_name="mouse0", props=props)) is None
    # Nome vindo diretamente das propriedades udev (com aspas).
    assert device_from_udev(FakeUdevDevice(props={"NAME": '"Mouse XYZ"', "ID_INPUT_MOUSE": "1"})).name == "Mouse XYZ"


def test_device_from_udev_touchpad_and_bus_inference():
    props = {"ID_INPUT_MOUSE": "1", "ID_INPUT_TOUCHPAD": "1", "ID_BUS": "i8042"}
    info = device_from_udev(FakeUdevDevice(node="/dev/input/event7", sys_name="event7", props=props, parent_name="SynPS/2 Synaptics TouchPad"))
    assert info.kind == "touchpad"
    assert info.bus == "internal"
    assert normalize_bus("bluetooth") == "bluetooth"
    assert normalize_bus("", "/devices/usb1/input/event3") == "usb"
    assert normalize_bus("", "/devices/bluetooth/hci0/input/event4") == "bluetooth"
    assert normalize_bus("virtual") == "virtual"
    assert normalize_bus("") == "unknown"


def test_snapshot_sorting_and_signature():
    mouse = InputDevice("b", "Mouse B", "mouse", bus="usb")
    mouse_a = InputDevice("a", "Mouse A", "mouse", bus="bluetooth")
    pad = InputDevice("c", "Touchpad", "touchpad", bus="internal")
    snap = DeviceSnapshot.from_devices([pad, mouse, mouse_a])
    assert [m.name for m in snap.mice] == ["Mouse A", "Mouse B"]
    assert [p.name for p in snap.touchpads] == ["Touchpad"]
    assert snap.all == (mouse_a, mouse, pad)
    assert snap.signature == (("a", "mouse", "Mouse A", "bluetooth"), ("b", "mouse", "Mouse B", "usb"), ("c", "touchpad", "Touchpad", "internal"))


def test_udev_detector_events_add_change_remove():
    detector = UdevDetector()
    snapshots = []
    detector._callback = snapshots.append
    detector._devices = {}
    mouse_props = {"ID_INPUT_MOUSE": "1", "ID_BUS": "usb"}
    pad_props = {"ID_INPUT_TOUCHPAD": "1", "ID_BUS": "i8042"}

    detector._handle_event(FakeUdevDevice(props=mouse_props, parent_name="Mouse USB", action="add"))
    detector._handle_event(FakeUdevDevice(node="/dev/input/event7", sys_path="/devices/i8042/input/event7", sys_name="event7", props=pad_props, parent_name="Touchpad", action="add"))
    # Evento irrelevante (teclado) não gera snapshot.
    detector._handle_event(FakeUdevDevice(node="/dev/input/event9", sys_path="/devices/kbd/input/event9", sys_name="event9", props={"ID_INPUT_KEY": "1"}, action="add"))
    # Repetição idêntica não gera snapshot.
    detector._handle_event(FakeUdevDevice(props=mouse_props, parent_name="Mouse USB", action="change"))
    assert len(snapshots) == 2
    snap = snapshots[-1]
    assert [m.name for m in snap.mice] == ["Mouse USB"]
    assert [p.name for p in snap.touchpads] == ["Touchpad"]

    detector._handle_event(FakeUdevDevice(props=mouse_props, parent_name="Mouse USB", action="remove"))
    assert len(snapshots) == 3
    assert snapshots[-1].mice == ()
    # Remoção de algo inexistente não emite.
    detector._handle_event(FakeUdevDevice(props=mouse_props, parent_name="Mouse USB", action="remove"))
    assert len(snapshots) == 3


def test_detector_unavailable_without_pyudev(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyudev", None)
    detector = UdevDetector()
    with pytest.raises(DetectorUnavailableError, match="pyudev"):
        detector.start(lambda _snap: None)
    assert detector.running is False
