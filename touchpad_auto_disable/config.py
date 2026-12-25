"""Configuração persistente e caminhos padrão do Touchpad Auto Disable.

O arquivo fica em ``~/.config/touchpad-auto-disable/config.json`` (respeitando
``XDG_CONFIG_HOME``). Os demais dados (log, runtime) seguem a XDG Base
Directory Specification.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable

APP_ID = "touchpad-auto-disable"
APP_NAME = "Touchpad Auto Disable"
APP_VERSION = "1.0.0"

log = logging.getLogger(__name__)

DEFAULT_DETECTION_DELAY_MS = 350
MAX_DETECTION_DELAY_MS = 10_000


def _home() -> Path:
    return Path(os.environ.get("HOME") or Path.home()).expanduser()


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else _home() / ".config"
    return root / APP_ID


def config_path() -> Path:
    return config_dir() / "config.json"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else _home() / ".local" / "share"
    return root / APP_ID


def log_path() -> Path:
    return data_dir() / "app.log"


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    root = Path(base).expanduser() if base else Path(tempfile.gettempdir()) / f"{APP_ID}-{os.getuid()}"
    return root / APP_ID


def autostart_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else _home() / ".config"
    return root / "autostart" / f"{APP_ID}.desktop"


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on", "sim"}:
            return True
        if lowered in {"0", "false", "no", "off", "nao", "não"}:
            return False
    return default


def _normalize_ignored(values: Iterable[Any]) -> list[str]:
    """Remove vazios, espaços extras e duplicatas (sem diferenciar caixa)."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            continue
        item = " ".join(raw.split())
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _clamp_delay(value: Any, default: int = DEFAULT_DETECTION_DELAY_MS) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(MAX_DETECTION_DELAY_MS, number))


@dataclass
class Config:
    """Preferências do usuário (todas persistidas em JSON)."""

    automation_enabled: bool = True
    autostart: bool = False
    start_minimized: bool = False
    notifications: bool = True
    detection_delay_ms: int = DEFAULT_DETECTION_DELAY_MS
    ignored_devices: list[str] = field(default_factory=list)

    def normalized(self) -> "Config":
        return Config(
            automation_enabled=_as_bool(self.automation_enabled, True),
            autostart=_as_bool(self.autostart, False),
            start_minimized=_as_bool(self.start_minimized, False),
            notifications=_as_bool(self.notifications, True),
            detection_delay_ms=_clamp_delay(self.detection_delay_ms),
            ignored_devices=_normalize_ignored(self.ignored_devices or []),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self.normalized())
        data["version"] = 1
        return data

    @classmethod
    def from_dict(cls, data: Any) -> "Config":
        if not isinstance(data, dict):
            return cls()
        defaults = cls()
        known = {f.name for f in fields(cls)}
        values: dict[str, Any] = {}
        for name in known:
            if name in data:
                values[name] = data[name]
        ignored = values.get("ignored_devices", [])
        if isinstance(ignored, str):
            ignored = [ignored]
        if not isinstance(ignored, list):
            ignored = []
        values["ignored_devices"] = ignored
        cfg = cls(
            automation_enabled=_as_bool(values.get("automation_enabled"), defaults.automation_enabled),
            autostart=_as_bool(values.get("autostart"), defaults.autostart),
            start_minimized=_as_bool(values.get("start_minimized"), defaults.start_minimized),
            notifications=_as_bool(values.get("notifications"), defaults.notifications),
            detection_delay_ms=_clamp_delay(values.get("detection_delay_ms"), defaults.detection_delay_ms),
            ignored_devices=_normalize_ignored(values["ignored_devices"]),
        )
        return cfg


def load_config(path: Path | str | None = None) -> Config:
    """Lê o JSON; em caso de ausência ou erro devolve os padrões com segurança."""
    target = Path(path) if path is not None else config_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    except OSError as exc:
        log.warning("Não foi possível ler %s: %s. Usando padrões.", target, exc)
        return Config()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        log.warning("Configuração inválida em %s (%s). Usando padrões.", target, exc)
        return Config()
    return Config.from_dict(data)


def save_config(config: Config, path: Path | str | None = None) -> Path:
    """Grava a configuração de forma atômica (arquivo temporário + replace)."""
    target = Path(path) if path is not None else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.to_dict(), ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return target


def is_device_ignored(name: str, sys_path: str, patterns: Iterable[str]) -> bool:
    """Verifica se um mouse casa com a lista de ignorados.

    Um padrão casa quando é igual a um trecho do nome/caminho (sem diferenciar
    maiúsculas/minúsculas) ou quando usa curingas ``*``/``?``/``[]``.
    """
    import fnmatch

    name_f = (name or "").casefold()
    path_f = (sys_path or "").casefold()
    for raw in patterns or []:
        pattern = str(raw).strip().casefold()
        if not pattern:
            continue
        if any(ch in pattern for ch in "*?["):
            if fnmatch.fnmatchcase(name_f, pattern) or fnmatch.fnmatchcase(path_f, pattern):
                return True
        elif pattern in name_f or pattern in path_f:
            return True
    return False
