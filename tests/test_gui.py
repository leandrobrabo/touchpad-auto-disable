from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from touchpad_auto_disable import gui as guimod
from touchpad_auto_disable.config import Config, load_config
from touchpad_auto_disable.gui import MainWindow, SettingsDialog, ToggleSwitch, detect_system_dark
from touchpad_auto_disable.theme import (
    badge_color_for_status,
    build_stylesheet,
    make_app_icon,
    make_icon,
    status_icon_name,
)


def sample_status(**overrides):
    status = {
        "state": "mouse_connected",
        "tone": "accent",
        "headline": "Mouse conectado — Touchpad desativado",
        "detail": "1 mouse(s) ativo(s): Logitech USB Mouse.",
        "automation_enabled": True,
        "forced_reenable": False,
        "can_force_enable": True,
        "mouse_present": True,
        "active_mouse_count": 1,
        "ignored_mouse_count": 0,
        "touchpad_count": 1,
        "touchpad_enabled": False,
        "desired_touchpad_enabled": False,
        "devices": [
            {"id": "tp", "name": "SynPS/2 Synaptics TouchPad", "kind": "touchpad", "ignored": False, "type_label": "Touchpad", "status_label": "Desativado", "subtitle": "Interno • /dev/input/event7"},
            {"id": "m1", "name": "Logitech USB Mouse", "kind": "mouse", "ignored": False, "type_label": "Mouse USB", "status_label": "Ativo", "subtitle": "USB • /dev/input/event4"},
        ],
        "device_count": 2,
        "backend": "xinput",
        "backend_label": "X11 · XInput",
        "error": None,
        "running": True,
    }
    status.update(overrides)
    return status


class FakeLock:
    def __init__(self):
        self.acquired = False
        self.released = False

    def acquire(self):
        self.acquired = True
        return self

    def release(self):
        self.released = True


class FakeEngine:
    instances = []

    def __init__(self, config=None, notifier=None, **kwargs):
        self.config = config
        self.notifier = notifier
        self.running = False
        self.status_data = sample_status()
        self.calls = []
        self.on_status = None
        FakeEngine.instances.append(self)

    def start(self, on_status_change=None):
        self.on_status = on_status_change
        self.running = True
        if on_status_change:
            on_status_change(self.status_data)

    def stop(self):
        self.running = False
        self.calls.append("stop")

    def status(self):
        return dict(self.status_data)

    def update_config(self, cfg):
        self.calls.append(("update_config", cfg))
        self.config = cfg
        self.status_data = dict(self.status_data, automation_enabled=cfg.automation_enabled)
        return dict(self.status_data)

    def set_automation(self, enabled):
        self.calls.append(("set_automation", enabled))
        return self.status_data

    def force_enable(self):
        self.calls.append("force_enable")
        self.status_data = dict(
            self.status_data,
            state="forced",
            tone="warning",
            headline="Mouse conectado — Touchpad reativado manualmente",
            forced_reenable=True,
            can_force_enable=False,
            touchpad_enabled=True,
        )
        return dict(self.status_data)

    def refresh(self):
        self.calls.append("refresh")
        return dict(self.status_data)


class FakeBridge(QObject):
    statusChanged = pyqtSignal(dict)
    connectionLost = pyqtSignal()

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def isRunning(self):
        return self.started and not self.stopped

    def stop(self):
        self.stopped = True

    def wait(self, _timeout=1500):
        return True


class FakeClient:
    def __init__(self):
        self.path = "/tmp/fake-daemon.sock"
        self.status_data = sample_status()
        self.calls = []
        self.shutdown_called = False

    def ping(self, timeout=0.7):
        return True

    def get_status(self, timeout=None):
        return dict(self.status_data)

    def reload_config(self):
        cfg = load_config()
        self.calls.append(("reload_config", cfg))
        self.status_data = dict(self.status_data, automation_enabled=cfg.automation_enabled)
        return dict(self.status_data)

    def force_enable(self):
        self.calls.append("force_enable")
        self.status_data = dict(
            self.status_data,
            state="forced",
            tone="warning",
            headline="Mouse conectado — Touchpad reativado manualmente",
            forced_reenable=True,
            can_force_enable=False,
            touchpad_enabled=True,
        )
        return dict(self.status_data)

    def refresh(self):
        self.calls.append("refresh")
        return dict(self.status_data)

    def shutdown(self):
        self.calls.append("shutdown")
        self.shutdown_called = True
        return {"ok": True, "shutdown": True}


