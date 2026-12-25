"""Autostart via arquivo XDG em ~/.config/autostart."""
from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Sequence

from .config import APP_ID, APP_NAME, autostart_path

log = logging.getLogger(__name__)

_NEEDS_QUOTE = re.compile(r'[\s"\'\\><~|&;$*?#()`]')


def quote_exec_arg(arg: str) -> str:
    """Aspas no formato Exec da especificação Desktop Entry."""
    if arg and not _NEEDS_QUOTE.search(arg):
        return arg
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return f'"{escaped}"'


def build_launch_command(minimized: bool = True) -> list[str]:
    """Comando para iniciar a GUI (prefere o wrapper instalado)."""
    candidates: list[list[str]] = []
    env_bin = os.environ.get("TOUCHPAD_AUTO_DISABLE_BIN", "").strip()
    if env_bin:
        candidates.append([env_bin])
    if getattr(sys, "frozen", False):
        candidates.append([sys.executable])
    else:
        local_wrapper = Path.home() / ".local" / "bin" / APP_ID
        if local_wrapper.exists():
            candidates.append([str(local_wrapper)])
        found = shutil.which(APP_ID)
        if found:
            candidates.append([found])
        repo_launcher = Path(__file__).resolve().parent.parent / "run.py"
        if repo_launcher.exists():
            candidates.append([sys.executable, str(repo_launcher)])
        candidates.append([sys.executable, "-m", "touchpad_auto_disable"])
    command = list(candidates[0])
    if minimized and "--minimized" not in command:
        command.append("--minimized")
    return command


def render_autostart(command: Sequence[str], name: str = APP_NAME, icon: str = APP_ID) -> str:
    exec_line = " ".join(quote_exec_arg(part) for part in command)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        f"Name={name}\n"
        "Comment=Desativa o touchpad automaticamente quando um mouse externo é conectado\n"
        f"Exec={exec_line}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Utility;HardwareSettings;\n"
        "StartupNotify=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def write_autostart(
    command: Sequence[str] | None = None,
    path: Path | str | None = None,
) -> Path:
    """Cria/atualiza o arquivo de autostart."""
    target = Path(path) if path is not None else autostart_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = list(command) if command is not None else build_launch_command(minimized=True)
    target.write_text(render_autostart(cmd), encoding="utf-8")
    log.info("Autostart habilitado: %s (%s)", target, " ".join(cmd))
    return target


def remove_autostart(path: Path | str | None = None) -> None:
    target = Path(path) if path is not None else autostart_path()
    try:
        target.unlink()
        log.info("Autostart removido: %s", target)
    except FileNotFoundError:
        pass


def set_autostart(enabled: bool, command: Sequence[str] | None = None, path: Path | str | None = None) -> bool:
    """Ativa/desativa o autostart e devolve o estado final."""
    if enabled:
        write_autostart(command=command, path=path)
    else:
        remove_autostart(path=path)
    return is_autostart_enabled(path)


def is_autostart_enabled(path: Path | str | None = None) -> bool:
    target = Path(path) if path is not None else autostart_path()
    try:
        content = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "[Desktop Entry]" in content and not re.search(r"^Hidden\s*=\s*true\s*$", content, re.I | re.M)
