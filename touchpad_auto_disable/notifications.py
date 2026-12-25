"""Notificações desktop via notify-send (fallback seguro quando ausente)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess

from .config import APP_NAME

log = logging.getLogger(__name__)


def notifications_disabled_by_env() -> bool:
    return os.environ.get("TOUCHPAD_AUTO_DISABLE_NO_NOTIFY", "").strip().lower() in {"1", "true", "yes"}


def notify_send_available() -> bool:
    return shutil.which("notify-send") is not None


def send_desktop_notification(title: str, body: str, icon: str = "input-mouse", urgency: str = "normal") -> bool:
    """Envia uma notificação sem bloquear. Retorna True se o processo foi iniciado."""
    if notifications_disabled_by_env():
        return False
    binary = shutil.which("notify-send")
    if not binary:
        log.debug("notify-send indisponível; notificação ignorada: %s", title)
        return False
    command = [
        binary,
        "--app-name",
        APP_NAME,
        "--icon",
        icon,
        "--urgency",
        urgency if urgency in {"low", "normal", "critical"} else "normal",
        title,
        body,
    ]
    try:
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as exc:
        log.warning("Falha ao executar notify-send: %s", exc)
        return False
