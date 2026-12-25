"""Motor de automação: combina udev + controle do touchpad + debounce.

Regras:
  * existe pelo menos um mouse ativo (não ignorado)  -> touchpad desativado;
  * nenhum mouse ativo                              -> touchpad ativo;
  * automação desligada                             -> touchpad sempre ativo;
  * "forçar reativação" mantém o touchpad ativo enquanto o conjunto de
    dispositivos não mudar (nova mudança reaplica a automação).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .config import Config, is_device_ignored
from .controller import ControllerError, TouchpadController, create_controller
from .detector import DeviceSnapshot, InputDevice, UdevDetector

log = logging.getLogger(__name__)

StatusCallback = Callable[[dict[str, Any]], None]
Notifier = Callable[[str, str], Any]


def _bus_label(bus: str) -> str:
    return {"usb": "USB", "bluetooth": "Bluetooth", "internal": "Interno", "virtual": "Virtual"}.get(bus, bus.title() or "Desconhecido")


def _join_names(devices: list[InputDevice] | tuple[InputDevice, ...]) -> str:
    names = [d.name for d in devices]
    if len(names) <= 1:
        return names[0] if names else ""
    if len(names) == 2:
        return f"{names[0]} e {names[1]}"
    return ", ".join(names[:-1]) + f" e {names[-1]}"


class AutomationEngine:
    """Serviço de automação reutilizado pela GUI e pelo daemon."""

    def __init__(
        self,
        config: Config | None = None,
        detector: Any | None = None,
        controller: TouchpadController | Any | None = None,
        controller_factory: Callable[[], TouchpadController] | None = None,
        notifier: Notifier | None = None,
    ) -> None:
        self._config = (config or Config()).normalized()
        self._detector = detector
        self._controller = controller
        self._controller_factory = controller_factory or create_controller
        self._notifier = notifier
        self._lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._running = False
        self._starting = False
        self._initialized = False
        self._snapshot = DeviceSnapshot()
        self._forced_reenable = False
        self._touchpad_enabled = True
        self._backend_error: str | None = None
        self._last_error: str | None = None
        self._backend_label = "Indisponível"
        self._last_active: tuple[InputDevice, ...] | None = None
        self._on_status_change: StatusCallback | None = None

    # -- Ciclo de vida -------------------------------------------------------
    def start(self, on_status_change: StatusCallback | None = None) -> None:
        with self._lock:
            if self._running:
                return
            self._on_status_change = on_status_change
            self._running = True
            self._starting = True
            self._initialized = False
            self._forced_reenable = False
            self._last_error = None
            self._backend_error = None
            self._last_active = None
            self._cancel_timer_locked()

        # 1) Backend de controle (falha aqui não impede monitorar dispositivos).
        controller = self._controller
        if controller is None:
            try:
                controller = self._controller_factory()
                self._controller = controller
            except ControllerError as exc:
                self._backend_error = str(exc)
                log.error("Backend de controle indisponível: %s", exc)
            except Exception as exc:  # pragma: no cover - proteção defensiva
                self._backend_error = f"Erro inesperado ao iniciar o controle do touchpad: {exc}"
                log.exception("Falha ao criar o controlador")
        if self._controller is not None:
            self._backend_label = getattr(self._controller, "display_label", "Backend ativo")

        # 2) Detector udev (varredura inicial + monitor de eventos).
        detector = self._detector
        if detector is None:
            detector = UdevDetector()
            self._detector = detector
        try:
            detector.start(self._on_snapshot)
        except Exception as exc:
            with self._lock:
                self._running = False
                self._starting = False
            if self._controller is not None:
                try:
                    self._controller.restore()
                except Exception:
                    log.exception("Falha ao restaurar touchpad após erro no detector")
            raise exc

        # 3) Aplica o estado inicial imediatamente (sem delay e sem notificação).
        with self._lock:
            self._starting = False
        self._reconcile("inicialização", notify=False)
        with self._lock:
            self._initialized = True
        log.info("Motor iniciado (backend=%s, delay=%sms).", self._backend_label, self._config.detection_delay_ms)

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._initialized = False
            self._cancel_timer_locked()
            detector = self._detector
            controller = self._controller
        if detector is not None:
            try:
                detector.stop()
            except Exception:
                log.exception("Erro ao parar o detector udev")
        if controller is not None:
            try:
                controller.restore()
            except Exception:
                log.exception("Erro ao restaurar o touchpad ao encerrar")
        log.info("Motor encerrado.")

    @property
    def running(self) -> bool:
        return self._running

    @property
    def config(self) -> Config:
        with self._lock:
            return Config.from_dict(self._config.to_dict())

    # -- Entrada de eventos --------------------------------------------------
    def _on_snapshot(self, snapshot: DeviceSnapshot) -> None:
        with self._lock:
            if not self._running:
                return
            old_signature = self._snapshot.signature
            self._snapshot = snapshot
            if self._starting:
                return
            if snapshot.signature == old_signature:
                return
            if self._forced_reenable:
                self._forced_reenable = False
                log.info("Reativação forçada anulada por mudança nos dispositivos.")
            self._schedule_locked()

    def _schedule_locked(self) -> None:
        self._cancel_timer_locked()
        delay_ms = max(0, int(self._config.detection_delay_ms))
        timer = threading.Timer(max(delay_ms, 1) / 1000.0, self._on_timer)
        timer.daemon = True
        timer.name = "touchpad-reconcile"
        self._timer = timer
        timer.start()

    def _cancel_timer_locked(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    def _on_timer(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._timer = None
        self._reconcile("evento udev", notify=True)

    # -- API de controle -----------------------------------------------------
    def set_automation(self, enabled: bool) -> dict[str, Any]:
        """Liga/desliga a automação e reavalia imediatamente."""
        with self._lock:
            changed = self._config.automation_enabled != bool(enabled)
            self._config.automation_enabled = bool(enabled)
            if not enabled or changed:
                self._forced_reenable = False
            if changed:
                self._cancel_timer_locked()
        if changed and self._running:
            self._reconcile("alternância da automação", notify=False)
        else:
            self._emit_status()
        return self.status()

    def update_config(self, new_config: Config) -> dict[str, Any]:
        """Aplica novas preferências; reavalia se automação/ignorados mudaram."""
        normalized = new_config.normalized()
        with self._lock:
            old = self._config
            self._config = normalized
            affects = (
                old.automation_enabled != normalized.automation_enabled
                or old.ignored_devices != normalized.ignored_devices
            )
            if affects:
                self._forced_reenable = False
                self._cancel_timer_locked()
        if affects and self._running:
            self._reconcile("mudança de configuração", notify=False)
        else:
            self._emit_status()
        return self.status()

    def force_enable(self) -> dict[str, Any]:
        """Reativa o touchpad manualmente enquanto o mouse atual permanecer."""
        with self._lock:
            active, _ignored, mouse_present = self._classify(self._snapshot, self._config)
            if self._running and self._config.automation_enabled and mouse_present:
                self._forced_reenable = True
                self._cancel_timer_locked()
                do_reconcile = True
            else:
                do_reconcile = False
        if do_reconcile:
            log.info("Reativação manual do touchpad solicitada.")
            self._reconcile("reativação forçada", notify=False)
        else:
            self._emit_status()
        return self.status()

    def refresh(self) -> dict[str, Any]:
        detector = self._detector
        if detector is not None and self._running:
            refresh = getattr(detector, "refresh", None)
            if callable(refresh):
                refresh()
        return self.status()

    # -- Reavaliação ---------------------------------------------------------
    def _classify(self, snapshot: DeviceSnapshot, config: Config) -> tuple[list[InputDevice], list[InputDevice], bool]:
        active: list[InputDevice] = []
        ignored: list[InputDevice] = []
        for mouse in snapshot.mice:
            if is_device_ignored(mouse.name, mouse.sys_path, config.ignored_devices):
                ignored.append(mouse)
            else:
                active.append(mouse)
        return active, ignored, bool(active)

    def _reconcile(self, reason: str, notify: bool) -> None:
        notifications: list[tuple[str, str]] = []
        with self._lock:
            if not self._running:
                return
            snapshot = self._snapshot
            config = self._config
            active, ignored, mouse_present = self._classify(snapshot, config)
            has_ignored = bool(ignored)
            touchpad_count = len(snapshot.touchpads)
            automation = config.automation_enabled
            forced = self._forced_reenable and mouse_present and automation
            desired_enabled = (not automation) or (not mouse_present) or forced
            # No GNOME, delega ao próprio compositor (disabled-on-external-mouse)
            # somente quando não há mouses ignorados que possam confundi-lo.
            automatic = automation and not forced and not has_ignored

            controller = self._controller
            if controller is not None:
                try:
                    result = controller.apply_state(desired_enabled, automatic=automatic)
                    self._touchpad_enabled = desired_enabled
                    self._last_error = None
                    log.info(
                        "Touchpad %s [%s] — %s",
                        "ativado" if desired_enabled else "desativado",
                        reason,
                        getattr(result, "message", ""),
                    )
                except Exception as exc:
                    self._last_error = str(exc) if isinstance(exc, ControllerError) else f"Erro inesperado ao controlar o touchpad: {exc}"
                    log.exception("Falha ao aplicar estado do touchpad (%s)", reason)

            previous = self._last_active
            if notify and self._initialized and previous is not None and config.notifications:
                notifications = self._build_notifications(
                    previous, active, automation, touchpad_count, config
                )
            self._last_active = tuple(active)
            notifier = self._notifier

        self._emit_status()
        if notifications and notifier is not None:
            for title, body in notifications:
                try:
                    notifier(title, body)
                except Exception:
                    log.exception("Falha ao enviar notificação")

    def _build_notifications(
        self,
        previous: tuple[InputDevice, ...],
        active: list[InputDevice],
        automation: bool,
        touchpad_count: int,
        config: Config,
    ) -> list[tuple[str, str]]:
        prev_ids = {d.id for d in previous}
        curr_ids = {d.id for d in active}
        added = [d for d in active if d.id not in prev_ids]
        removed = [d for d in previous if d.id not in curr_ids]
        result: list[tuple[str, str]] = []
        if added:
            names = _join_names(added)
            if not automation:
                body = f"{names} conectado. Automação desativada: o touchpad permanece ativo."
            elif active:
                body = f"{names} conectado. Touchpad desativado."
                if len(active) > 1:
                    body = f"{names} conectado. {len(active)} mouses ativos; o touchpad continua desativado."
            else:  # pragma: no cover - added implica active não vazio
                body = f"{names} conectado."
            if touchpad_count == 0:
                body = f"{names} conectado. Nenhum touchpad detectado."
            result.append(("Mouse conectado", body))
        if removed:
            names = _join_names(removed)
            if not automation:
                body = f"{names} desconectado. Automação desativada: o touchpad permanece ativo."
            elif active:
                body = f"{names} desconectado. Ainda há {len(active)} mouse(s) ativo(s); o touchpad continua desativado."
            else:
                body = f"{names} desconectado. Nenhum mouse ativo. Touchpad reativado."
            if touchpad_count == 0:
                body = f"{names} desconectado. Nenhum touchpad detectado."
            result.append(("Mouse desconectado", body))
        return result

    # -- Status --------------------------------------------------------------
    def _device_dict(self, device: InputDevice, type_label: str, status_label: str, ignored: bool = False) -> dict[str, Any]:
        bus = _bus_label(device.bus)
        subtitle = f"{bus} • {device.path}" if device.path else bus
        return {
            "id": device.id,
            "name": device.name,
            "kind": device.kind,
            "bus": device.bus,
            "path": device.path,
            "ignored": ignored,
            "type_label": type_label,
            "status_label": status_label,
            "subtitle": subtitle,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            snapshot = self._snapshot
            config = self._config
            active, ignored, mouse_present = self._classify(snapshot, config)
            has_ignored = bool(ignored)
            touchpads = list(snapshot.touchpads)
            touchpad_count = len(touchpads)
            automation = config.automation_enabled
            forced = self._forced_reenable and mouse_present and automation
            desired_enabled = (not automation) or (not mouse_present) or forced
            error = self._backend_error or self._last_error
            backend_error = self._backend_error

            if backend_error:
                state, tone = "error", "danger"
                headline = "Controle do touchpad indisponível"
                detail = backend_error
            elif self._last_error:
                state, tone = "error", "danger"
                headline = "Falha ao controlar o touchpad"
                detail = self._last_error
            elif not automation:
                state, tone = "automation_off", "neutral"
                headline = "Automação desativada"
                if mouse_present:
                    detail = f"{len(active)} mouse(s) ativo(s), mas o touchpad permanece ativo porque a automação está desligada."
                else:
                    detail = "Nenhum mouse ativo. Ative a automação para desativar o touchpad quando um mouse for conectado."
                if has_ignored:
                    detail += f" {len(ignored)} mouse(s) ignorado(s) não contam."
            elif touchpad_count == 0:
                state, tone = "no_touchpad", "warning"
                headline = "Nenhum touchpad detectado"
                if mouse_present:
                    detail = f"{len(active)} mouse(s) conectado(s), mas não há touchpad para desativar neste sistema."
                else:
                    detail = "Conecte um mouse USB ou Bluetooth; o touchpad será controlado automaticamente quando disponível."
                if has_ignored:
                    detail += f" {len(ignored)} mouse(s) ignorado(s) não contam."
            elif forced:
                state, tone = "forced", "warning"
                headline = "Mouse conectado — Touchpad reativado manualmente"
                detail = (
                    f"Reativação forçada para {_join_names(active)}. O touchpad será desativado novamente "
                    "na próxima mudança de dispositivos ou ao reativar a automação."
                )
                if has_ignored:
                    detail += f" {len(ignored)} mouse(s) ignorado(s) não contam."
            elif mouse_present:
                state, tone = "mouse_connected", "accent"
                headline = "Mouse conectado — Touchpad desativado"
                detail = f"{len(active)} mouse(s) ativo(s): {_join_names(active)}."
                if has_ignored:
                    detail += f" {len(ignored)} mouse(s) ignorado(s) não contam."
            else:
                state, tone = "no_mouse", "success"
                headline = "Nenhum mouse — Touchpad ativo"
                detail = "Conecte um mouse USB ou Bluetooth para desativar o touchpad automaticamente."
                if has_ignored:
                    detail += f" {len(ignored)} mouse(s) ignorado(s) não desativam o touchpad."

            devices: list[dict[str, Any]] = []
            tp_status = "Estado desconhecido" if error else ("Ativo" if self._touchpad_enabled else "Desativado")
            for pad in touchpads:
                devices.append(self._device_dict(pad, "Touchpad", tp_status, ignored=False))
            for mouse, is_ignored in [(m, False) for m in active] + [(m, True) for m in ignored]:
                if mouse.bus == "usb":
                    type_label = "Mouse USB"
                elif mouse.bus == "bluetooth":
                    type_label = "Mouse Bluetooth"
                else:
                    type_label = "Mouse externo"
                devices.append(self._device_dict(mouse, type_label, "Ignorado" if is_ignored else "Ativo", ignored=is_ignored))

            can_force = bool(
                self._running
                and self._controller is not None
                and not error
                and automation
                and mouse_present
                and touchpad_count > 0
                and not forced
            )
            return {
                "state": state,
                "tone": tone,
                "headline": headline,
                "detail": detail,
                "automation_enabled": automation,
                "forced_reenable": forced,
                "can_force_enable": can_force,
                "mouse_present": mouse_present,
                "active_mouse_count": len(active),
                "ignored_mouse_count": len(ignored),
                "touchpad_count": touchpad_count,
                "touchpad_enabled": self._touchpad_enabled if self._controller is not None else True,
                "desired_touchpad_enabled": desired_enabled,
                "devices": devices,
                "device_count": len(devices),
                "backend": getattr(self._controller, "backend_name", "unavailable") if self._controller is not None else "unavailable",
                "backend_label": self._backend_label if self._controller is not None else "Indisponível",
                "error": error,
                "running": self._running,
                "timestamp": time.time(),
            }

    def _emit_status(self) -> None:
        callback = self._on_status_change
        if callback is None:
            return
        try:
            callback(self.status())
        except Exception:
            log.exception("Erro no callback de status")
