from __future__ import annotations

import time

from touchpad_auto_disable.config import Config
from touchpad_auto_disable.controller import ApplyResult, BackendUnavailableError, ControllerError
from touchpad_auto_disable.detector import DeviceSnapshot, InputDevice
from touchpad_auto_disable.engine import AutomationEngine


def wait_for(predicate, timeout=2.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


MOUSE_USB = InputDevice("usb-1", "Logitech USB Mouse", "mouse", "/dev/input/event4", "/sys/devices/usb/event4", "usb")
MOUSE_BT = InputDevice("bt-1", "MX Anywhere Bluetooth", "mouse", "/dev/input/event8", "/sys/devices/bt/event8", "bluetooth")
TOUCHPAD = InputDevice("tp-1", "SynPS/2 Synaptics TouchPad", "touchpad", "/dev/input/event7", "/sys/devices/i8042/event7", "internal")


def snap(mice=(), pads=(TOUCHPAD,)):
    return DeviceSnapshot.from_devices([*mice, *pads])


class FakeDetector:
    def __init__(self, initial=None):
        self.snapshot = initial or snap()
        self.callback = None
        self.running = False
        self.stopped = False
        self.refreshes = 0

    def start(self, callback):
        self.callback = callback
        self.running = True
        callback(self.snapshot)
        return self.snapshot

    def stop(self):
        self.running = False
        self.stopped = True

    def emit(self, snapshot):
        self.snapshot = snapshot
        if self.callback:
            self.callback(snapshot)

    def refresh(self):
        self.refreshes += 1
        self.emit(self.snapshot)


class FakeController:
    display_label = "X11 · Fake"
    backend_name = "fake"

    def __init__(self, error=None, fail_times=None):
        self.calls = []
        self.error = error
        self.fail_times = fail_times
        self.restored = False

    def apply_state(self, enabled, automatic=False):
        self.calls.append((enabled, automatic))
        if self.error and (self.fail_times is None or len(self.calls) <= self.fail_times):
            raise ControllerError(self.error)
        return ApplyResult(enabled, (), "estado aplicado", True, automatic)

    def restore(self):
        self.restored = True
        self.calls.append(("restore",))


def make_engine(initial=None, config=None, controller=None, notifier=None, factory=None):
    detector = FakeDetector(initial)
    ctrl = controller if controller is not None else FakeController()
    notifications = [] if notifier is None else notifier
    engine = AutomationEngine(
        config=config or Config(detection_delay_ms=0),
        detector=detector,
        controller=ctrl if factory is None else None,
        controller_factory=factory,
        notifier=lambda title, body: notifications.append((title, body)),
    )
    return engine, detector, ctrl, notifications


def test_initial_mouse_disables_touchpad_without_notification():
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]))
    engine.start()
    try:
        assert ctrl.calls == [(False, True)]
        st = engine.status()
        assert st["state"] == "mouse_connected"
        assert st["tone"] == "accent"
        assert st["headline"] == "Mouse conectado — Touchpad desativado"
        assert "Logitech USB Mouse" in st["detail"]
        assert st["mouse_present"] is True and st["touchpad_enabled"] is False
        assert st["backend_label"] == "X11 · Fake"
        assert st["can_force_enable"] is True
        assert notes == []
        devices = {d["name"]: d for d in st["devices"]}
        assert devices["Logitech USB Mouse"]["type_label"] == "Mouse USB"
        assert devices["Logitech USB Mouse"]["status_label"] == "Ativo"
        assert devices["SynPS/2 Synaptics TouchPad"]["status_label"] == "Desativado"
        assert devices["SynPS/2 Synaptics TouchPad"]["type_label"] == "Touchpad"
    finally:
        engine.stop()
    assert ctrl.restored is True
    assert detector.stopped is True


def test_disconnect_reenables_and_notifies():
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]))
    engine.start()
    try:
        detector.emit(snap([]))
        assert wait_for(lambda: len(ctrl.calls) == 2)
        assert ctrl.calls[-1] == (True, True)
        st = engine.status()
        assert st["state"] == "no_mouse"
        assert st["tone"] == "success"
        assert st["headline"] == "Nenhum mouse — Touchpad ativo"
        assert st["touchpad_enabled"] is True
        assert st["can_force_enable"] is False
        assert len(notes) == 1
        assert notes[0][0] == "Mouse desconectado"
        assert "Touchpad reativado" in notes[0][1]
    finally:
        engine.stop()


