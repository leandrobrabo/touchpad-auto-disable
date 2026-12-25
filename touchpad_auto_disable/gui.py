"""Interface gráfica PyQt6 do Touchpad Auto Disable.

A GUI funciona em dois modos transparentes:
  * conectada ao daemon (systemd --user), recebendo status por socket Unix;
  * integrada (embutida), executando o mesmo AutomationEngine no processo.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from typing import Any

from PyQt6.QtCore import (
    QEasingCurve,
    QLockFile,
    QObject,
    QPropertyAnimation,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QGuiApplication, QIcon
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .autostart import is_autostart_enabled, set_autostart, write_autostart
from .config import (
    APP_ID,
    APP_NAME,
    MAX_DETECTION_DELAY_MS,
    Config,
    is_device_ignored,
    load_config,
    runtime_dir,
    save_config,
)
from .controller import ControllerError
from .engine import AutomationEngine
from .ipc import (
    DaemonClient,
    DaemonRequestError,
    DaemonSubscription,
    DaemonUnavailable,
    EngineLock,
    EngineLockError,
    socket_path as default_socket_path,
)
from .notifications import notify_send_available, send_desktop_notification
from .theme import (
    badge_color_for_status,
    build_stylesheet,
    draw_app_pixmap,
    make_app_icon,
    make_icon,
    palette,
    status_icon_name,
    tone_colors,
)

log = logging.getLogger(__name__)


# -- Utilitários de tema ------------------------------------------------------
def detect_system_dark() -> bool:
    """Detecta tema escuro via Qt (portal/estilo), com fallback para gsettings."""
    try:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    except Exception:
        pass
    try:
        gsettings = shutil.which("gsettings")
        if gsettings:
            result = subprocess.run(
                [gsettings, "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True, text=True, timeout=1.5, check=False,
            )
            if "prefer-dark" in (result.stdout or ""):
                return True
            theme = subprocess.run(
                [gsettings, "get", "org.gnome.desktop.interface", "gtk-theme"],
                capture_output=True, text=True, timeout=1.5, check=False,
            )
            if "dark" in (theme.stdout or "").casefold():
                return True
    except (OSError, subprocess.SubprocessError):
        pass
    gtk_theme = os.environ.get("GTK_THEME", "")
    return "dark" in gtk_theme.casefold()


def repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _set_property(widget: QWidget, name: str, value: Any) -> None:
    widget.setProperty(name, value)
    repolish(widget)


def apply_app_theme(app: QApplication, dark: bool) -> None:
    app.setStyleSheet(build_stylesheet(dark))


# -- Componentes --------------------------------------------------------------
class ToggleSwitch(QAbstractButton):
    """Switch animado e acessível (espaço/Enter alternam)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(52, 30)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._offset = 0.0
        self._on_color = QColor("#4F46E5")
        self._off_color = QColor("#CBD5E1")
        self._knob_color = QColor("#FFFFFF")
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    offset = pyqtProperty(float, fget=_get_offset, fset=_set_offset)

    def set_colors(self, on: str, off: str, knob: str) -> None:
        self._on_color, self._off_color, self._knob_color = QColor(on), QColor(off), QColor(knob)
        self.update()

    def set_checked_silently(self, checked: bool) -> None:
        self._anim.stop()
        self.blockSignals(True)
        self.setChecked(bool(checked))
        self.blockSignals(False)
        self._offset = 1.0 if checked else 0.0
        self.update()

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(52, 30)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        from PyQt6.QtGui import QPainter

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = max(0.0, min(1.0, self._offset))
        track = QColor(self._off_color)
        track.setRed(int(self._off_color.red() + (self._on_color.red() - self._off_color.red()) * t))
        track.setGreen(int(self._off_color.green() + (self._on_color.green() - self._off_color.green()) * t))
        track.setBlue(int(self._off_color.blue() + (self._on_color.blue() - self._off_color.blue()) * t))
        if not self.isEnabled():
            track.setAlpha(110)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(1, 4, 50, 22, 11, 11)
        if self.hasFocus():
            focus = QColor(self._on_color)
            focus.setAlpha(70)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(focus)
            painter.drawRoundedRect(0, 3, 52, 24, 12, 12)
        knob_x = 4.0 + 24.0 * t
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._knob_color)
        painter.drawEllipse(int(knob_x), 5, 20, 20)
        painter.end()


class EngineSignals(QObject):
    statusChanged = pyqtSignal(dict)
    notificationRequested = pyqtSignal(str, str)


