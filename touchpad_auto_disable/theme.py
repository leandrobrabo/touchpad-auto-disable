"""Paletas, folha de estilo (QSS) e ícones vetoriais desenhados com QPainter."""
from __future__ import annotations

from string import Template
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

LIGHT: dict[str, str] = {
    "bg": "#F3F5FA",
    "surface": "#FFFFFF",
    "surface_alt": "#F8FAFC",
    "surface_hover": "#F1F5F9",
    "text": "#111827",
    "text_muted": "#667085",
    "text_subtle": "#98A2B3",
    "border": "#E4E7EC",
    "border_strong": "#CBD5E1",
    "accent": "#4F46E5",
    "accent_hover": "#4338CA",
    "accent_pressed": "#3730A3",
    "accent_soft": "#EEF2FF",
    "accent_text": "#4338CA",
    "on_accent": "#FFFFFF",
    "success": "#0E9F6E",
    "success_soft": "#E7F8F1",
    "success_text": "#087454",
    "warning": "#D97706",
    "warning_soft": "#FEF3C7",
    "warning_text": "#92400E",
    "danger": "#DC2626",
    "danger_soft": "#FEE2E2",
    "danger_text": "#991B1B",
    "neutral": "#64748B",
    "neutral_soft": "#EEF2F6",
    "neutral_text": "#475569",
    "switch_off": "#CBD5E1",
    "switch_knob": "#FFFFFF",
    "scroll": "#CBD5E1",
    "scroll_hover": "#94A3B8",
    "selection": "#E0E7FF",
}

DARK: dict[str, str] = {
    "bg": "#0B101B",
    "surface": "#141B2D",
    "surface_alt": "#1A2338",
    "surface_hover": "#212C45",
    "text": "#F3F6FC",
    "text_muted": "#9AA8C0",
    "text_subtle": "#6B7A94",
    "border": "#263149",
    "border_strong": "#36435F",
    "accent": "#818CF8",
    "accent_hover": "#A5B4FC",
    "accent_pressed": "#6366F1",
    "accent_soft": "#1E2749",
    "accent_text": "#C7D2FE",
    "on_accent": "#0B1020",
    "success": "#34D399",
    "success_soft": "#112E2A",
    "success_text": "#6EE7B7",
    "warning": "#FBBF24",
    "warning_soft": "#33270F",
    "warning_text": "#FCD34D",
    "danger": "#F87171",
    "danger_soft": "#3A1A20",
    "danger_text": "#FCA5A5",
    "neutral": "#94A3B8",
    "neutral_soft": "#1E293B",
    "neutral_text": "#CBD5E1",
    "switch_off": "#3A4763",
    "switch_knob": "#F8FAFC",
    "scroll": "#36435F",
    "scroll_hover": "#4B5B7A",
    "selection": "#312E81",
}


def palette(dark: bool) -> dict[str, str]:
    return DARK if dark else LIGHT


def tone_colors(tone: str, dark: bool) -> tuple[str, str]:
    """Retorna (cor de fundo suave, cor de destaque) para um tom semântico."""
    p = palette(dark)
    mapping = {
        "accent": ("accent_soft", "accent"),
        "success": ("success_soft", "success"),
        "warning": ("warning_soft", "warning"),
        "danger": ("danger_soft", "danger"),
        "neutral": ("neutral_soft", "neutral"),
    }
    bg_key, fg_key = mapping.get(tone, mapping["neutral"])
    return p[bg_key], p[fg_key]