def test_multiple_mice_keep_touchpad_disabled_until_last_disconnects():
    engine, detector, ctrl, notes = make_engine(snap([]))
    engine.start()
    try:
        assert ctrl.calls == [(True, True)]

        detector.emit(snap([MOUSE_USB]))
        assert wait_for(lambda: len(ctrl.calls) == 2)
        assert ctrl.calls[-1] == (False, True)
        assert engine.status()["headline"] == "Mouse conectado — Touchpad desativado"
        assert notes[-1][0] == "Mouse conectado" and "Touchpad desativado" in notes[-1][1]

        detector.emit(snap([MOUSE_USB, MOUSE_BT]))
        assert wait_for(lambda: len(ctrl.calls) == 3)
        assert ctrl.calls[-1] == (False, True)
        st = engine.status()
        assert st["active_mouse_count"] == 2 and st["mouse_present"] is True
        assert st["touchpad_enabled"] is False
        assert "2 mouses ativos" in notes[-1][1]
        assert {d["type_label"] for d in st["devices"] if d["kind"] == "mouse"} == {"Mouse USB", "Mouse Bluetooth"}

        detector.emit(snap([MOUSE_BT]))
        assert wait_for(lambda: len(ctrl.calls) == 4)
        assert ctrl.calls[-1] == (False, True)
        assert engine.status()["mouse_present"] is True
        assert engine.status()["touchpad_enabled"] is False
        assert notes[-1][0] == "Mouse desconectado" and "Ainda há 1 mouse" in notes[-1][1]

        detector.emit(snap([]))
        assert wait_for(lambda: len(ctrl.calls) == 5)
        assert ctrl.calls[-1] == (True, True)
        assert engine.status()["state"] == "no_mouse"
        assert engine.status()["touchpad_enabled"] is True
        assert "Touchpad reativado" in notes[-1][1]
    finally:
        engine.stop()


def test_debounce_coalesces_rapid_events():
    config = Config(detection_delay_ms=180)
    engine, detector, ctrl, notes = make_engine(snap([]), config=config)
    engine.start()
    try:
        assert len(ctrl.calls) == 1
        detector.emit(snap([MOUSE_USB]))
        time.sleep(0.04)
        detector.emit(snap([]))  # cancela o timer anterior
        time.sleep(0.06)
        assert len(ctrl.calls) == 1  # ainda dentro do atraso
        assert wait_for(lambda: len(ctrl.calls) == 2, timeout=1.5)
        assert ctrl.calls[-1] == (True, True)
        time.sleep(0.25)
        assert len(ctrl.calls) == 2  # apenas uma reavaliação
        assert engine.status()["state"] == "no_mouse"
        assert notes == []  # voltou ao estado inicial; sem notificação
    finally:
        engine.stop()


def test_ignored_devices_do_not_disable_touchpad():
    config = Config(detection_delay_ms=0, ignored_devices=["logitech"])
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]), config=config)
    engine.start()
    try:
        # Com ignorado presente, não delega ao GNOME (automatic=False) e mantém ativo.
        assert ctrl.calls == [(True, False)]
        st = engine.status()
        assert st["state"] == "no_mouse" and st["mouse_present"] is False
        assert st["touchpad_enabled"] is True
        assert st["ignored_mouse_count"] == 1
        assert "ignorado" in st["detail"]
        row = next(d for d in st["devices"] if d["name"] == "Logitech USB Mouse")
        assert row["ignored"] is True and row["status_label"] == "Ignorado"

        # Um segundo mouse não ignorado desativa o touchpad.
        detector.emit(snap([MOUSE_USB, MOUSE_BT]))
        assert wait_for(lambda: len(ctrl.calls) == 2)
        assert ctrl.calls[-1] == (False, False)
        st = engine.status()
        assert st["state"] == "mouse_connected"
        assert st["active_mouse_count"] == 1 and st["ignored_mouse_count"] == 1
        assert notes[-1][0] == "Mouse conectado" and "MX Anywhere Bluetooth" in notes[-1][1]

        # Remover o ignorado faz os dois mouses contarem; delega ao GNOME novamente.
        st = engine.update_config(Config(detection_delay_ms=0, ignored_devices=[]))
        assert ctrl.calls[-1] == (False, True)
        assert st["active_mouse_count"] == 2 and st["ignored_mouse_count"] == 0
        assert len(notes) == 1  # mudança de configuração não notifica

        # Ignorar todos mantém o touchpad ativo.
        st = engine.update_config(Config(detection_delay_ms=0, ignored_devices=["Logitech", "MX Anywhere"]))
        assert ctrl.calls[-1] == (True, False)
        assert st["state"] == "no_mouse" and st["touchpad_enabled"] is True
    finally:
        engine.stop()