class DaemonBridge(QThread):
    """Thread que assina eventos de status do daemon via socket Unix."""

    statusChanged = pyqtSignal(dict)
    connectionLost = pyqtSignal()

    def __init__(self, path: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = path
        self._stop = False
        self._subscription: DaemonSubscription | None = None

    def run(self) -> None:  # noqa: D401
        import threading

        try:
            subscription = DaemonSubscription(self._path)
        except DaemonUnavailable:
            self.connectionLost.emit()
            return
        self._subscription = subscription
        if self._stop:
            subscription.close()
        while not self._stop:
            event = subscription.read_event()
            if event is None:
                break
            if event.get("event") == "status" and isinstance(event.get("status"), dict):
                self.statusChanged.emit(event["status"])
        subscription.close()
        if not self._stop:
            self.connectionLost.emit()

    def stop(self) -> None:
        self._stop = True
        subscription, self._subscription = self._subscription, None
        if subscription is not None:
            subscription.close()


# -- Diálogo de configurações -------------------------------------------------
class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None, config: Config, detected_mice: list[str] | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Configurações — Touchpad Auto Disable")
        self.setModal(True)
        self.setMinimumWidth(580)
        self._config = config.normalized()
        self._detected_mice = detected_mice or []

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        title = QLabel("Configurações")
        title.setObjectName("dialogTitle")
        subtitle = QLabel("As preferências são salvas em ~/.config/touchpad-auto-disable/config.json")
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        # Card: geral
        general = QFrame()
        general.setObjectName("settingsCard")
        gl = QVBoxLayout(general)
        gl.setContentsMargins(18, 14, 18, 14)
        gl.setSpacing(9)
        self.autostart_cb = QCheckBox("Iniciar com o sistema (autostart)")
        self.autostart_cb.setChecked(self._config.autostart)
        self.notifications_cb = QCheckBox("Exibir notificações desktop ao conectar/desconectar mouse")
        self.notifications_cb.setChecked(self._config.notifications)
        self.minimized_cb = QCheckBox("Iniciar minimizado na bandeja do sistema")
        self.minimized_cb.setChecked(self._config.start_minimized)
        gl.addWidget(self.autostart_cb)
        gl.addWidget(self.notifications_cb)
        gl.addWidget(self.minimized_cb)
        root.addWidget(general)

        # Card: detecção
        detection = QFrame()
        detection.setObjectName("settingsCard")
        dl = QVBoxLayout(detection)
        dl.setContentsMargins(18, 14, 18, 14)
        dl.setSpacing(6)
        delay_row = QHBoxLayout()
        delay_row.setSpacing(12)
        delay_text = QVBoxLayout()
        delay_text.setSpacing(2)
        delay_label = QLabel("Atraso de detecção")
        delay_label.setObjectName("fieldLabel")
        delay_hint = QLabel("Aguarda eventos udev consecutivos antes de agir (0 = imediato).")
        delay_hint.setObjectName("fieldHint")
        delay_hint.setWordWrap(True)
        delay_text.addWidget(delay_label)
        delay_text.addWidget(delay_hint)
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, MAX_DETECTION_DELAY_MS)
        self.delay_spin.setSingleStep(50)
        self.delay_spin.setSuffix(" ms")
        self.delay_spin.setValue(self._config.detection_delay_ms)
        self.delay_spin.setFixedWidth(120)
        delay_row.addLayout(delay_text, 1)
        delay_row.addWidget(self.delay_spin, 0, Qt.AlignmentFlag.AlignVCenter)
        dl.addLayout(delay_row)
        root.addWidget(detection)

        # Card: ignorados
        ignored = QFrame()
        ignored.setObjectName("settingsCard")
        il = QVBoxLayout(ignored)
        il.setContentsMargins(18, 14, 18, 14)
        il.setSpacing(8)
        ignored_label = QLabel("Dispositivos ignorados")
        ignored_label.setObjectName("fieldLabel")
        ignored_hint = QLabel(
            "Mouses cujo nome ou caminho contenha um destes termos não desativam o touchpad. "
            "Não diferencia maiúsculas/minúsculas; curingas como * são aceitos."
        )
        ignored_hint.setObjectName("fieldHint")
        ignored_hint.setWordWrap(True)
        il.addWidget(ignored_label)
        il.addWidget(ignored_hint)
        self.ignored_list = QListWidget()
        self.ignored_list.setMinimumHeight(108)
        self.ignored_list.setMaximumHeight(140)
        for item in self._config.ignored_devices:
            self.ignored_list.addItem(item)
        il.addWidget(self.ignored_list)
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.ignore_input = QLineEdit()
        self.ignore_input.setPlaceholderText("Nome ou trecho do dispositivo (ex.: Logitech)")
        self.ignore_input.returnPressed.connect(self._add_ignored)
        add_btn = QPushButton("Adicionar")
        add_btn.setObjectName("smallButton")
        add_btn.clicked.connect(self._add_ignored)
        remove_btn = QPushButton("Remover")
        remove_btn.setObjectName("smallButton")
        remove_btn.clicked.connect(self._remove_ignored)
        add_row.addWidget(self.ignore_input, 1)
        add_row.addWidget(add_btn)
        add_row.addWidget(remove_btn)
        il.addLayout(add_row)
        if self._detected_mice:
            detected_hint = QLabel("Detectados agora: " + " • ".join(dict.fromkeys(self._detected_mice)))
            detected_hint.setObjectName("fieldHint")
            detected_hint.setWordWrap(True)
            il.addWidget(detected_hint)
        root.addWidget(ignored)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("secondaryButton")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Salvar configurações")
        save.setObjectName("primaryButton")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        root.addLayout(buttons)

    def _add_ignored(self) -> None:
        text = " ".join(self.ignore_input.text().split())
        if not text:
            return
        existing = {self.ignored_list.item(i).text().casefold() for i in range(self.ignored_list.count())}
        if text.casefold() not in existing:
            self.ignored_list.addItem(text)
        self.ignore_input.clear()

    def _remove_ignored(self) -> None:
        row = self.ignored_list.currentRow()
        if row >= 0:
            self.ignored_list.takeItem(row)
        elif self.ignored_list.count() > 0:
            self.ignored_list.takeItem(self.ignored_list.count() - 1)

    def result_config(self) -> Config:
        ignored = [self.ignored_list.item(i).text() for i in range(self.ignored_list.count())]
        return Config(
            automation_enabled=self._config.automation_enabled,
            autostart=self.autostart_cb.isChecked(),
            start_minimized=self.minimized_cb.isChecked(),
            notifications=self.notifications_cb.isChecked(),
            detection_delay_ms=self.delay_spin.value(),
            ignored_devices=ignored,
        ).normalized()


