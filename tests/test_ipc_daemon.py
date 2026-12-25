from __future__ import annotations

import threading
import time

import pytest

from touchpad_auto_disable.config import Config, load_config, save_config
from touchpad_auto_disable.controller import ApplyResult
from touchpad_auto_disable.daemon import AutomationDaemon
from touchpad_auto_disable.detector import DeviceSnapshot, InputDevice
from touchpad_auto_disable.engine import AutomationEngine
from touchpad_auto_disable.ipc import (
    DaemonClient,
    DaemonSubscription,
    DaemonUnavailable,
    EngineLock,
    EngineLockError,
)

MOUSE = InputDevice("usb-1", "Logitech USB Mouse", "mouse", "/dev/input/event4", "/sys/usb/event4", "usb")
PAD = InputDevice("tp-1", "SynPS/2 TouchPad", "touchpad", "/dev/input/event7", "/sys/i8042/event7", "internal")


def snap(mice=()):
    return DeviceSnapshot.from_devices([*mice, PAD])


def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


class FakeDetector:
    def __init__(self, initial):
        self.snapshot = initial
        self.callback = None
        self.stopped = False
        self.refreshes = 0

    def start(self, callback):
        self.callback = callback
        callback(self.snapshot)
        return self.snapshot

    def stop(self):
        self.stopped = True

    def emit(self, snapshot):
        self.snapshot = snapshot
        self.callback(snapshot)

    def refresh(self):
        self.refreshes += 1
        self.emit(self.snapshot)


class FakeController:
    display_label = "X11 · Fake"
    backend_name = "fake"

    def __init__(self):
        self.calls = []
        self.restored = False

    def apply_state(self, enabled, automatic=False):
        self.calls.append((enabled, automatic))
        return ApplyResult(enabled, (), "ok", True, automatic)

    def restore(self):
        self.restored = True


def test_daemon_ipc_events_commands_and_shutdown(xdg_env, tmp_path):
    detector = FakeDetector(snap([MOUSE]))
    ctrl = FakeController()
    config = Config(detection_delay_ms=0)
    engine = AutomationEngine(config=config, detector=detector, controller=ctrl, notifier=lambda t, b: notes.append((t, b)))
    notes = []
    config_file = tmp_path / "config.json"
    save_config(config, config_file)
    socket_file = tmp_path / "run" / "daemon.sock"
    lock_file = tmp_path / "run" / "engine.lock"
    daemon = AutomationDaemon(
        config_file=config_file,
        socket_file=socket_file,
        lock_file=lock_file,
        engine=engine,
        notifier=lambda t, b: notes.append((t, b)),
    )
    thread = threading.Thread(target=daemon.run, daemon=True)
    thread.start()
    client = DaemonClient(socket_file)
    subscription = None
    try:
        assert wait_for(client.ping, timeout=3.0)
        ping = client.request({"cmd": "ping"})
        assert ping["pong"] is True and "pid" in ping

        st = client.get_status()
        assert st["state"] == "mouse_connected" and ctrl.calls == [(False, True)]

        subscription = DaemonSubscription(socket_file)
        first = subscription.read_event()
        assert first["event"] == "status" and first["status"]["state"] == "mouse_connected"

        # Evento udev -> broadcast para inscritos + notificação.
        detector.emit(snap([]))
        event = subscription.read_event()
        assert event["status"]["state"] == "no_mouse"
        assert event["status"]["headline"] == "Nenhum mouse — Touchpad ativo"
        assert notes[-1][0] == "Mouse desconectado"
        assert ctrl.calls[-1] == (True, True)

        detector.emit(snap([MOUSE]))
        event = subscription.read_event()
        assert event["status"]["state"] == "mouse_connected"
        assert notes[-1][0] == "Mouse conectado"

        # Forçar reativação.
        st = client.force_enable()
        assert st["state"] == "forced" and st["touchpad_enabled"] is True
        assert subscription.read_event()["status"]["state"] == "forced"

        # Alternar automação persiste no arquivo de configuração.
        st = client.set_automation(False)
        assert st["state"] == "automation_off" and st["touchpad_enabled"] is True
        assert load_config(config_file).automation_enabled is False
        assert subscription.read_event()["status"]["state"] == "automation_off"
        st = client.set_automation(True)
        assert st["state"] == "mouse_connected" and st["touchpad_enabled"] is False
        assert load_config(config_file).automation_enabled is True
        assert subscription.read_event()["status"]["state"] == "mouse_connected"

        # Recarregar configuração editada externamente (ignorar o mouse).
        cfg = load_config(config_file)
        cfg.ignored_devices = ["Logitech"]
        cfg.detection_delay_ms = 123
        save_config(cfg, config_file)
        st = client.reload_config()
        assert st["state"] == "no_mouse" and st["mouse_present"] is False
        assert st["touchpad_enabled"] is True
        assert subscription.read_event()["status"]["state"] == "no_mouse"
        assert engine.config.detection_delay_ms == 123
        assert engine.config.ignored_devices == ["Logitech"]

        # Refresh explícito.
        st = client.refresh()
        assert detector.refreshes == 1 and st["state"] == "no_mouse"

        # Segunda instância não pode assumir a trava do motor.
        second = AutomationDaemon(config_file=config_file, socket_file=tmp_path / "run" / "other.sock", lock_file=lock_file, engine=AutomationEngine(config=config, detector=FakeDetector(snap()), controller=FakeController()))
        with pytest.raises(EngineLockError):
            second.run()

        # Encerramento gracioso restaura o touchpad e libera a trava.
        response = client.shutdown()
        assert response["shutdown"] is True
        assert wait_for(lambda: not thread.is_alive(), timeout=3.0)
        assert ctrl.restored is True and detector.stopped is True
        assert not socket_file.exists()
        with EngineLock(lock_file):
            pass
        with pytest.raises(DaemonUnavailable):
            client.get_status(timeout=0.3)
    finally:
        if subscription is not None:
            subscription.close()
        daemon.stop()
        thread.join(timeout=2.0)


def test_client_without_daemon_raises_unavailable(xdg_env, tmp_path):
    client = DaemonClient(tmp_path / "nao-existe.sock", timeout=0.2)
    assert client.ping() is False
    with pytest.raises(DaemonUnavailable):
        client.get_status()


def test_unknown_command_and_invalid_json(xdg_env, tmp_path):
    import socket

    engine = AutomationEngine(config=Config(detection_delay_ms=0), detector=FakeDetector(snap()), controller=FakeController())
    socket_file = tmp_path / "daemon.sock"
    daemon = AutomationDaemon(config_file=tmp_path / "config.json", socket_file=socket_file, lock_file=tmp_path / "engine.lock", engine=engine)
    thread = threading.Thread(target=daemon.run, daemon=True)
    thread.start()
    client = DaemonClient(socket_file)
    try:
        assert wait_for(client.ping, timeout=3.0)
        with pytest.raises(Exception, match="Comando desconhecido"):
            client.request({"cmd": "voar"})
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
            raw.settimeout(2.0)
            raw.connect(str(socket_file))
            raw.sendall(b"isto nao e json\n")
            assert b"JSON inv" in raw.recv(4096)
        client.shutdown()
        assert wait_for(lambda: not thread.is_alive(), timeout=3.0)
    finally:
        daemon.stop()
        thread.join(timeout=2.0)
