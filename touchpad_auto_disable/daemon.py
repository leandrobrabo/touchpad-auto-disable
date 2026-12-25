"""Daemon leve (sem Qt) que monitora udev e controla o touchpad.

Expõe um Unix socket em ``$XDG_RUNTIME_DIR/touchpad-auto-disable/daemon.sock``
para a GUI consultar status, alternar a automação, forçar reativação e receber
eventos em tempo real. Roda como serviço systemd de usuário.
"""
from __future__ import annotations

import json
import logging
import os
import re
import signal
import socket
import threading
from pathlib import Path
from typing import Any

from .config import APP_VERSION, config_path as default_config_path, load_config, save_config
from .engine import AutomationEngine
from .ipc import (
    MAX_LINE,
    DaemonClient,
    EngineLock,
    EngineLockError,
    engine_lock_path,
    ensure_runtime_dir,
    socket_path as default_socket_path,
)
from .notifications import send_desktop_notification

log = logging.getLogger(__name__)


def _daemon_notifier(title: str, body: str) -> None:
    icon = "input-mouse" if "conectado" in title.casefold() and "desconectado" not in title.casefold() else "input-touchpad"
    send_desktop_notification(title, body, icon=icon)


def ensure_graphical_env() -> None:
    """Sob systemd --user, DISPLAY pode não estar no ambiente.

    Faz uma descoberta conservadora de sessões X11/Wayland locais para que o
    xinput/gsettings funcionem mesmo quando o gerenciador de janelas não
    importou as variáveis para o systemd.
    """
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    wayland = runtime / "wayland-0"
    if wayland.exists():
        os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
        os.environ.setdefault("XDG_SESSION_TYPE", "wayland")
        return
    x11_dir = Path("/tmp/.X11-unix")
    try:
        displays = sorted(
            (p.name for p in x11_dir.iterdir() if re.fullmatch(r"X\d+", p.name)),
            key=lambda name: int(name[1:]),
        )
    except OSError:
        displays = []
    if displays:
        os.environ.setdefault("DISPLAY", f":{displays[0][1:]}")
        os.environ.setdefault("XDG_SESSION_TYPE", "x11")
        xauthority = Path.home() / ".Xauthority"
        if xauthority.exists():
            os.environ.setdefault("XAUTHORITY", str(xauthority))
        log.info("Ambiente gráfico descoberto para o daemon: DISPLAY=%s", os.environ["DISPLAY"])