_QSS = Template(
    """
* { outline: 0; }
QWidget#root { background-color: $bg; color: $text; }
QWidget { color: $text; font-size: 13px; }
QLabel { background: transparent; }

QFrame#headerIcon {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 $accent, stop:1 $accent_hover);
    border-radius: 16px;
}
QLabel#appTitle { font-size: 22px; font-weight: 700; color: $text; }
QLabel#appSubtitle { font-size: 13px; color: $text_muted; }
QLabel#backendPill {
    background-color: $surface; color: $text_muted; border: 1px solid $border;
    border-radius: 14px; padding: 6px 12px; font-size: 12px; font-weight: 600;
}
QPushButton#iconButton {
    background-color: $surface; border: 1px solid $border; border-radius: 12px;
    min-width: 40px; min-height: 40px; max-width: 40px; max-height: 40px;
}
QPushButton#iconButton:hover { background-color: $surface_hover; border-color: $border_strong; }
QPushButton#iconButton:pressed { background-color: $selection; }

QFrame#statusCard {
    background-color: $surface; border: 1px solid $border; border-radius: 18px;
}
QLabel#statusIcon { border-radius: 30px; min-width: 60px; max-width: 60px; min-height: 60px; max-height: 60px; }
QLabel#statusIcon[tone="accent"] { background-color: $accent_soft; }
QLabel#statusIcon[tone="success"] { background-color: $success_soft; }
QLabel#statusIcon[tone="warning"] { background-color: $warning_soft; }
QLabel#statusIcon[tone="danger"] { background-color: $danger_soft; }
QLabel#statusIcon[tone="neutral"] { background-color: $neutral_soft; }
QLabel#statusHeadline { font-size: 19px; font-weight: 700; color: $text; }
QLabel#statusDetail { font-size: 13px; color: $text_muted; }
QLabel#switchLabel { font-size: 13px; font-weight: 600; color: $text; }
QLabel#switchState { font-size: 11px; color: $text_muted; }
QFrame#switchDivider { background-color: $border; max-width: 1px; min-width: 1px; }

QFrame#errorBanner { background-color: $danger_soft; border: 1px solid $danger; border-radius: 12px; }
QLabel#errorText { color: $danger_text; font-size: 12px; font-weight: 500; }

QLabel#sectionTitle { font-size: 15px; font-weight: 700; color: $text; }
QLabel#countPill {
    background-color: $surface; color: $text_muted; border: 1px solid $border;
    border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 700;
}
QScrollArea#deviceScroll { background: transparent; border: none; }
QWidget#deviceContainer { background: transparent; }
QFrame#deviceRow {
    background-color: $surface; border: 1px solid $border; border-radius: 14px;
}
QFrame#deviceRow:hover { background-color: $surface_alt; border-color: $border_strong; }
QLabel#deviceIconTile { border-radius: 11px; min-width: 42px; max-width: 42px; min-height: 42px; max-height: 42px; }
QLabel#deviceIconTile[kind="mouse"] { background-color: $accent_soft; }
QLabel#deviceIconTile[kind="touchpad"] { background-color: $warning_soft; }
QLabel#deviceName { font-size: 13px; font-weight: 600; color: $text; }
QLabel#deviceSubtitle { font-size: 11px; color: $text_subtle; }
QLabel#typePill {
    background-color: $neutral_soft; color: $neutral_text; border-radius: 10px;
    padding: 4px 10px; font-size: 11px; font-weight: 600;
}
QLabel#typePill[kind="touchpad"] { background-color: $warning_soft; color: $warning_text; }
QLabel#statusPill { border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 700; }
QLabel#statusPill[tone="active"] { background-color: $success_soft; color: $success_text; }
QLabel#statusPill[tone="ignored"] { background-color: $neutral_soft; color: $neutral_text; }
QLabel#statusPill[tone="disabled"] { background-color: $accent_soft; color: $accent_text; }
QLabel#statusPill[tone="unknown"] { background-color: $warning_soft; color: $warning_text; }
QPushButton#rowAction {
    background-color: transparent; color: $text_muted; border: 1px solid $border;
    border-radius: 9px; padding: 5px 10px; font-size: 11px; font-weight: 600;
}
QPushButton#rowAction:hover { background-color: $surface_hover; color: $text; border-color: $border_strong; }
QLabel#emptyText { color: $text_muted; font-size: 13px; padding: 26px 12px; }

QPushButton#primaryButton {
    background-color: $accent; color: $on_accent; border: none; border-radius: 11px;
    padding: 11px 20px; font-size: 13px; font-weight: 700;
}
QPushButton#primaryButton:hover { background-color: $accent_hover; }
QPushButton#primaryButton:pressed { background-color: $accent_pressed; }
QPushButton#primaryButton:disabled { background-color: $neutral_soft; color: $text_subtle; }
QPushButton#secondaryButton {
    background-color: $surface; color: $text; border: 1px solid $border; border-radius: 11px;
    padding: 10px 16px; font-size: 13px; font-weight: 600;
}
QPushButton#secondaryButton:hover { background-color: $surface_hover; border-color: $border_strong; }
QPushButton#secondaryButton:disabled { color: $text_subtle; background-color: $surface_alt; }
QLabel#footerHint { color: $text_subtle; font-size: 11px; }

QDialog#settingsDialog { background-color: $bg; }
QLabel#dialogTitle { font-size: 19px; font-weight: 700; }
QLabel#dialogSubtitle { color: $text_muted; font-size: 12px; }
QFrame#settingsCard { background-color: $surface; border: 1px solid $border; border-radius: 14px; }
QLabel#fieldLabel { font-weight: 600; }
QLabel#fieldHint { color: $text_muted; font-size: 11px; }
QCheckBox { spacing: 10px; font-size: 13px; }
QCheckBox::indicator { width: 18px; height: 18px; }
QSpinBox, QLineEdit {
    background-color: $surface_alt; color: $text; border: 1px solid $border;
    border-radius: 9px; padding: 7px 10px; selection-background-color: $accent; selection-color: $on_accent;
}
QSpinBox:focus, QLineEdit:focus { border-color: $accent; }
QSpinBox::up-button, QSpinBox::down-button { width: 18px; border: none; background: transparent; }
QListWidget {
    background-color: $surface_alt; color: $text; border: 1px solid $border; border-radius: 10px;
    padding: 4px; outline: 0;
}
QListWidget::item { padding: 7px 8px; border-radius: 6px; }
QListWidget::item:selected { background-color: $selection; color: $text; }
QPushButton#smallButton {
    background-color: $surface_alt; color: $text; border: 1px solid $border;
    border-radius: 9px; padding: 7px 12px; font-weight: 600;
}
QPushButton#smallButton:hover { background-color: $surface_hover; border-color: $border_strong; }
QPushButton#smallButton:disabled { color: $text_subtle; }

QMenu {
    background-color: $surface; color: $text; border: 1px solid $border;
    border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 7px 24px 7px 12px; border-radius: 7px; }
QMenu::item:selected { background-color: $accent_soft; color: $accent_text; }
QMenu::item:disabled { color: $text_subtle; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }
QToolTip { background-color: $surface; color: $text; border: 1px solid $border_strong; padding: 5px 7px; border-radius: 6px; }

QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll; min-height: 28px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: $scroll_hover; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }

QMessageBox { background-color: $surface; }
QMessageBox QLabel { color: $text; }
"""
)


