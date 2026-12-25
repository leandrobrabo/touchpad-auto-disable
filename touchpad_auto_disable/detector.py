"""Detecção de mouses e touchpads via udev (pyudev), orientada a eventos.

Nenhum polling de dispositivos é feito: o monitor udev bloqueia em ``poll()``
até que o kernel entregue um evento de entrada (add/remove/change).
"""
from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

log = logging.getLogger(__name__)

KIND_MOUSE = "mouse"
KIND_TOUCHPAD = "touchpad"

# Flags udev que indicam aparelhos que NÃO devem ser tratados como mouse.
_NON_MOUSE_FLAGS = (
    "ID_INPUT_TOUCHSCREEN",
    "ID_INPUT_TABLET",
    "ID_INPUT_TABLET_PAD",
    "ID_INPUT_POINTINGSTICK",
    "ID_INPUT_JOYSTICK",
    "ID_INPUT_ACCELEROMETER",
)

_EVENT_NAME_RE = re.compile(r"^event\d+$")


class DetectorUnavailableError(RuntimeError):
    """pyudev ausente ou monitor udev inacessível."""


@dataclass(frozen=True)
class InputDevice:
    """Um nó de evento (/dev/input/eventX) relevante para o aplicativo."""

    id: str
    name: str
    kind: str  # "mouse" | "touchpad"
    path: str = ""
    sys_path: str = ""
    bus: str = "unknown"
    vendor_id: str = ""
    product_id: str = ""

    @property
    def is_mouse(self) -> bool:
        return self.kind == KIND_MOUSE

    @property
    def is_touchpad(self) -> bool:
        return self.kind == KIND_TOUCHPAD


@dataclass(frozen=True)
class DeviceSnapshot:
    """Fotografia imutável dos dispositivos detectados em um instante."""

    mice: tuple[InputDevice, ...] = field(default_factory=tuple)
    touchpads: tuple[InputDevice, ...] = field(default_factory=tuple)

    @classmethod
    def from_devices(cls, devices: Iterable[InputDevice]) -> "DeviceSnapshot":
        mice = sorted((d for d in devices if d.kind == KIND_MOUSE), key=lambda d: (d.name.casefold(), d.id))
        pads = sorted((d for d in devices if d.kind == KIND_TOUCHPAD), key=lambda d: (d.name.casefold(), d.id))
        return cls(tuple(mice), tuple(pads))

    @property
    def all(self) -> tuple[InputDevice, ...]:
        return self.mice + self.touchpads

    @property
    def signature(self) -> tuple[tuple[str, str, str, str], ...]:
        """Assinatura estável para saber se algo relevante mudou."""
        return tuple((d.id, d.kind, d.name, d.bus) for d in self.all)


def _flag(props: Mapping[str, Any], key: str) -> bool:
    return str(props.get(key, "")).strip() == "1"


def classify_properties(props: Mapping[str, Any]) -> str | None:
    """Classifica um dispositivo de entrada como mouse, touchpad ou None.

    Touchpads são identificados por ``ID_INPUT_TOUCHPAD=1`` e nunca contam como
    mouse, mesmo que também carreguem ``ID_INPUT_MOUSE=1``. Trackpoints,
    touchscreens, mesas digitalizadoras e joysticks são excluídos.
    """
    if _flag(props, "ID_INPUT_TOUCHPAD"):
        return KIND_TOUCHPAD
    if _flag(props, "ID_INPUT_MOUSE"):
        if any(_flag(props, flag) for flag in _NON_MOUSE_FLAGS):
            return None
        return KIND_MOUSE
    return None


def normalize_bus(raw_bus: str, sys_path: str = "") -> str:
    bus = (raw_bus or "").strip().lower()
    if bus in {"usb", "bluetooth"}:
        return bus
    if bus in {"i8042", "i2c", "ps2", "serio", "acpi", "platform", "pci", "spi", "amba", "hid"}:
        return "internal"
    if bus == "virtual":
        return "virtual"
    lower_path = (sys_path or "").lower()
    if "/usb" in lower_path or "usb:" in lower_path:
        return "usb"
    if "bluetooth" in lower_path or "hci" in lower_path:
        return "bluetooth"
    return bus or "unknown"


def _strip_quotes(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1]
    return " ".join(text.split())