class AutomationDaemon:
    """Servidor de controle + motor de automação em background."""

    def __init__(
        self,
        config_file: Path | str | None = None,
        socket_file: Path | str | None = None,
        lock_file: Path | str | None = None,
        engine: AutomationEngine | None = None,
        notifier: Any | None = None,
    ) -> None:
        self.config_file = Path(config_file) if config_file is not None else default_config_path()
        self.socket_file = Path(socket_file) if socket_file is not None else default_socket_path()
        self.lock_file = Path(lock_file) if lock_file is not None else engine_lock_path()
        self._engine = engine
        self._notifier = notifier if notifier is not None else _daemon_notifier
        self._server: socket.socket | None = None
        self._lock = EngineLock(self.lock_file)
        self._stop_event = threading.Event()
        self._reload_event = threading.Event()
        self._subscribers: list[socket.socket] = []
        self._sub_lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    # -- Ciclo de vida -------------------------------------------------------
    def run(self) -> None:
        ensure_runtime_dir()
        ensure_graphical_env()
        self._lock.acquire()
        try:
            self._prepare_socket()
            config = load_config(self.config_file)
            if self._engine is None:
                self._engine = AutomationEngine(config=config, notifier=self._notifier)
            self._install_signal_handlers()
            assert self._engine is not None
            self._engine.start(on_status_change=self._broadcast_status)
            log.info("Daemon iniciado (pid=%s, socket=%s, backend=%s).", os.getpid(), self.socket_file, self._engine.status().get("backend_label"))
            self._accept_loop()
        finally:
            self._shutdown()

    def stop(self) -> None:
        self._stop_event.set()

    @property
    def engine(self) -> AutomationEngine | None:
        return self._engine

    def _install_signal_handlers(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        for sig, handler in ((signal.SIGTERM, self._on_signal), (signal.SIGINT, self._on_signal)):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        if hasattr(signal, "SIGHUP"):
            try:
                signal.signal(signal.SIGHUP, self._on_reload_signal)
            except (ValueError, OSError):
                pass

    def _on_signal(self, signum: int, _frame: Any) -> None:
        log.info("Sinal %s recebido; encerrando daemon.", signum)
        self._stop_event.set()

    def _on_reload_signal(self, _signum: int, _frame: Any) -> None:
        self._reload_event.set()

    def _prepare_socket(self) -> None:
        self.socket_file.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_file.exists():
            # Como a trava de instância já foi obtida, um socket remanescente é antigo.
            try:
                self.socket_file.unlink()
            except OSError as exc:
                raise RuntimeError(f"Não foi possível remover socket antigo {self.socket_file}: {exc}") from exc
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(self.socket_file))
            os.chmod(self.socket_file, 0o600)
            server.listen(8)
            server.settimeout(0.25)
        except OSError:
            server.close()
            raise
        self._server = server

    def _accept_loop(self) -> None:
        server = self._server
        assert server is not None
        while not self._stop_event.is_set():
            if self._reload_event.is_set():
                self._reload_event.clear()
                self._reload_config()
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                raise
            thread = threading.Thread(target=self._handle_client, args=(conn,), name="daemon-client", daemon=True)
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
            thread.start()

    def _shutdown(self) -> None:
        self._stop_event.set()
        engine, self._engine = self._engine, None
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                log.exception("Erro ao encerrar o motor no daemon")
        server, self._server = self._server, None
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        with self._sub_lock:
            subscribers, self._subscribers = self._subscribers, []
        for conn in subscribers:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        try:
            if self.socket_file.exists():
                self.socket_file.unlink()
        except OSError:
            pass
        self._lock.release()
        log.info("Daemon encerrado.")

    # -- Comunicação ---------------------------------------------------------
    @staticmethod
    def _send(conn: socket.socket, payload: dict[str, Any]) -> bool:
        try:
            data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            conn.sendall(data)
            return True
        except OSError:
            return False

    def _broadcast_status(self, status: dict[str, Any]) -> None:
        payload = {"event": "status", "status": status}
        with self._sub_lock:
            dead: list[socket.socket] = []
            for conn in self._subscribers:
                if not self._send(conn, payload):
                    dead.append(conn)
            for conn in dead:
                if conn in self._subscribers:
                    self._subscribers.remove(conn)
                try:
                    conn.close()
                except OSError:
                    pass

    def _reload_config(self) -> dict[str, Any]:
        assert self._engine is not None
        config = load_config(self.config_file)
        log.info("Recarregando configuração de %s", self.config_file)
        return self._engine.update_config(config)

    def _dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        assert self._engine is not None
        cmd = str(request.get("cmd") or "")
        try:
            if cmd == "ping":
                return {"ok": True, "pong": True, "pid": os.getpid(), "version": APP_VERSION}
            if cmd == "status":
                return {"ok": True, "status": self._engine.status()}
            if cmd == "reload_config":
                return {"ok": True, "status": self._reload_config()}
            if cmd == "set_automation":
                enabled = bool(request.get("value"))
                # Persiste a alternância para sobreviver a reinícios do daemon.
                cfg = load_config(self.config_file)
                cfg.automation_enabled = enabled
                save_config(cfg, self.config_file)
                return {"ok": True, "status": self._engine.update_config(cfg)}
            if cmd == "force_enable":
                return {"ok": True, "status": self._engine.force_enable()}
            if cmd == "refresh":
                return {"ok": True, "status": self._engine.refresh()}
            if cmd == "shutdown":
                return {"ok": True, "shutdown": True, "status": self._engine.status()}
            return {"ok": False, "error": f"Comando desconhecido: {cmd or '(vazio)'}"}
        except Exception as exc:
            log.exception("Erro ao processar comando '%s'", cmd)
            return {"ok": False, "error": str(exc)}

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5.0)
            buffer = b""
            while b"\n" not in buffer:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buffer += chunk
                if len(buffer) > MAX_LINE:
                    self._send(conn, {"ok": False, "error": "Requisição grande demais."})
                    return
            line = buffer.split(b"\n", 1)[0]
            try:
                request = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(conn, {"ok": False, "error": "JSON inválido."})
                return
            if not isinstance(request, dict):
                self._send(conn, {"ok": False, "error": "Requisição inválida."})
                return
            cmd = str(request.get("cmd") or "")
            if cmd == "subscribe":
                self._serve_subscription(conn)
                return
            response = self._dispatch(request)
            self._send(conn, response)
            if cmd == "shutdown" and response.get("ok"):
                log.info("Comando shutdown recebido da GUI; encerrando daemon.")
                self._stop_event.set()
        except OSError as exc:
            log.debug("Conexão de cliente encerrada: %s", exc)
        finally:
            with self._sub_lock:
                if conn in self._subscribers:
                    self._subscribers.remove(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _serve_subscription(self, conn: socket.socket) -> None:
        assert self._engine is not None
        with self._sub_lock:
            self._subscribers.append(conn)
            self._send(conn, {"event": "status", "status": self._engine.status()})
        conn.settimeout(0.5)
        while not self._stop_event.is_set():
            try:
                data = conn.recv(1024)
                if not data:
                    break
            except socket.timeout:
                continue
            except OSError:
                break


def run_daemon() -> int:
    daemon = AutomationDaemon()
    try:
        daemon.run()
        return 0
    except EngineLockError as exc:
        log.error("%s", exc)
        return 2
    except Exception as exc:
        log.exception("Daemon falhou: %s", exc)
        return 1
