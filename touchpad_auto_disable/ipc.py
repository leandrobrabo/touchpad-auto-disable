"""Comunicação local (Unix socket) entre a GUI e o daemon, e trava de instância."""
from __future__ import annotations

import fcntl
import json
import logging
import os
import socket
from pathlib import Path
from typing import Any

from .config import runtime_dir

log = logging.getLogger(__name__)

SOCKET_NAME = "daemon.sock"
LOCK_NAME = "engine.lock"
MAX_LINE = 1024 * 1024


class DaemonUnavailable(RuntimeError):
    """O daemon não está em execução ou não respondeu."""


class DaemonRequestError(RuntimeError):
    """O daemon respondeu com erro a um comando."""


class EngineLockError(RuntimeError):
    """Outra instância (daemon ou GUI) já controla o touchpad."""


def ensure_runtime_dir() -> Path:
    path = runtime_dir()
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    return path


def socket_path() -> Path:
    return ensure_runtime_dir() / SOCKET_NAME


def engine_lock_path() -> Path:
    return ensure_runtime_dir() / LOCK_NAME


class EngineLock:
    """Trava exclusiva via flock; liberada automaticamente se o processo morrer."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else engine_lock_path()
        self._handle: Any = None

    def acquire(self) -> "EngineLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise EngineLockError("Outra instância do Touchpad Auto Disable já está em execução.") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        self._handle = handle
        return self

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                handle.close()
            except OSError:
                pass

    def __enter__(self) -> "EngineLock":
        return self.acquire()

    def __exit__(self, *exc_info: Any) -> None:
        self.release()


def _read_line(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        data = sock.recv(65536)
        if not data:
            break
        newline = data.find(b"\n")
        if newline >= 0:
            chunks.append(data[: newline + 1])
            break
        chunks.append(data)
        total += len(data)
        if total > MAX_LINE:
            raise DaemonUnavailable("Resposta grande demais do daemon.")
    return b"".join(chunks)


class DaemonClient:
    """Cliente síncrono de curta duração para comandos do daemon."""

    def __init__(self, path: Path | str | None = None, timeout: float = 2.0) -> None:
        self.path = Path(path) if path is not None else socket_path()
        self.timeout = timeout

    def request(self, payload: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout if timeout is None else timeout)
                sock.connect(str(self.path))
                sock.sendall(raw)
                line = _read_line(sock)
        except (OSError, socket.timeout) as exc:
            raise DaemonUnavailable(f"Daemon indisponível: {exc}") from exc
        if not line:
            raise DaemonUnavailable("O daemon encerrou a conexão sem responder.")
        try:
            response = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DaemonUnavailable("Resposta inválida do daemon.") from exc
        if not isinstance(response, dict):
            raise DaemonUnavailable("Resposta inválida do daemon.")
        if not response.get("ok", False):
            raise DaemonRequestError(str(response.get("error") or "Comando recusado pelo daemon."))
        return response

    def ping(self, timeout: float = 0.7) -> bool:
        try:
            response = self.request({"cmd": "ping"}, timeout=timeout)
            return bool(response.get("pong"))
        except (DaemonUnavailable, DaemonRequestError):
            return False

    def get_status(self, timeout: float | None = None) -> dict[str, Any]:
        return self.request({"cmd": "status"}, timeout=timeout)["status"]

    def set_automation(self, enabled: bool) -> dict[str, Any]:
        return self.request({"cmd": "set_automation", "value": bool(enabled)})["status"]

    def reload_config(self) -> dict[str, Any]:
        return self.request({"cmd": "reload_config"})["status"]

    def force_enable(self) -> dict[str, Any]:
        return self.request({"cmd": "force_enable"})["status"]

    def refresh(self) -> dict[str, Any]:
        return self.request({"cmd": "refresh"})["status"]

    def shutdown(self) -> dict[str, Any]:
        return self.request({"cmd": "shutdown"})


class DaemonSubscription:
    """Conexão de inscrição: recebe eventos ``{"event": "status", ...}``."""

    def __init__(self, path: Path | str | None = None, timeout: float = 2.0) -> None:
        target = Path(path) if path is not None else socket_path()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._sock.settimeout(timeout)
            self._sock.connect(str(target))
            self._sock.sendall(b'{"cmd":"subscribe"}\n')
            self._sock.settimeout(None)
            self._file = self._sock.makefile("r", encoding="utf-8", newline="\n")
        except OSError as exc:
            self._sock.close()
            raise DaemonUnavailable(f"Não foi possível assinar eventos do daemon: {exc}") from exc

    def read_event(self) -> dict[str, Any] | None:
        """Bloqueia até o próximo evento; None quando a conexão termina."""
        try:
            line = self._file.readline()
        except (OSError, ValueError):
            return None
        if not line:
            return None
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return None
        return event if isinstance(event, dict) else None

    def close(self) -> None:
        for closable in (getattr(self, "_file", None), getattr(self, "_sock", None)):
            if closable is not None:
                try:
                    closable.close()
                except OSError:
                    pass


def is_daemon_available(path: Path | str | None = None) -> bool:
    return DaemonClient(path).ping()