def build_stylesheet(dark: bool) -> str:
    return _QSS.substitute(palette(dark))


# -- Ícones desenhados -------------------------------------------------------
def _new_pixmap(size: int) -> tuple[QPixmap, QPainter]:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    return pix, painter


def _pen(color: str, width: float) -> QPen:
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def make_icon(name: str, color: str, size: int = 22) -> QIcon:
    """Cria ícones monocromáticos nítidos (renderizados em 2x para HiDPI)."""
    scale = 2
    pix = QPixmap(size * scale, size * scale)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(size * scale / 24.0, size * scale / 24.0)
    pen = _pen(color, 1.9)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "mouse":
        painter.drawRoundedRect(QRectF(7.0, 2.6, 10.0, 18.8), 5.0, 5.0)
        painter.drawLine(QPointF(7.0, 9.4), QPointF(17.0, 9.4))
        painter.drawLine(QPointF(12.0, 5.6), QPointF(12.0, 7.6))
    elif name == "touchpad":
        painter.drawRoundedRect(QRectF(2.6, 4.2, 18.8, 15.6), 3.2, 3.2)
        painter.drawLine(QPointF(2.6, 15.0), QPointF(21.4, 15.0))
        painter.drawLine(QPointF(12.0, 15.0), QPointF(12.0, 19.8))
    elif name == "gear":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.save()
        painter.translate(12.0, 12.0)
        for index in range(8):
            painter.save()
            painter.rotate(index * 45.0)
            painter.drawRoundedRect(QRectF(-1.55, -9.2, 3.1, 4.6), 1.1, 1.1)
            painter.restore()
        painter.drawEllipse(QPointF(0.0, 0.0), 5.8, 5.8)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.drawEllipse(QPointF(0.0, 0.0), 2.45, 2.45)
        painter.restore()
    elif name == "power":
        painter.drawArc(QRectF(4.2, 4.2, 15.6, 15.6), 120 * 16, -300 * 16)
        painter.drawLine(QPointF(12.0, 2.6), QPointF(12.0, 11.4))
    elif name == "alert":
        path = QPainterPath()
        path.moveTo(12.0, 3.2)
        path.lineTo(22.0, 20.2)
        path.lineTo(2.0, 20.2)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(12.0, 9.2), QPointF(12.0, 14.2))
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(12.0, 17.2), 1.05, 1.05)
    elif name == "check":
        painter.drawPolyline(QPolygonF([QPointF(4.5, 12.5), QPointF(9.5, 17.5), QPointF(19.5, 6.5)]))
    elif name == "chevron-down":
        painter.drawPolyline(QPolygonF([QPointF(5.5, 9.0), QPointF(12.0, 15.5), QPointF(18.5, 9.0)]))
    elif name == "close":
        painter.drawLine(QPointF(6.0, 6.0), QPointF(18.0, 18.0))
        painter.drawLine(QPointF(18.0, 6.0), QPointF(6.0, 18.0))
    elif name == "refresh":
        painter.drawArc(QRectF(4.0, 4.0, 16.0, 16.0), 40 * 16, 280 * 16)
        painter.drawPolyline(QPolygonF([QPointF(15.0, 3.2), QPointF(19.6, 6.4), QPointF(15.0, 9.6)]))
    elif name == "info":
        painter.drawEllipse(QRectF(3.2, 3.2, 17.6, 17.6))
        painter.drawLine(QPointF(12.0, 11.0), QPointF(12.0, 16.6))
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(12.0, 7.7), 1.05, 1.05)
    elif name == "tray":
        painter.drawRoundedRect(QRectF(2.8, 4.2, 18.4, 12.4), 2.4, 2.4)
        painter.drawLine(QPointF(7.5, 20.0), QPointF(16.5, 20.0))
        painter.drawLine(QPointF(12.0, 16.6), QPointF(12.0, 20.0))
    else:
        painter.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
    painter.end()
    pix.setDevicePixelRatio(float(scale))
    return QIcon(pix)