# -- Janela principal ---------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self, config: Config | None = None, client: DaemonClient | None = None) -> None:
        super().__init__()
        self.config = (config or load_config()).normalized()
        self._client = client or DaemonClient()
        self._signals = EngineSignals(self)
        self._signals.statusChanged.connect(self._apply_status)
        self._signals.notificationRequested.connect(self._show_notification)

        self._engine: AutomationEngine | None = None
        self._engine_lock: EngineLock | None = None
        self._bridge: DaemonBridge | None = None
        self._mode = "starting"
        self._status: dict[str, Any] | None = None
        self._quitting = False
        self._shutdown_done = False
        self._syncing_switch = False
        self._syncing_tray = False
        self._tray_notice_shown = False
        self.dark = detect_system_dark()

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._ensure_backend)

        self._build_ui()
        self._setup_tray()
        self._apply_theme()
        self._reconcile_autostart_state()
        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_color_scheme_changed)
        except Exception:
            log.debug("Sinal colorSchemeChanged indisponível nesta versão do Qt.")
        self._apply_status(self._waiting_status("Iniciando o monitoramento de dispositivos…"))

    # -- Construção da interface --------------------------------------------
    def _build_ui(self) -> None:
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_app_icon())
        self.setMinimumSize(760, 620)
        self.resize(900, 690)

        root_widget = QWidget()
        root_widget.setObjectName("root")
        self.setCentralWidget(root_widget)
        root = QVBoxLayout(root_widget)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(16)

        # Cabeçalho
        header = QHBoxLayout()
        header.setSpacing(14)
        self.header_icon = QLabel()
        self.header_icon.setObjectName("headerIcon")
        self.header_icon.setFixedSize(50, 50)
        self.header_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.header_icon)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        subtitle = QLabel("Seu touchpad se adapta automaticamente aos mouses conectados.")
        subtitle.setObjectName("appSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)

        self.backend_pill = QLabel("Verificando ambiente…")
        self.backend_pill.setObjectName("backendPill")
        header.addWidget(self.backend_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.settings_button = QPushButton()
        self.settings_button.setObjectName("iconButton")
        self.settings_button.setToolTip("Configurações")
        self.settings_button.setAccessibleName("Configurações")
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(self._open_settings)
        header.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        # Cartão de status
        status_card = QFrame()
        status_card.setObjectName("statusCard")
        sl = QHBoxLayout(status_card)
        sl.setContentsMargins(22, 20, 22, 20)
        sl.setSpacing(18)

        self.status_icon = QLabel()
        self.status_icon.setObjectName("statusIcon")
        self.status_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_icon.setFixedSize(60, 60)
        sl.addWidget(self.status_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        status_text = QVBoxLayout()
        status_text.setSpacing(5)
        self.status_headline = QLabel("Iniciando…")
        self.status_headline.setObjectName("statusHeadline")
        self.status_headline.setWordWrap(True)
        self.status_detail = QLabel("")
        self.status_detail.setObjectName("statusDetail")
        self.status_detail.setWordWrap(True)
        status_text.addWidget(self.status_headline)
        status_text.addWidget(self.status_detail)
        sl.addLayout(status_text, 1)

        divider = QFrame()
        divider.setObjectName("switchDivider")
        divider.setFixedWidth(1)
        divider.setMinimumHeight(62)
        sl.addWidget(divider)

        auto_box = QHBoxLayout()
        auto_box.setSpacing(10)
        auto_labels = QVBoxLayout()
        auto_labels.setSpacing(1)
        auto_title = QLabel("Automação")
        auto_title.setObjectName("switchLabel")
        self.switch_state = QLabel("Ligada")
        self.switch_state.setObjectName("switchState")
        auto_labels.addWidget(auto_title)
        auto_labels.addWidget(self.switch_state)
        auto_box.addLayout(auto_labels)
        self.auto_switch = ToggleSwitch()
        self.auto_switch.setAccessibleName("Ativar ou desativar a automação")
        self.auto_switch.setToolTip("Ativar/desativar a automação")
        self.auto_switch.toggled.connect(self._on_switch_toggled)
        auto_box.addWidget(self.auto_switch)
        sl.addLayout(auto_box)
        root.addWidget(status_card)

        # Banner de erro
        self.error_banner = QFrame()
        self.error_banner.setObjectName("errorBanner")
        el = QHBoxLayout(self.error_banner)
        el.setContentsMargins(14, 10, 14, 10)
        el.setSpacing(10)
        self.error_icon = QLabel()
        self.error_icon.setFixedSize(20, 20)
        self.error_icon.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.error_text = QLabel("")
        self.error_text.setObjectName("errorText")
        self.error_text.setWordWrap(True)
        self.error_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        el.addWidget(self.error_icon)
        el.addWidget(self.error_text, 1)
        self.error_banner.setVisible(False)
        root.addWidget(self.error_banner)

        # Cabeçalho de dispositivos
        devices_header = QHBoxLayout()
        devices_header.setSpacing(9)
        section = QLabel("Dispositivos detectados")
        section.setObjectName("sectionTitle")
        self.count_pill = QLabel("0")
        self.count_pill.setObjectName("countPill")
        devices_header.addWidget(section)
        devices_header.addWidget(self.count_pill)
        devices_header.addStretch(1)
        self.refresh_button = QPushButton("Atualizar")
        self.refresh_button.setObjectName("rowAction")
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setToolTip("Reenumerar dispositivos de entrada")
        self.refresh_button.clicked.connect(self._refresh_devices)
        devices_header.addWidget(self.refresh_button)
        root.addLayout(devices_header)

        # Lista de dispositivos
        self.device_scroll = QScrollArea()
        self.device_scroll.setObjectName("deviceScroll")
        self.device_scroll.setWidgetResizable(True)
        self.device_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.device_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.device_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.device_container = QWidget()
        self.device_container.setObjectName("deviceContainer")
        self.device_layout = QVBoxLayout(self.device_container)
        self.device_layout.setContentsMargins(0, 0, 4, 0)
        self.device_layout.setSpacing(8)
        self.device_scroll.setWidget(self.device_container)
        root.addWidget(self.device_scroll, 1)

        # Rodapé
        footer = QHBoxLayout()
        footer.setSpacing(12)
        self.footer_hint = QLabel("Monitoramento por eventos udev — sem polling.")
        self.footer_hint.setObjectName("footerHint")
        self.footer_hint.setWordWrap(True)
        footer.addWidget(self.footer_hint, 1)
        self.force_button = QPushButton("Forçar reativação do touchpad")
        self.force_button.setObjectName("primaryButton")
        self.force_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.force_button.setMinimumHeight(42)
        self.force_button.clicked.connect(self._on_force_clicked)
        footer.addWidget(self.force_button)
        root.addLayout(footer)

    def _setup_tray(self) -> None:
        self.tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self.tray_auto_action = None
        self.tray_force_action = None
        if not self.tray_available:
            log.info("Bandeja do sistema indisponível; a janela será fechada ao sair.")
            return
        tray = QSystemTrayIcon(make_app_icon(), self)
        tray.setToolTip(APP_NAME)
        menu = QMenu(self)

        open_action = menu.addAction("Abrir painel")
        open_action.triggered.connect(self.show_window)
        menu.addSeparator()
        self.tray_auto_action = menu.addAction("Automação ativada")
        self.tray_auto_action.setCheckable(True)
        self.tray_auto_action.triggered.connect(self._on_tray_toggle_automation)
        self.tray_force_action = menu.addAction("Forçar reativação do touchpad")
        self.tray_force_action.triggered.connect(self._on_force_clicked)
        menu.addSeparator()
        settings_action = menu.addAction("Configurações…")
        settings_action.triggered.connect(self._open_settings)
        menu.addSeparator()
        quit_action = menu.addAction("Sair")
        quit_action.triggered.connect(self._quit_app)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray
        self.tray_menu = menu

    # -- Tema -----------------------------------------------------------------
    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_theme(app, self.dark)
        p = palette(self.dark)
        self.auto_switch.set_colors(p["accent"], p["switch_off"], p["switch_knob"])
        self.settings_button.setIcon(make_icon("gear", p["text_muted"], 20))
        self.settings_button.setIconSize(QSize(20, 20))
        self.header_icon.setPixmap(draw_app_pixmap(32))
        self.error_icon.setPixmap(make_icon("alert", p["danger"], 18).pixmap(18, 18))

    def _on_color_scheme_changed(self, *_args: Any) -> None:
        self._refresh_theme_from_system()

    def _refresh_theme_from_system(self) -> None:
        new_dark = detect_system_dark()
        if new_dark != self.dark:
            self.dark = new_dark
            self._apply_theme()
            self._apply_status(self._status)

    # -- Backend: daemon ou integrado ---------------------------------------
    def start_backend(self) -> None:
        self._ensure_backend()

    def _ensure_backend(self) -> None:
        if self._quitting:
            return
        if self._mode == "daemon" and self._bridge is not None and self._bridge.isRunning():
            return
        if self._mode == "embedded" and self._engine is not None and self._engine.running:
            return
        if self._client.ping():
            self._start_daemon_mode()
        else:
            self._start_embedded_mode()

    def _start_daemon_mode(self) -> None:
        try:
            status = self._client.get_status()
        except (DaemonUnavailable, DaemonRequestError) as exc:
            log.warning("Daemon respondeu ao ping mas falhou no status: %s", exc)
            self._start_embedded_mode()
            return
        self._mode = "daemon"
        log.info("GUI conectada ao daemon em %s", self._client.path)
        self._apply_status(status)
        bridge = DaemonBridge(self._client.path, self)
        bridge.statusChanged.connect(self._apply_status)
        bridge.connectionLost.connect(self._on_bridge_lost)
        self._bridge = bridge
        bridge.start()

    def _start_embedded_mode(self) -> None:
        lock = EngineLock()
        try:
            lock.acquire()
        except EngineLockError:
            # O daemon pode estar iniciando; tenta novamente em instantes.
            log.info("Trava do motor ocupada; aguardando o daemon ficar disponível.")
            self._apply_status(self._waiting_status("Aguardando o serviço de automação ficar disponível…"))
            if not self._retry_timer.isActive():
                self._retry_timer.start(900)
            return
        self._engine_lock = lock
        engine = AutomationEngine(config=self.config, notifier=self._notify_from_engine)
        try:
            engine.start(on_status_change=self._signals.statusChanged.emit)
        except Exception as exc:
            log.exception("Falha ao iniciar o motor integrado")
            self._engine_lock = None
            lock.release()
            self._mode = "starting"
            self._apply_status(self._error_status(f"Não foi possível iniciar o monitoramento: {exc}"))
            return
        self._engine = engine
        self._mode = "embedded"
        log.info("GUI em modo integrado (sem daemon).")
        self._apply_status(engine.status())

    def _on_bridge_lost(self) -> None:
        if self._quitting or self._mode != "daemon":
            return
        log.warning("Conexão com o daemon foi encerrada; tentando recuperar.")
        self._mode = "starting"
        self._stop_bridge()
        self._apply_status(self._waiting_status("Reconectando ao serviço de automação…"))
        if not self._retry_timer.isActive():
            self._retry_timer.start(450)

    def _stop_bridge(self) -> None:
        bridge, self._bridge = self._bridge, None
        if bridge is not None:
            try:
                bridge.statusChanged.disconnect()
                bridge.connectionLost.disconnect()
            except (TypeError, RuntimeError):
                pass
            bridge.stop()
            bridge.wait(1500)

    def _notify_from_engine(self, title: str, body: str) -> None:
        # Chamado de uma thread do motor; emite sinal para a GUI.
        self._signals.notificationRequested.emit(title, body)

    def _show_notification(self, title: str, body: str) -> None:
        if not self.config.notifications:
            return
        if notify_send_available():
            icon = "input-mouse" if "conectado" in title.casefold() and "desconectado" not in title.casefold() else "input-touchpad"
            send_desktop_notification(title, body, icon=icon)
        elif self.tray is not None:
            self.tray.showMessage(title, body, make_app_icon(badge_color_for_status(self._status)), 5000)

    # -- Status ---------------------------------------------------------------
    def _waiting_status(self, detail: str) -> dict[str, Any]:
        return {
            "state": "starting",
            "tone": "neutral",
            "headline": "Iniciando…",
            "detail": detail,
            "automation_enabled": self.config.automation_enabled,
            "forced_reenable": False,
            "can_force_enable": False,
            "mouse_present": False,
            "active_mouse_count": 0,
            "ignored_mouse_count": 0,
            "touchpad_count": 0,
            "touchpad_enabled": True,
            "desired_touchpad_enabled": True,
            "devices": [],
            "device_count": 0,
            "backend": "starting",
            "backend_label": "Verificando ambiente…",
            "error": None,
            "running": False,
        }

    def _error_status(self, message: str) -> dict[str, Any]:
        status = self._waiting_status(message)
        status.update({"state": "error", "tone": "danger", "headline": "Não foi possível iniciar o monitoramento", "error": message})
        return status

    def _apply_status(self, status: dict[str, Any]) -> None:
        if not isinstance(status, dict):
            return
        self._status = status
        p = palette(self.dark)
        tone = str(status.get("tone") or "neutral")
        bg, fg = tone_colors(tone, self.dark)

        _set_property(self.status_icon, "tone", tone)
        self.status_icon.setPixmap(make_icon(status_icon_name(status), fg, 28).pixmap(28, 28))
        self.status_headline.setText(str(status.get("headline") or ""))
        self.status_detail.setText(str(status.get("detail") or ""))
        self.backend_pill.setText(str(status.get("backend_label") or "—"))

        error = status.get("error")
        if error:
            self.error_text.setText(str(error))
            self.error_banner.setVisible(True)
        else:
            self.error_banner.setVisible(False)

        active_mode = self._mode in {"daemon", "embedded"} and status.get("state") != "starting"
        self.auto_switch.setEnabled(active_mode)
        self.auto_switch.set_checked_silently(bool(status.get("automation_enabled", True)))
        self.switch_state.setText("Ligada" if status.get("automation_enabled", True) else "Desligada")
        self.refresh_button.setEnabled(active_mode)

        forced = bool(status.get("forced_reenable"))
        self.force_button.setEnabled(bool(status.get("can_force_enable")) and active_mode)
        self.force_button.setText("Touchpad reativado manualmente" if forced else "Forçar reativação do touchpad")
        if forced:
            tip = "O touchpad já foi reativado manualmente; uma nova mudança de dispositivos reaplica a automação."
        elif not active_mode:
            tip = "Aguardando o serviço de automação."
        elif status.get("error"):
            tip = "Resolva o erro de controle do touchpad antes de forçar a reativação."
        elif not status.get("automation_enabled", True):
            tip = "Ative a automação para usar este botão."
        elif not status.get("mouse_present"):
            tip = "O touchpad já está ativo — nenhum mouse ativo conectado."
        elif not status.get("touchpad_count"):
            tip = "Nenhum touchpad foi detectado neste sistema."
        else:
            tip = "Reativa o touchpad agora, mesmo com um mouse conectado."
        self.force_button.setToolTip(tip)

        devices = status.get("devices") if isinstance(status.get("devices"), list) else []
        self.count_pill.setText(str(len(devices)))
        self._rebuild_devices(devices)
        self._sync_tray(status)

    def _rebuild_devices(self, devices: list[dict[str, Any]]) -> None:
        while self.device_layout.count():
            item = self.device_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if not devices:
            empty = QLabel("Nenhum mouse ou touchpad detectado no momento.")
            empty.setObjectName("emptyText")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            self.device_layout.addWidget(empty)
            self.device_layout.addStretch(1)
            return
        for device in devices:
            self.device_layout.addWidget(self._make_device_row(device))
        self.device_layout.addStretch(1)

    def _make_device_row(self, device: dict[str, Any]) -> QFrame:
        p = palette(self.dark)
        row = QFrame()
        row.setObjectName("deviceRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(12)

        kind = str(device.get("kind") or "mouse")
        ignored = bool(device.get("ignored"))
        icon_tile = QLabel()
        icon_tile.setObjectName("deviceIconTile")
        icon_tile.setFixedSize(42, 42)
        icon_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _set_property(icon_tile, "kind", "touchpad" if kind == "touchpad" else "mouse")
        if ignored:
            icon_color = p["text_muted"]
        elif kind == "touchpad":
            icon_color = tone_colors("warning", self.dark)[1]
        else:
            icon_color = tone_colors("accent", self.dark)[1]
        icon_tile.setPixmap(make_icon("touchpad" if kind == "touchpad" else "mouse", icon_color, 22).pixmap(22, 22))
        layout.addWidget(icon_tile)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        name = str(device.get("name") or "Dispositivo sem nome")
        name_label = QLabel(name)
        name_label.setObjectName("deviceName")
        name_label.setToolTip(name)
        name_label.setMinimumWidth(0)
        name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        subtitle = QLabel(str(device.get("subtitle") or ""))
        subtitle.setObjectName("deviceSubtitle")
        text_box.addWidget(name_label)
        text_box.addWidget(subtitle)
        layout.addLayout(text_box, 1)

        type_pill = QLabel(str(device.get("type_label") or ""))
        type_pill.setObjectName("typePill")
        _set_property(type_pill, "kind", "touchpad" if kind == "touchpad" else "mouse")
        type_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(type_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        status_label = str(device.get("status_label") or "")
        status_tone = {
            "Ativo": "active",
            "Ignorado": "ignored",
            "Desativado": "disabled",
            "Estado desconhecido": "unknown",
        }.get(status_label, "ignored")
        status_pill = QLabel(status_label)
        status_pill.setObjectName("statusPill")
        _set_property(status_pill, "tone", status_tone)
        status_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(status_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        if kind == "mouse":
            action = QPushButton("Usar novamente" if ignored else "Ignorar")
            action.setObjectName("rowAction")
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            action.setToolTip(
                "Remover este dispositivo da lista de ignorados." if ignored
                else "Não desativar o touchpad quando este mouse estiver conectado."
            )
            action.clicked.connect(lambda _checked=False, n=name, ign=ignored: self._toggle_ignore(n, not ign))
            layout.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _sync_tray(self, status: dict[str, Any]) -> None:
        tray = self.tray
        if tray is None:
            return
        tray.setIcon(make_app_icon(badge_color_for_status(status)))
        tray.setToolTip(f"{APP_NAME}\n{status.get('headline', '')}")
        active_mode = self._mode in {"daemon", "embedded"} and status.get("state") != "starting"
        if self.tray_auto_action is not None:
            self._syncing_tray = True
            try:
                self.tray_auto_action.setChecked(bool(status.get("automation_enabled", True)))
                self.tray_auto_action.setEnabled(active_mode)
            finally:
                self._syncing_tray = False
        if self.tray_force_action is not None:
            self.tray_force_action.setEnabled(bool(status.get("can_force_enable")) and active_mode)
            self.tray_force_action.setText(
                "Touchpad reativado manualmente" if status.get("forced_reenable") else "Forçar reativação do touchpad"
            )

    # -- Ações ----------------------------------------------------------------
    def _on_switch_toggled(self, checked: bool) -> None:
        if self._syncing_switch:
            return
        self._set_automation(bool(checked))

    def _on_tray_toggle_automation(self, checked: bool) -> None:
        if self._syncing_tray:
            return
        self._set_automation(bool(checked))

    def _set_automation(self, enabled: bool) -> None:
        if self._mode not in {"daemon", "embedded"}:
            self._apply_status(self._status or self._waiting_status("Aguardando o serviço…"))
            return
        new_config = self._config_with(automation_enabled=enabled)
        self._commit_config(new_config, sync_autostart=False)

    def _config_with(self, **changes: Any) -> Config:
        data = self.config.to_dict()
        data.pop("version", None)
        data.update(changes)
        return Config.from_dict(data)

    def _toggle_ignore(self, device_name: str, ignore: bool) -> None:
        patterns = list(self.config.ignored_devices)
        if ignore:
            if not is_device_ignored(device_name, "", patterns):
                patterns.append(device_name)
        else:
            patterns = [pat for pat in patterns if not is_device_ignored(device_name, "", [pat])]
        self._commit_config(self._config_with(ignored_devices=patterns), sync_autostart=False)

    def _commit_config(self, new_config: Config, sync_autostart: bool = True) -> bool:
        new = new_config.normalized()
        old_autostart = self.config.autostart
        if sync_autostart and new.autostart != old_autostart:
            try:
                set_autostart(new.autostart)
            except OSError as exc:
                log.error("Falha ao alterar autostart: %s", exc)
                self._show_error(f"Não foi possível alterar o autostart: {exc}")
                new.autostart = old_autostart
        self.config = new
        try:
            save_config(new)
        except OSError as exc:
            log.error("Falha ao salvar configuração: %s", exc)
            self._show_error(f"Não foi possível salvar a configuração em ~/.config/{APP_ID}/config.json: {exc}")
            return False

        if self._mode == "daemon":
            try:
                status = self._client.reload_config()
                self._apply_status(status)
            except (DaemonUnavailable, DaemonRequestError) as exc:
                log.error("Falha ao recarregar configuração no daemon: %s", exc)
                self._show_error(f"Não foi possível aplicar a configuração no serviço: {exc}")
                self._on_bridge_lost()
                return False
        elif self._mode == "embedded" and self._engine is not None:
            try:
                status = self._engine.update_config(new)
                self._apply_status(status)
            except Exception as exc:
                log.exception("Falha ao atualizar o motor integrado")
                self._show_error(f"Não foi possível aplicar a configuração: {exc}")
                return False
        else:
            self._apply_status(self._status or self._waiting_status("Aguardando o serviço…"))
        return True

    def _on_force_clicked(self) -> None:
        if self._mode == "daemon":
            try:
                status = self._client.force_enable()
                self._apply_status(status)
            except (DaemonUnavailable, DaemonRequestError) as exc:
                log.error("Falha ao forçar reativação via daemon: %s", exc)
                self._show_error(f"Não foi possível forçar a reativação do touchpad: {exc}")
                if isinstance(exc, DaemonUnavailable):
                    self._on_bridge_lost()
        elif self._mode == "embedded" and self._engine is not None:
            try:
                self._apply_status(self._engine.force_enable())
            except Exception as exc:
                log.exception("Falha ao forçar reativação")
                self._show_error(f"Não foi possível forçar a reativação do touchpad: {exc}")

    def _refresh_devices(self) -> None:
        if self._mode == "daemon":
            try:
                self._apply_status(self._client.refresh())
            except (DaemonUnavailable, DaemonRequestError) as exc:
                self._show_error(f"Não foi possível atualizar os dispositivos: {exc}")
                if isinstance(exc, DaemonUnavailable):
                    self._on_bridge_lost()
        elif self._mode == "embedded" and self._engine is not None:
            try:
                self._apply_status(self._engine.refresh())
            except Exception as exc:
                self._show_error(f"Não foi possível atualizar os dispositivos: {exc}")

    def _open_settings(self) -> None:
        detected = [str(d.get("name")) for d in (self._status or {}).get("devices", []) if d.get("kind") == "mouse"]
        dialog = SettingsDialog(self, self.config, detected)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._commit_config(dialog.result_config())

    def _reconcile_autostart_state(self) -> None:
        """Mantém config e arquivo XDG de autostart coerentes no início."""
        actual = is_autostart_enabled()
        if self.config.autostart and not actual:
            try:
                write_autostart()
            except OSError as exc:
                log.warning("Não foi possível recriar o autostart: %s", exc)
                self.config.autostart = False
        elif actual and not self.config.autostart:
            self.config.autostart = True
        try:
            save_config(self.config)
        except OSError:
            pass

    def _show_error(self, message: str) -> None:
        if self.isVisible():
            QMessageBox.warning(self, APP_NAME, message)
        elif self.tray is not None:
            self.tray.showMessage(APP_NAME, message, QSystemTrayIcon.MessageIcon.Warning, 6000)

    # -- Bandeja / janela -----------------------------------------------------
    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self._quitting:
            event.accept()
            return
        if self.tray is not None and self.tray_available:
            event.ignore()
            self.hide()
            if not self._tray_notice_shown:
                self._tray_notice_shown = True
                self.tray.showMessage(
                    APP_NAME,
                    "O aplicativo continua em execução na bandeja do sistema.",
                    make_app_icon(),
                    3500,
                )
            return
        self._quitting = True
        self._shutdown()
        event.accept()
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)

    def _quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        if self._mode == "daemon":
            try:
                self._client.shutdown()
                log.info("Daemon encerrado a pedido da GUI.")
            except (DaemonUnavailable, DaemonRequestError) as exc:
                log.warning("Não foi possível encerrar o daemon: %s", exc)
        self._shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._retry_timer.stop()
        self._stop_bridge()
        engine, self._engine = self._engine, None
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                log.exception("Erro ao encerrar o motor integrado")
        lock, self._engine_lock = self._engine_lock, None
        if lock is not None:
            lock.release()
        if self.tray is not None:
            self.tray.hide()


# -- Ponto de entrada da GUI --------------------------------------------------
def run_gui(force_minimized: bool = False) -> int:
    """Inicia o QApplication, trava instância única e exibe a janela."""
    runtime_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setWindowIcon(make_app_icon())

    gui_lock = QLockFile(str(runtime_dir() / "gui.lock"))
    gui_lock.setStaleLockTime(0)
    if not gui_lock.tryLock(100):
        QMessageBox.information(
            None,
            APP_NAME,
            "O Touchpad Auto Disable já está em execução.\n"
            "Use o ícone na bandeja do sistema para abrir a janela.",
        )
        return 0

    config = load_config()
    window = MainWindow(config=config)
    window.start_backend()
    if not ((config.start_minimized or force_minimized) and window.tray_available):
        window.show()
    else:
        log.info("Iniciado minimizado na bandeja (config.start_minimized=%s).", config.start_minimized)

    # Encerramento gracioso em SIGINT/SIGTERM (restaura o touchpad no modo integrado).
    _install_signal_handlers(app, window)
    exit_code = app.exec()
    window._shutdown()
    gui_lock.unlock()
    return int(exit_code)


def _install_signal_handlers(app: QApplication, window: MainWindow) -> None:
    import signal

    from PyQt6.QtCore import QSocketNotifier

    try:
        read_fd, write_fd = os.pipe()
        os.set_blocking(read_fd, False)
        os.set_blocking(write_fd, False)
        signal.set_wakeup_fd(write_fd, warn_on_full_buffer=False)

        def _noop(_signum: int, _frame: Any) -> None:
            pass

        signal.signal(signal.SIGINT, _noop)
        signal.signal(signal.SIGTERM, _noop)
        notifier = QSocketNotifier(read_fd, QSocketNotifier.Type.Read, app)

        def _on_signal() -> None:
            try:
                os.read(read_fd, 1024)
            except OSError:
                pass
            window._quit_app()

        notifier.activated.connect(_on_signal)
        window._signal_notifier = notifier  # type: ignore[attr-defined]
        window._signal_fds = (read_fd, write_fd)  # type: ignore[attr-defined]
    except (OSError, ValueError, AttributeError) as exc:  # pragma: no cover
        log.debug("Não foi possível instalar handlers de sinal via fd: %s", exc)