def _read_sysfs_name(devpath: str) -> str:
    if not devpath:
        return ""
    candidates = [Path("/sys" + devpath) / "device" / "name", Path("/sys" + devpath) / "name"]
    for candidate in candidates:
        try:
            return _strip_quotes(candidate.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return ""


def resolve_name(device: Any, props: Mapping[str, Any]) -> str:
    """Obtém o nome legível: propriedades udev, dispositivo pai ou sysfs."""
    direct = _strip_quotes(props.get("NAME"))
    if direct:
        return direct
    parent_name = ""
    find_parent = getattr(device, "find_parent", None)
    if callable(find_parent):
        try:
            parent = find_parent("input")
        except Exception:  # pragma: no cover - proteção contra implementações exóticas
            parent = None
        if parent is not None:
            parent_props = getattr(parent, "properties", {}) or {}
            parent_name = _strip_quotes(parent_props.get("NAME") or parent_props.get("ID_MODEL_FROM_DATABASE"))
    if parent_name:
        return parent_name
    sysfs = _read_sysfs_name(str(props.get("DEVPATH") or getattr(device, "sys_path", "") or ""))
    if sysfs:
        return sysfs
    model = _strip_quotes(props.get("ID_MODEL_FROM_DATABASE") or props.get("ID_MODEL"))
    if model:
        return model.replace("_", " ")
    return str(getattr(device, "sys_name", "") or props.get("DEVNAME") or "Dispositivo desconhecido")


def device_from_udev(device: Any) -> InputDevice | None:
    """Converte um Device do pyudev em InputDevice (ou None se irrelevante)."""
    props = dict(getattr(device, "properties", {}) or {})
    device_node = getattr(device, "device_node", None) or props.get("DEVNAME") or ""
    sys_name = str(getattr(device, "sys_name", "") or "")
    if not device_node:
        return None
    base = os.path.basename(str(device_node))
    if not (_EVENT_NAME_RE.match(base) or _EVENT_NAME_RE.match(sys_name)):
        return None
    kind = classify_properties(props)
    if kind is None:
        return None
    sys_path = str(getattr(device, "sys_path", "") or props.get("DEVPATH") or device_node)
    return InputDevice(
        id=sys_path,
        name=resolve_name(device, props),
        kind=kind,
        path=str(device_node),
        sys_path=sys_path,
        bus=normalize_bus(str(props.get("ID_BUS", "")), sys_path),
        vendor_id=str(props.get("ID_VENDOR_ID", "") or ""),
        product_id=str(props.get("ID_MODEL_ID", "") or ""),
    )


class UdevDetector:
    """Monitora eventos udev do subsistema ``input`` em uma thread dedicada."""

    def __init__(self) -> None:
        self._context: Any = None
        self._monitor: Any = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._devices: dict[str, InputDevice] = {}
        self._callback: Callable[[DeviceSnapshot], None] | None = None
        self._running = False

    # -- API pública ---------------------------------------------------------
    def start(self, callback: Callable[[DeviceSnapshot], None]) -> DeviceSnapshot:
        """Faz a varredura inicial, registra o callback e inicia o monitor."""
        if self._running:
            raise RuntimeError("O detector já está em execução.")
        try:
            import pyudev  # import tardio para permitir testar o módulo sem pyudev
        except ImportError as exc:
            raise DetectorUnavailableError(
                "A biblioteca Python 'pyudev' não está instalada. "
                "Instale o pacote python3-pyudev (Debian/Ubuntu), python3-pyudev (Fedora) "
                "ou python-pyudev (Arch)."
            ) from exc

        self._callback = callback
        try:
            self._context = pyudev.Context()
            monitor = pyudev.Monitor.from_netlink(self._context)
            monitor.filter_by(subsystem="input")
            monitor.start()
        except Exception as exc:
            raise DetectorUnavailableError(
                f"Não foi possível iniciar o monitor udev: {exc}. Verifique se o sistema usa udev/eudev e se há acesso a /run/udev."
            ) from exc
        self._monitor = monitor
        self._stop_event.clear()
        self._devices = self._enumerate()
        self._running = True

        # Entrega o estado inicial de forma síncrona antes de disparar a thread.
        self._emit()
        self._thread = threading.Thread(target=self._loop, name="udev-detector", daemon=True)
        self._thread.start()
        return self.snapshot()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        monitor, self._monitor = self._monitor, None
        if monitor is not None:
            try:
                monitor.close()
            except Exception:  # pragma: no cover
                pass
        self._thread = None

    def snapshot(self) -> DeviceSnapshot:
        with self._lock:
            return DeviceSnapshot.from_devices(self._devices.values())

    def refresh(self) -> DeviceSnapshot:
        """Reenumera os dispositivos (útil após suspensão/retomada)."""
        if not self._running or self._context is None:
            return self.snapshot()
        fresh = self._enumerate()
        with self._lock:
            changed = fresh != self._devices
            self._devices = fresh
        if changed:
            self._emit()
        return self.snapshot()

    @property
    def running(self) -> bool:
        return self._running

    # -- Internos ------------------------------------------------------------
    def _enumerate(self) -> dict[str, InputDevice]:
        found: dict[str, InputDevice] = {}
        try:
            for device in self._context.list_devices(subsystem="input"):
                info = device_from_udev(device)
                if info is not None:
                    found[info.id] = info
        except Exception as exc:
            log.warning("Falha ao enumerar dispositivos de entrada: %s", exc)
        return found

    def _emit(self) -> None:
        snap = self.snapshot()
        callback = self._callback
        if callback is None:
            return
        try:
            callback(snap)
        except Exception:
            log.exception("Erro no callback do detector")

    def _handle_event(self, device: Any) -> None:
        action = str(getattr(device, "action", "") or "").lower()
        props = dict(getattr(device, "properties", {}) or {})
        sys_path = str(getattr(device, "sys_path", "") or props.get("DEVPATH") or "")
        changed = False
        if action == "remove":
            with self._lock:
                if sys_path and self._devices.pop(sys_path, None) is not None:
                    changed = True
        elif action in {"add", "change"}:
            info = device_from_udev(device)
            with self._lock:
                if info is not None:
                    if self._devices.get(info.id) != info:
                        self._devices[info.id] = info
                        changed = True
                elif sys_path and self._devices.pop(sys_path, None) is not None:
                    # Dispositivo deixou de ser mouse/touchpad (ex.: mudança de propriedades).
                    changed = True
        if changed:
            log.info("Evento udev '%s' processado; dispositivos: %s", action, self.snapshot().signature)
            self._emit()

    def _loop(self) -> None:
        monitor = self._monitor
        while not self._stop_event.is_set() and monitor is not None:
            try:
                device = monitor.poll(timeout=0.25)
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                log.warning("Erro no monitor udev: %s", exc)
                self._stop_event.wait(0.5)
                continue
            if device is None:
                continue
            try:
                self._handle_event(device)
            except Exception:
                log.exception("Falha ao processar evento udev")