def draw_app_pixmap(size: int, badge: str | None = None) -> QPixmap:
    """Ícone do aplicativo: quadrado arredondado roxo com um touchpad branco."""
    pix, painter = _new_pixmap(size)
    painter.scale(size / 64.0, size / 64.0)
    gradient = QLinearGradient(0.0, 0.0, 64.0, 64.0)
    gradient.setColorAt(0.0, QColor("#6366F1"))
    gradient.setColorAt(1.0, QColor("#7C3AED"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(2.0, 2.0, 60.0, 60.0), 15.0, 15.0)

    white = QColor("#FFFFFF")
    pen = QPen(white)
    pen.setWidthF(3.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(14.0, 15.0, 36.0, 32.0), 7.0, 7.0)
    painter.drawLine(QPointF(14.0, 36.0), QPointF(50.0, 36.0))
    painter.drawLine(QPointF(32.0, 36.0), QPointF(32.0, 47.0))

    if badge:
        painter.setPen(QPen(QColor("#FFFFFF"), 2.4))
        painter.setBrush(QColor(badge))
        painter.drawEllipse(QPointF(52.0, 52.0), 7.2, 7.2)
    painter.end()
    return pix


def make_app_icon(badge: str | None = None) -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(draw_app_pixmap(size, badge))
    return icon


def badge_color_for_status(status: dict[str, Any] | None) -> str:
    if not status:
        return "#94A3B8"
    state = status.get("state", "")
    if state == "no_mouse":
        return "#34D399"
    if state in {"mouse_connected", "forced", "no_touchpad", "automation_off"}:
        return "#FBBF24"
    if state == "error":
        return "#F87171"
    return "#94A3B8"


def status_icon_name(status: dict[str, Any] | None) -> str:
    if not status:
        return "touchpad"
    state = status.get("state", "")
    if state == "error":
        return "alert"
    if state == "no_touchpad":
        return "touchpad"
    if state == "automation_off":
        return "power"
    if state == "no_mouse":
        return "touchpad"
    return "mouse"