def test_automation_toggle_and_off_notifications():
    config = Config(detection_delay_ms=0, automation_enabled=False)
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]), config=config)
    engine.start()
    try:
        assert ctrl.calls == [(True, False)]
        st = engine.status()
        assert st["state"] == "automation_off"
        assert st["headline"] == "Automação desativada"
        assert st["can_force_enable"] is False
        assert "1 mouse" in st["detail"]

        st = engine.set_automation(True)
        assert ctrl.calls[-1] == (False, True)
        assert st["state"] == "mouse_connected"

        # Com automação ligada, desconectar notifica reativação.
        detector.emit(snap([]))
        assert wait_for(lambda: len(ctrl.calls) == 3)
        assert ctrl.calls[-1] == (True, True)
        assert notes[-1][0] == "Mouse desconectado"

        # Desligar com mouse conectado mantém touchpad ativo e notifica conexão.
        detector.emit(snap([MOUSE_USB]))
        assert wait_for(lambda: len(ctrl.calls) == 4)
        assert ctrl.calls[-1] == (False, True)
        st = engine.set_automation(False)
        assert ctrl.calls[-1] == (True, False)
        assert st["state"] == "automation_off"
        notes.clear()
        detector.emit(snap([]))
        assert wait_for(lambda: len(notes) == 1)
        assert "Automação desativada" in notes[-1][1]
        detector.emit(snap([MOUSE_BT]))
        assert wait_for(lambda: len(notes) == 2)
        assert notes[-1][0] == "Mouse conectado" and "permanece ativo" in notes[-1][1]
        assert ctrl.calls[-1] == (True, False)
    finally:
        engine.stop()


def test_force_enable_overrides_until_next_device_change():
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]))
    engine.start()
    try:
        assert ctrl.calls == [(False, True)]
        st = engine.force_enable()
        assert ctrl.calls[-1] == (True, False)
        assert st["state"] == "forced" and st["forced_reenable"] is True
        assert st["headline"] == "Mouse conectado — Touchpad reativado manualmente"
        assert st["touchpad_enabled"] is True
        assert st["can_force_enable"] is False

        # Nova mudança de dispositivos reaplica a automação.
        detector.emit(snap([MOUSE_USB, MOUSE_BT]))
        assert wait_for(lambda: len(ctrl.calls) == 3)
        assert ctrl.calls[-1] == (False, True)
        st = engine.status()
        assert st["state"] == "mouse_connected" and st["forced_reenable"] is False
        assert st["touchpad_enabled"] is False
    finally:
        engine.stop()

    # Sem mouse, forçar não tem efeito.
    engine2, _det, ctrl2, _ = make_engine(snap([]))
    engine2.start()
    try:
        st = engine2.force_enable()
        assert ctrl2.calls == [(True, True)]
        assert st["state"] == "no_mouse" and st["forced_reenable"] is False
    finally:
        engine2.stop()


def test_controller_failure_is_reported_in_status():
    ctrl = FakeController(error="Permissão negada ao desativar o touchpad.")
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB]), controller=ctrl)
    engine.start()
    try:
        st = engine.status()
        assert st["state"] == "error" and st["tone"] == "danger"
        assert st["headline"] == "Falha ao controlar o touchpad"
        assert "Permissão negada" in st["error"]
        assert st["can_force_enable"] is False
        pad = next(d for d in st["devices"] if d["kind"] == "touchpad")
        assert pad["status_label"] == "Estado desconhecido"
    finally:
        engine.stop()


def test_backend_unavailable_still_monitors_devices():
    def factory():
        raise BackendUnavailableError("xinput não encontrado")

    engine, detector, _ctrl, _notes = make_engine(snap([MOUSE_USB]), factory=factory)
    engine.start()
    try:
        st = engine.status()
        assert st["state"] == "error" and st["tone"] == "danger"
        assert st["headline"] == "Controle do touchpad indisponível"
        assert "xinput não encontrado" in st["error"]
        assert st["backend"] == "unavailable" and st["backend_label"] == "Indisponível"
        assert st["active_mouse_count"] == 1
        assert engine.running is True
        detector.emit(snap([]))
        time.sleep(0.05)
        assert engine.status()["mouse_present"] is False
    finally:
        engine.stop()


def test_no_touchpad_and_notifications_disabled():
    config = Config(detection_delay_ms=0, notifications=False)
    engine, detector, ctrl, notes = make_engine(snap([MOUSE_USB], pads=()), config=config)
    engine.start()
    try:
        assert ctrl.calls == [(False, True)]
        st = engine.status()
        assert st["state"] == "no_touchpad" and st["tone"] == "warning"
        assert st["headline"] == "Nenhum touchpad detectado"
        assert st["touchpad_count"] == 0 and st["can_force_enable"] is False
        detector.emit(snap([], pads=()))
        assert wait_for(lambda: len(ctrl.calls) == 2)
        time.sleep(0.05)
        assert notes == []
    finally:
        engine.stop()


def test_refresh_delegates_to_detector():
    engine, detector, _ctrl, _notes = make_engine(snap([MOUSE_USB]))
    engine.start()
    try:
        engine.refresh()
        assert detector.refreshes == 1
    finally:
        engine.stop()