def cleanup(window):
    window._quitting = True
    window._shutdown()
    window.deleteLater()


def test_theme_and_icons(qapp):
    light = build_stylesheet(False)
    dark = build_stylesheet(True)
    assert "#F3F5FA" in light and "#0B101B" in dark
    assert light != dark
    for name in ("mouse", "touchpad", "gear", "power", "alert", "check", "refresh", "info", "tray"):
        assert not make_icon(name, "#123456", 20).isNull()
    assert not make_app_icon().isNull()
    assert badge_color_for_status({"state": "no_mouse"}) == "#34D399"
    assert badge_color_for_status({"state": "error"}) == "#F87171"
    assert badge_color_for_status(None) == "#94A3B8"
    assert status_icon_name({"state": "mouse_connected"}) == "mouse"
    assert status_icon_name({"state": "error"}) == "alert"
    assert status_icon_name(None) == "touchpad"
    assert isinstance(detect_system_dark(), bool)


def test_toggle_switch_silent_and_click(qapp):
    switch = ToggleSwitch()
    events = []
    switch.toggled.connect(events.append)
    switch.set_checked_silently(True)
    assert switch.isChecked() is True and switch.offset == 1.0 and events == []
    switch.click()
    qapp.processEvents()
    assert switch.isChecked() is False and events == [False]
    switch.set_colors("#111111", "#222222", "#ffffff")
    switch.resize(52, 30)
    assert not switch.grab().isNull()


def test_mainwindow_renders_statuses(qapp, xdg_env):
    window = MainWindow(config=Config(detection_delay_ms=0))
    try:
        assert window.windowTitle() == "Touchpad Auto Disable"
        assert window.status_headline.text() == "Iniciando…"
        assert window.force_button.isEnabled() is False
        assert window.tray_available is False

        window._apply_status(sample_status())
        assert window.status_headline.text() == "Mouse conectado — Touchpad desativado"
        assert window.status_detail.text().startswith("1 mouse(s)")
        assert window.backend_pill.text() == "X11 · XInput"
        assert window.count_pill.text() == "2"
        assert window.auto_switch.isChecked() is True
        assert window.switch_state.text() == "Ligada"
        assert window.force_button.text() == "Forçar reativação do touchpad"
        assert window.force_button.isEnabled() is False  # modo "starting" ainda não ativo
        assert window.error_banner.isVisible() is False
        rows = [w for w in window.findChildren(type(window.device_scroll.widget())) if w.objectName() == "deviceRow"]
        assert len(rows) == 2
        texts = [label.text() for label in window.findChildren(type(window.status_headline))]
        assert "Mouse USB" in texts and "Ativo" in texts and "Touchpad" in texts and "Desativado" in texts

        # Estado integrado ativo: botão de forçar habilita.
        window._mode = "embedded"
        window._apply_status(sample_status())
        assert window.force_button.isEnabled() is True
        assert "Reativa o touchpad agora" in window.force_button.toolTip()

        # Forçado manualmente.
        window._apply_status(sample_status(state="forced", tone="warning", forced_reenable=True, can_force_enable=False, headline="Mouse conectado — Touchpad reativado manualmente"))
        assert window.force_button.text() == "Touchpad reativado manualmente"
        assert window.force_button.isEnabled() is False

        # Automação desligada.
        window._apply_status(sample_status(state="automation_off", tone="neutral", automation_enabled=False, can_force_enable=False, headline="Automação desativada"))
        assert window.auto_switch.isChecked() is False
        assert window.switch_state.text() == "Desligada"
        assert window.force_button.isEnabled() is False

        # Erro exibido em banner e ícone.
        window._apply_status(sample_status(state="error", tone="danger", error="xinput não encontrado", headline="Controle do touchpad indisponível", can_force_enable=False))
        assert window.error_banner.isHidden() is False
        assert window.error_text.text() == "xinput não encontrado"
        assert window.force_button.isEnabled() is False

        # Sem dispositivos.
        window._apply_status(sample_status(devices=[], device_count=0, state="no_mouse", tone="success", mouse_present=False, can_force_enable=False, headline="Nenhum mouse — Touchpad ativo", detail="Conecte um mouse."))
        assert window.count_pill.text() == "0"
        labels = [label.text() for label in window.findChildren(type(window.status_headline))]
        assert "Nenhum mouse ou touchpad detectado no momento." in labels

        # Tema escuro pode ser aplicado sem erros e mantém o status.
        window.dark = True
        window._apply_theme()
        window._apply_status(sample_status())
        assert window.status_headline.text() == "Mouse conectado — Touchpad desativado"
    finally:
        cleanup(window)


