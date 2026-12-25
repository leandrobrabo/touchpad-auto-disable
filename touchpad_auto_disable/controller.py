"""Controle do touchpad no X11 (xinput) e no GNOME Wayland (GSettings).

A escolha do backend é automática:
  * X11  -> ``xinput enable/disable <id>`` (fallback para GSettings no GNOME);
  * GNOME Wayland -> ``gsettings ... send-events``;
  * Wayland em outros ambientes -> erro explicativo (não há API universal).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

log = logging.getLogger(__name__)

TOUCHPAD_NAME_RE = re.compile(
    r"(touch[\s_-]*pad|track[\s_-]*pad|glidepoint|synaptics|bcm5974|elantech|alps|focaltech|cypress|pixart|sentelic|multitouch)",
    re.IGNORECASE,
)
_DEVICE_LINE_RE = re.compile(r"(?:↳|∼)\s*(?P<name>.+?)\s+id=(?P<id>\d+)\s+\[(?P<rest>[^\]]*)\]")
_ANY_DEVICE_RE = re.compile(r"\bid=\d+\s+\[")
_ENABLED_RE = re.compile(r"Device Enabled\s*\(\d+\):\s*([01])")
GNOME_SCHEMA = "org.gnome.desktop.peripherals.touchpad"
GNOME_KEY = "send-events"
GNOME_VALUES = ("enabled", "disabled", "disabled-on-external-mouse")

Runner = Callable[[Sequence[str], Mapping[str, str]], "subprocess.CompletedProcess[str]"]


class ControllerError(RuntimeError):
    """Erro de controle do touchpad com mensagem amigável ao usuário."""


class BackendUnavailableError(ControllerError):
    """Backend ausente, sem schema ou sem suporte à sessão atual."""


@dataclass(frozen=True)
class SessionInfo:
    type: str  # "x11" | "wayland" | "unknown"
    desktop: str = ""
    is_gnome: bool = False

    @property
    def label(self) -> str:
        return {"x11": "X11", "wayland": "Wayland"}.get(self.type, "Sessão desconhecida")


@dataclass(frozen=True)
class TouchpadInfo:
    id: str
    name: str
    enabled: bool | None = None


@dataclass(frozen=True)
class ApplyResult:
    enabled: bool
    touchpads: tuple[TouchpadInfo, ...]
    message: str
    changed: bool
    automatic: bool = False


def detect_session(env: Mapping[str, str] | None = None) -> SessionInfo:
    """Detecta X11 vs Wayland e se o ambiente é GNOME."""
    values = os.environ if env is None else env
    session_type = str(values.get("XDG_SESSION_TYPE", "")).strip().lower()
    wayland_display = str(values.get("WAYLAND_DISPLAY", "")).strip()
    display = str(values.get("DISPLAY", "")).strip()
    if session_type == "wayland" or (wayland_display and session_type != "x11"):
        kind = "wayland"
    elif session_type == "x11" or display:
        kind = "x11"
    else:
        kind = "unknown"
    desktop = str(values.get("XDG_CURRENT_DESKTOP") or values.get("DESKTOP_SESSION") or "").strip()
    tokens = re.split(r"[:;,\s]+", desktop.casefold())
    is_gnome = "gnome" in tokens or "gnome-classic" in tokens or "gnome-xorg" in tokens or "gnome" in desktop.casefold()
    return SessionInfo(kind, desktop, is_gnome)


def _friendly_error(stderr: str, backend: str, action: str) -> str:
    text = " ".join((stderr or "").split())[:300]
    low = text.casefold()
    if any(token in low for token in ("unable to connect to x server", "can't open display", "cannot open display", "display is not set")):
        return (
            "Não foi possível conectar ao servidor X11. Verifique se a sessão gráfica está ativa "
            "e se as variáveis DISPLAY e XAUTHORITY estão corretas."
        )
    if any(token in low for token in ("permission", "access denied", "not authorized", "not permitted", "polkit")):
        return (
            f"Permissão negada ao {action} o touchpad via {backend}. "
            "Verifique as permissões do seu usuário na sessão gráfica e tente novamente."
        )
    if any(token in low for token in ("no such device", "not found", "does not exist", "invalid device")):
        return f"Dispositivo de touchpad não encontrado ao {action} via {backend} ({text or 'sem detalhes'})."
    return f"Falha ao {action} o touchpad via {backend}: {text or 'erro desconhecido'}."


def _base_env(env: Mapping[str, str] | None) -> dict[str, str]:
    values = dict(os.environ if env is None else env)
    values["LC_ALL"] = "C"
    values["LANG"] = "C"
    return values


def _default_runner(command: Sequence[str], env: Mapping[str, str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        timeout=5,
        env=dict(env),
        check=False,
    )


def parse_xinput_list_long(output: str) -> list[TouchpadInfo]:
    """Extrai touchpads da saída de ``xinput list --long``.

    Um dispositivo é considerado touchpad quando o nome contém palavras-chave
    conhecidas ou quando possui ``XITouchClass`` com ``Touch mode: dependent``.
    """
    touchpads: list[TouchpadInfo] = []
    current: tuple[str, str] | None = None
    block: list[str] = []

    def finish() -> None:
        nonlocal current, block
        if current is None:
            block = []
            return
        name, dev_id = current
        block_text = "\n".join(block)
        touch_class = bool(re.search(r"Type:\s*XITouchClass", block_text, re.IGNORECASE)) and bool(
            re.search(r"Touch mode:\s*dependent", block_text, re.IGNORECASE)
        )
        if TOUCHPAD_NAME_RE.search(name) or touch_class:
            touchpads.append(TouchpadInfo(id=dev_id, name=name))
        current, block = None, []

    for raw_line in (output or "").splitlines():
        line = raw_line.rstrip()
        if _ANY_DEVICE_RE.search(line):
            finish()
            match = _DEVICE_LINE_RE.search(line)
            if match:
                rest = match.group("rest").casefold()
                name = " ".join(match.group("name").split())
                low_name = name.casefold()
                # No X11, um touchpad desativado vira "[floating slave]" e usa o
                # marcador "∼" em vez de "↳". Precisa continuar sendo reconhecido
                # para que possa ser reativado/restaurado.
                is_pointer = "pointer" in rest or "floating slave" in rest
                if is_pointer and "slave" in rest and "xtest" not in low_name and "virtual core" not in low_name:
                    current = (name, match.group("id"))
            continue
        if current is None:
            continue
        block.append(line)
    finish()
    return touchpads


def parse_xinput_enabled(list_props_output: str) -> bool | None:
    match = _ENABLED_RE.search(list_props_output or "")
    if not match:
        return None
    return match.group(1) == "1"


class TouchpadBackend(ABC):
    """Interface comum aos backends de controle do touchpad."""

    name = "base"
    label = "Base"

    @abstractmethod
    def list_touchpads(self) -> list[TouchpadInfo]: ...

    @abstractmethod
    def apply(self, enabled: bool, automatic: bool = False) -> ApplyResult: ...

    @abstractmethod
    def restore(self) -> None: ...


class XInputBackend(TouchpadBackend):
    """Backend X11 baseado em xinput."""

    name = "xinput"
    label = "XInput"

    def __init__(
        self,
        xinput_bin: str | None = None,
        runner: Runner | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._runner = runner
        self._env = _base_env(env)
        if xinput_bin:
            resolved = xinput_bin if (runner is not None or os.path.isabs(xinput_bin)) else (shutil.which(xinput_bin) or "")
        else:
            resolved = shutil.which("xinput") or ""
        if not resolved and runner is None:
            raise BackendUnavailableError(
                "O utilitário 'xinput' não foi encontrado. Instale o pacote 'xinput' "
                "(Debian/Ubuntu/Fedora/Arch) ou use uma sessão GNOME com gsettings."
            )
        self._binary = resolved or xinput_bin or "xinput"
        self._original: dict[str, bool | None] = {}
        # Captura o estado inicial para restaurá-lo ao encerrar.
        for pad in self.list_touchpads():
            self._original[pad.id] = pad.enabled

    def _run(self, args: Sequence[str], action: str) -> "subprocess.CompletedProcess[str]":
        command = [self._binary, *args]
        try:
            if self._runner is not None:
                result = self._runner(command, self._env)
            else:
                result = _default_runner(command, self._env)
        except FileNotFoundError as exc:
            raise BackendUnavailableError(
                "O utilitário 'xinput' não está instalado. Instale o pacote 'xinput' para controlar o touchpad no X11."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ControllerError(f"O comando xinput não respondeu ao {action} o touchpad (timeout).") from exc
        except OSError as exc:
            raise ControllerError(f"Não foi possível executar xinput: {exc}") from exc
        if result.returncode != 0:
            raise ControllerError(_friendly_error(result.stderr or result.stdout or "", "XInput", action))
        return result

    def _enabled_state(self, dev_id: str) -> bool | None:
        result = self._run(["list-props", dev_id], "consultar")
        return parse_xinput_enabled(result.stdout or "")

    def list_touchpads(self) -> list[TouchpadInfo]:
        result = self._run(["list", "--long"], "listar")
        pads = parse_xinput_list_long(result.stdout or "")
        return [TouchpadInfo(id=p.id, name=p.name, enabled=self._enabled_state(p.id)) for p in pads]

    def apply(self, enabled: bool, automatic: bool = False) -> ApplyResult:
        pads = self.list_touchpads()
        if not pads:
            return ApplyResult(enabled, (), "Nenhum touchpad detectado no X11.", False, automatic)
        updated: list[TouchpadInfo] = []
        changed = False
        verb = "ativar" if enabled else "desativar"
        for pad in pads:
            if pad.enabled is not None and pad.enabled == enabled:
                updated.append(pad)
                continue
            self._run(["enable" if enabled else "disable", pad.id], verb)
            updated.append(TouchpadInfo(id=pad.id, name=pad.name, enabled=enabled))
            changed = True
        if changed:
            message = f"{len(updated)} touchpad(s) {'ativado(s)' if enabled else 'desativado(s)'} via xinput."
        else:
            message = f"O touchpad já estava {'ativo' if enabled else 'desativado'}."
        return ApplyResult(enabled, tuple(updated), message, changed, automatic)

    def restore(self) -> None:
        try:
            pads = self.list_touchpads()
        except ControllerError as exc:
            log.warning("Não foi possível restaurar o touchpad: %s", exc)
            return
        for pad in pads:
            target = self._original.get(pad.id, True)
            if target is None:
                target = True
            if pad.enabled == target:
                continue
            try:
                self._run(["enable" if target else "disable", pad.id], "restaurar")
            except ControllerError as exc:
                log.warning("Falha ao restaurar touchpad %s: %s", pad.name, exc)


class GnomeSettingsBackend(TouchpadBackend):
    """Backend GNOME (Wayland ou X11) usando gsettings."""

    name = "gsettings"
    label = "GSettings (GNOME)"

    def __init__(
        self,
        gsettings_bin: str | None = None,
        runner: Runner | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._runner = runner
        self._env = _base_env(env)
        if gsettings_bin:
            resolved = gsettings_bin if (runner is not None or os.path.isabs(gsettings_bin)) else (shutil.which(gsettings_bin) or "")
        else:
            resolved = shutil.which("gsettings") or ""
        if not resolved and runner is None:
            raise BackendUnavailableError("O utilitário 'gsettings' não foi encontrado.")
        self._binary = resolved or gsettings_bin or "gsettings"
        self._original: str | None = None
        self._current: str | None = None
        try:
            self._original = self._get_value()
            self._current = self._original
        except ControllerError as exc:
            raise BackendUnavailableError(f"GSettings do GNOME indisponível: {exc}") from exc

    def _run(self, args: Sequence[str], action: str) -> "subprocess.CompletedProcess[str]":
        command = [self._binary, *args]
        try:
            if self._runner is not None:
                result = self._runner(command, self._env)
            else:
                result = _default_runner(command, self._env)
        except FileNotFoundError as exc:
            raise BackendUnavailableError("O utilitário 'gsettings' não está instalado.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ControllerError(f"O comando gsettings não respondeu ao {action} o touchpad (timeout).") from exc
        except OSError as exc:
            raise ControllerError(f"Não foi possível executar gsettings: {exc}") from exc
        if result.returncode != 0:
            raise ControllerError(_friendly_error(result.stderr or result.stdout or "", "GSettings (GNOME)", action))
        return result

    def _get_value(self) -> str:
        result = self._run(["get", GNOME_SCHEMA, GNOME_KEY], "consultar")
        value = (result.stdout or "").strip().strip("'\"")
        if value not in GNOME_VALUES:
            raise ControllerError(f"Valor inesperado de {GNOME_KEY}: {value!r}.")
        return value

    def _set_value(self, value: str, action: str) -> None:
        if value not in GNOME_VALUES:
            raise ControllerError(f"Valor inválido para {GNOME_KEY}: {value!r}.")
        self._run(["set", GNOME_SCHEMA, GNOME_KEY, value], action)
        self._current = value

    def list_touchpads(self) -> list[TouchpadInfo]:
        # O GSettings representa o touchpad de forma lógica, não por dispositivo.
        try:
            value = self._get_value()
        except ControllerError:
            value = self._current
        enabled = None if value is None else value != "disabled"
        return [TouchpadInfo(id="gnome-touchpad", name="Touchpad (GNOME)", enabled=enabled)]

    def apply(self, enabled: bool, automatic: bool = False) -> ApplyResult:
        if automatic:
            target = "disabled-on-external-mouse"
        else:
            target = "enabled" if enabled else "disabled"
        changed = target != self._current
        if changed:
            self._set_value(target, "ativar" if enabled else "desativar")
        pad = TouchpadInfo(id="gnome-touchpad", name="Touchpad (GNOME)", enabled=enabled)
        message = f"GSettings: send-events = '{target}'."
        return ApplyResult(enabled, (pad,), message, changed, automatic)

    def restore(self) -> None:
        if self._original is None or self._current == self._original:
            return
        try:
            self._set_value(self._original, "restaurar")
        except ControllerError as exc:
            log.warning("Não foi possível restaurar send-events: %s", exc)


class TouchpadController:
    """Fachada de alto nível para o motor de automação e a GUI."""

    def __init__(self, backend: TouchpadBackend, session: SessionInfo | None = None) -> None:
        self.backend = backend
        self.session = session or SessionInfo("unknown")

    @property
    def backend_name(self) -> str:
        return self.backend.name

    @property
    def backend_label(self) -> str:
        return self.backend.label

    @property
    def display_label(self) -> str:
        return f"{self.session.label} · {self.backend.label}"

    def apply_state(self, enabled: bool, automatic: bool = False) -> ApplyResult:
        return self.backend.apply(enabled, automatic=automatic)

    def restore(self) -> None:
        self.backend.restore()


def create_controller(
    session: SessionInfo | None = None,
    env: Mapping[str, str] | None = None,
    runner: Runner | None = None,
    xinput_bin: str | None = None,
    gsettings_bin: str | None = None,
    backend: TouchpadBackend | None = None,
) -> TouchpadController:
    """Seleciona o backend adequado e devolve um TouchpadController pronto."""
    info = session or detect_session(env)
    if backend is not None:
        return TouchpadController(backend, info)

    if info.type == "wayland":
        if info.is_gnome:
            try:
                return TouchpadController(GnomeSettingsBackend(gsettings_bin, runner, env), info)
            except BackendUnavailableError as exc:
                raise BackendUnavailableError(
                    "Sessão GNOME Wayland detectada, mas o GSettings não pôde ser usado. " + str(exc)
                ) from exc
        raise BackendUnavailableError(
            f"Sessão Wayland detectada (ambiente: {info.desktop or 'desconhecido'}). "
            "O controle automático via Wayland é suportado apenas no GNOME (via gsettings). "
            "Em KDE, Sway, Hyprland e outros ambientes não há API universal para alternar o touchpad "
            "sem privilégios de root; use uma sessão X11 ou o GNOME Wayland."
        )

    errors: list[str] = []
    try:
        return TouchpadController(XInputBackend(xinput_bin, runner, env), info)
    except BackendUnavailableError as exc:
        errors.append(str(exc))
        log.warning("Backend XInput indisponível: %s", exc)

    # Fallback: no GNOME o gsettings também funciona em sessões X11.
    if info.is_gnome:
        try:
            controller = TouchpadController(GnomeSettingsBackend(gsettings_bin, runner, env), info)
            log.info("Usando backend GSettings como fallback do XInput.")
            return controller
        except BackendUnavailableError as exc:
            errors.append(str(exc))

    if info.type == "unknown":
        errors.insert(0, "Não foi possível detectar uma sessão gráfica (DISPLAY/WAYLAND_DISPLAY ausentes).")
    raise BackendUnavailableError(
        "Não foi possível configurar o controle do touchpad. " + " ".join(errors)
    )
