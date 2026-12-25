"""Configuração de log em arquivo rotativo e console."""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path

from .config import data_dir, log_path

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
MAX_BYTES = 512 * 1024
BACKUP_COUNT = 3


def setup_logging(debug: bool = False, path: Path | str | None = None, console: bool = True) -> Path:
    """Configura o logger raiz. Nunca lança exceção por falha de arquivo."""
    target = Path(path) if path is not None else log_path()
    level = logging.DEBUG if debug else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)

    # Evita duplicar handlers quando setup_logging é chamado em testes/GUI.
    for handler in list(root.handlers):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # pragma: no cover - proteção defensiva
            pass

    formatter = logging.Formatter(LOG_FORMAT)
    file_ok = False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            target, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(level)
        root.addHandler(file_handler)
        file_ok = True
    except OSError as exc:
        print(f"[touchpad-auto-disable] Não foi possível abrir o log {target}: {exc}", file=sys.stderr)

    if console and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        stream.setLevel(level)
        root.addHandler(stream)

    if not file_ok:
        logging.getLogger(__name__).warning("Log em arquivo desativado; usando apenas o console.")
    else:
        logging.getLogger(__name__).debug("Log gravado em %s", target)
    return target


def log_file_hint() -> str:
    """Caminho do log para exibir em mensagens de erro."""
    return str(log_path())


def current_log_size() -> int:
    try:
        return log_path().stat().st_size
    except OSError:
        return 0


def ensure_data_dir() -> None:
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        os.chmod(data_dir(), 0o700)
    except OSError:
        pass