def test_settings_dialog_collects_config(qapp, xdg_env):
    cfg = Config(detection_delay_ms=350, notifications=True, ignored_devices=["Antigo"])
    dialog = SettingsDialog(None, cfg, ["Mouse Detectado"])
    try:
        assert dialog.autostart_cb.isChecked() is False
        dialog.autostart_cb.setChecked(True)
        dialog.notifications_cb.setChecked(False)
        dialog.minimized_cb.setChecked(True)
        dialog.delay_spin.setValue(1200)
        dialog.ignore_input.setText("  Logitech   USB  ")
        dialog._add_ignored()
        dialog.ignore_input.setText("logitech usb")
        dialog._add_ignored()  # duplicado (sem diferenciar caixa) não entra
        assert dialog.ignored_list.count() == 2
        dialog.ignored_list.setCurrentRow(0)
        dialog._remove_ignored()
        assert dialog.ignored_list.count() == 1
        result = dialog.result_config()
        assert result.autostart is True and result.notifications is False and result.start_minimized is True
        assert result.detection_delay_ms == 1200
        assert result.ignored_devices == ["Logitech USB"]
    finally:
        dialog.deleteLater()


def test_embedded_mode_actions_update_engine_and_config(qapp, xdg_env, monkeypatch):
    FakeEngine.instances.clear()
    locks = []

    def make_lock():
        lock = FakeLock()
        locks.append(lock)
        return lock

    monkeypatch.setattr(guimod, "AutomationEngine", FakeEngine)
    monkeypatch.setattr(guimod, "EngineLock", make_lock)
    window = MainWindow(config=Config(detection_delay_ms=0))
    try:
        window._start_embedded_mode()
        qapp.processEvents()
        assert window._mode == "embedded"
        engine = FakeEngine.instances[-1]
        assert engine.running is True and locks[-1].acquired is True
        assert window.force_button.isEnabled() is True

        window._on_switch_toggled(False)
        assert load_config().automation_enabled is False
        assert engine.calls[-1][0] == "update_config" and engine.calls[-1][1].automation_enabled is False
        assert window.auto_switch.isChecked() is False

        window._toggle_ignore("Logitech USB Mouse", True)
        assert load_config().ignored_devices == ["Logitech USB Mouse"]
        assert engine.calls[-1][1].ignored_devices == ["Logitech USB Mouse"]

        window._on_force_clicked()
        assert "force_enable" in engine.calls
        assert window.status_headline.text() == "Mouse conectado — Touchpad reativado manualmente"
        assert window.force_button.text() == "Touchpad reativado manualmente"

        window._refresh_devices()
        assert "refresh" in engine.calls
        cleanup(window)
        assert engine.running is False and locks[-1].released is True
    finally:
        cleanup(window)


def test_daemon_mode_actions_go_through_ipc(qapp, xdg_env, monkeypatch):
    monkeypatch.setattr(guimod, "DaemonBridge", FakeBridge)
    client = FakeClient()
    window = MainWindow(config=Config(detection_delay_ms=0), client=client)
    try:
        window._ensure_backend()
        qapp.processEvents()
        assert window._mode == "daemon"
        assert window._bridge is not None and window._bridge.started is True
        assert window.status_headline.text() == "Mouse conectado — Touchpad desativado"

        window._set_automation(False)
        assert load_config().automation_enabled is False
        assert client.calls[-1][0] == "reload_config"
        assert window.auto_switch.isChecked() is False

        window._on_force_clicked()
        assert "force_enable" in client.calls
        assert window.status_headline.text() == "Mouse conectado — Touchpad reativado manualmente"

        window._refresh_devices()
        assert "refresh" in client.calls

        window._quit_app()
        assert client.shutdown_called is True
        assert window._bridge is None
        assert window._shutdown_done is True
    finally:
        cleanup(window)
