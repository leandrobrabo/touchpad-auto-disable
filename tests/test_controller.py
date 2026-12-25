from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from touchpad_auto_disable import controller as ctrl
from touchpad_auto_disable.controller import (
    BackendUnavailableError,
    ControllerError,
    GnomeSettingsBackend,
    SessionInfo,
    TouchpadController,
    XInputBackend,
    create_controller,
    detect_session,
    parse_xinput_enabled,
    parse_xinput_list_long,
)

FIXTURES = Path(__file__).parent / "fixtures"


def cp(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(args=["fake"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_parse_real_xinput_fixture():
    text = (FIXTURES / "xinput_list_long.txt").read_text(encoding="utf-8")
    pads = parse_xinput_list_long(text)
    names = [p.name for p in pads]
    assert "SynPS/2 Synaptics TouchPad" in names
    assert "Generic Touch Device" in names  # detectado por XITouchClass + Touch mode: dependent
    assert "Logitech USB Optical Mouse" not in names
    assert "Virtual core XTEST pointer" not in names
    assert "Touchscreen Direct" not in names  # Touch mode: direct
    assert "TPPS/2 IBM TrackPoint" not in names
    assert parse_xinput_enabled("Device Enabled (175):\t1\n") is True
    assert parse_xinput_enabled("Device Enabled (175):\t0\n") is False
    assert parse_xinput_enabled("outra coisa") is None


def test_parse_xinput_disabled_floating_slave():
    text = (
        "⎡ Virtual core pointer                    \tid=2\t[master pointer  (3)]\n"
        "⎜   ↳ Virtual core XTEST pointer               \tid=4\t[slave  pointer  (2)]\n"
        "⎜   ↳ Logitech USB Optical Mouse               \tid=7\t[slave  pointer  (2)]\n"
        "∼ SynPS/2 Synaptics TouchPad               \tid=11\t[floating slave]\n"
        "\tThis device is disabled\n"
        "\tReporting 7 classes:\n"
        "\t\tClass originated from: 11. Type: XITouchClass\n"
        "\t\tTouch mode: dependent\n"
        "∼ Generic Touch Device                     \tid=20\t[floating slave]\n"
        "\tThis device is disabled\n"
        "\tReporting 2 classes:\n"
        "\t\tClass originated from: 20. Type: XITouchClass\n"
        "\t\tTouch mode: dependent\n"
        "⎣ Virtual core keyboard                   \tid=3\t[master keyboard (2)]\n"
        "    ↳ Virtual core XTEST keyboard              \tid=5\t[slave  keyboard (3)]\n"
    )
    pads = parse_xinput_list_long(text)
    assert [(p.id, p.name) for p in pads] == [("11", "SynPS/2 Synaptics TouchPad"), ("20", "Generic Touch Device")]


def render_list(pads):
    lines = ["⎡ Virtual core pointer                    \tid=2\t[master pointer  (3)]", "⎜   ↳ Virtual core XTEST pointer               \tid=4\t[slave  pointer  (2)]"]
    for dev_id, (name, enabled) in pads.items():
        if enabled:
            lines.append(f"⎜   ↳ {name}               \tid={dev_id}\t[slave  pointer  (2)]")
        else:
            # Comportamento real do xinput: touchpad desativado vira floating slave.
            lines.append(f"∼ {name}               \tid={dev_id}\t[floating slave]")
            lines.append("\tThis device is disabled")
        lines.append("\tReporting 3 classes:")
        lines.append("\t\tClass originated from: 1. Type: XITouchClass")
        lines.append("\t\tTouch mode: dependent")
    lines.append("⎜   ↳ Logitech USB Optical Mouse               \tid=7\t[slave  pointer  (2)]")
    lines.append("\tReporting 1 classes:")
    lines.append("⎣ Virtual core keyboard                   \tid=3\t[master keyboard (2)]")
    return "\n".join(lines) + "\n"


class FakeXInput:
    def __init__(self, pads, fail=None):
        self.pads = dict(pads)  # id -> (name, enabled)
        self.calls = []
        self.fail = fail

    def __call__(self, command, env):
        args = list(command[1:])
        self.calls.append(args)
        assert env["LC_ALL"] == "C"
        if self.fail and args[0] == self.fail[0]:
            return cp(stderr=self.fail[1], returncode=1)
        if args == ["list", "--long"]:
            return cp(stdout=render_list(self.pads))
        if args[0] == "list-props":
            dev_id = args[1]
            if dev_id not in self.pads:
                return cp(stderr="unable to find device", returncode=1)
            return cp(stdout=f"\tDevice Enabled ({100 + int(dev_id)}):\t{1 if self.pads[dev_id][1] else 0}\n")
        if args[0] in {"enable", "disable"}:
            dev_id = args[1]
            if dev_id not in self.pads:
                return cp(stderr="unable to find device", returncode=1)
            name, _ = self.pads[dev_id]
            self.pads[dev_id] = (name, args[0] == "enable")
            return cp()
        raise AssertionError(f"comando inesperado: {args}")


def test_xinput_backend_lifecycle_and_restore():
    fake = FakeXInput({"11": ("SynPS/2 Synaptics TouchPad", True)})
    backend = XInputBackend(xinput_bin="xinput", runner=fake, env={})
    assert [p.name for p in backend.list_touchpads()] == ["SynPS/2 Synaptics TouchPad"]

    result = backend.apply(False)
    assert result.changed is True and result.enabled is False
    assert fake.pads["11"][1] is False
    assert ["disable", "11"] in fake.calls
    assert backend.apply(False).changed is False  # idempotente: não chama disable de novo

    result = backend.apply(True)
    assert result.changed is True and fake.pads["11"][1] is True
    assert ["enable", "11"] in fake.calls

    backend.apply(False)
    backend.restore()
    assert fake.pads["11"][1] is True  # restaura o estado original (ativo)


def test_xinput_backend_preserves_initially_disabled_touchpad():
    fake = FakeXInput({"11": ("TouchPad", False)})
    backend = XInputBackend(xinput_bin="xinput", runner=fake, env={})
    backend.apply(True)
    backend.restore()
    assert fake.pads["11"][1] is False


def test_xinput_backend_no_touchpad():
    fake = FakeXInput({})
    backend = XInputBackend(xinput_bin="xinput", runner=fake, env={})
    result = backend.apply(False)
    assert result.changed is False
    assert result.touchpads == ()
    assert "Nenhum touchpad" in result.message
    assert not any(call[0] in {"enable", "disable"} for call in fake.calls)


def test_xinput_backend_error_translation():
    fake = FakeXInput({"11": ("TouchPad", True)}, fail=("disable", "Unable to connect to X server"))
    backend = XInputBackend(xinput_bin="xinput", runner=fake, env={})
    with pytest.raises(ControllerError) as excinfo:
        backend.apply(False)
    assert "servidor X11" in str(excinfo.value)

    fake = FakeXInput({"11": ("TouchPad", True)}, fail=("disable", "X Error: BadAccess (permission denied)"))
    backend = XInputBackend(xinput_bin="xinput", runner=fake, env={})
    with pytest.raises(ControllerError, match="Permissão negada"):
        backend.apply(False)


def test_xinput_missing_binary_raises_backend_unavailable():
    with pytest.raises(BackendUnavailableError):
        XInputBackend(xinput_bin="/caminho/inexistente/xinput", env={})
    if shutil.which("xinput") is None:
        with pytest.raises(BackendUnavailableError):
            XInputBackend(env={})


class FakeGSettings:
    def __init__(self, value="'disabled-on-external-mouse'", fail_get=False):
        self.value = value
        self.calls = []
        self.fail_get = fail_get

    def __call__(self, command, env):
        args = list(command[1:])
        self.calls.append(args)
        if args[0] == "get":
            if self.fail_get:
                return cp(stderr="No such schema “org.gnome.desktop.peripherals.touchpad”", returncode=1)
            return cp(stdout=self.value + "\n")
        if args[0] == "set":
            self.value = args[3]
            return cp()
        raise AssertionError(args)


def test_gsettings_backend_auto_mode_and_restore():
    fake = FakeGSettings("'disabled-on-external-mouse'")
    backend = GnomeSettingsBackend(gsettings_bin="gsettings", runner=fake, env={})
    assert backend.list_touchpads()[0].enabled is True

    # Modo automático usa exatamente a opção pedida: disabled-on-external-mouse.
    r = backend.apply(False, automatic=True)
    assert r.automatic is True and r.changed is False
    assert fake.value == "'disabled-on-external-mouse'"
    r = backend.apply(True, automatic=True)
    assert r.changed is False and fake.value == "'disabled-on-external-mouse'"

    # Reativação forçada / automação desligada usa 'enabled' explícito.
    r = backend.apply(True, automatic=False)
    assert r.changed is True and fake.value == "enabled"
    r = backend.apply(False, automatic=False)
    assert r.changed is True and fake.value == "disabled"

    backend.restore()
    assert fake.value == "disabled-on-external-mouse"
    assert ["set", ctrl.GNOME_SCHEMA, ctrl.GNOME_KEY, "disabled-on-external-mouse"] in fake.calls


def test_gsettings_backend_missing_schema_or_binary():
    with pytest.raises(BackendUnavailableError):
        GnomeSettingsBackend(gsettings_bin="gsettings", runner=FakeGSettings(fail_get=True), env={})
    with pytest.raises(BackendUnavailableError):
        GnomeSettingsBackend(gsettings_bin="/nao/existe/gsettings", env={})


@pytest.mark.parametrize(
    "env,expected",
    [
        ({"DISPLAY": ":0"}, ("x11", False)),
        ({"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "GNOME"}, ("x11", True)),
        ({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}, ("wayland", True)),
        ({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE"}, ("wayland", False)),
        ({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, ("x11", False)),
        ({}, ("unknown", False)),
    ],
)
def test_detect_session(env, expected):
    session = detect_session(env)
    assert (session.type, session.is_gnome) == expected


def test_create_controller_wayland_gnome_and_unsupported(monkeypatch):
    fake = FakeGSettings()
    ctl = create_controller(
        session=SessionInfo("wayland", "GNOME", True),
        env={"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"},
        runner=fake,
        gsettings_bin="gsettings",
    )
    assert isinstance(ctl.backend, GnomeSettingsBackend)
    assert ctl.display_label == "Wayland · GSettings (GNOME)"
    with pytest.raises(BackendUnavailableError, match="apenas no GNOME"):
        create_controller(session=SessionInfo("wayland", "KDE", False), env={"WAYLAND_DISPLAY": "wayland-0"})


def test_create_controller_x11_and_gnome_fallback(monkeypatch):
    fake = FakeXInput({"11": ("SynPS/2 Synaptics TouchPad", True)})
    ctl = create_controller(
        session=SessionInfo("x11", "XFCE", False),
        env={"DISPLAY": ":0"},
        runner=fake,
        xinput_bin="xinput",
    )
    assert isinstance(ctl.backend, XInputBackend)
    assert ctl.display_label == "X11 · XInput"
    assert ctl.apply_state(False).changed is True

    # Sem xinput, GNOME X11 cai para GSettings.
    def sem_xinput(*args, **kwargs):
        raise BackendUnavailableError("xinput ausente")

    gfake = FakeGSettings("'enabled'")
    monkeypatch.setattr(ctrl, "XInputBackend", sem_xinput)
    ctl = create_controller(
        session=SessionInfo("x11", "GNOME", True),
        env={"DISPLAY": ":0"},
        runner=gfake,
        gsettings_bin="gsettings",
    )
    assert isinstance(ctl.backend, GnomeSettingsBackend)

    # Sem xinput e sem GNOME => erro claro.
    with pytest.raises(BackendUnavailableError, match="xinput ausente"):
        create_controller(session=SessionInfo("x11", "XFCE", False), env={"DISPLAY": ":0"})


def test_touchpad_controller_facade():
    fake = FakeXInput({"11": ("TouchPad", True)})
    ctl = TouchpadController(XInputBackend(xinput_bin="xinput", runner=fake, env={}), SessionInfo("x11", "XFCE", False))
    assert ctl.backend_name == "xinput"
    assert ctl.apply_state(False).enabled is False
    ctl.restore()
    assert fake.pads["11"][1] is True
