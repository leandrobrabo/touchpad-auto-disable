from __future__ import annotations

import os
import time
from pathlib import Path

from touchpad_auto_disable import autostart
from touchpad_auto_disable.autostart import (
    build_launch_command,
    is_autostart_enabled,
    quote_exec_arg,
    render_autostart,
    set_autostart,
    write_autostart,
)
from touchpad_auto_disable.notifications import send_desktop_notification


def test_quote_exec_arg_desktop_entry_rules():
    assert quote_exec_arg("/usr/bin/app") == "/usr/bin/app"
    assert quote_exec_arg("/caminho com espaco/app") == '"/caminho com espaco/app"'
    assert quote_exec_arg('a"b$c`d') == '"a\\"b\\$c\\`d"'
    assert quote_exec_arg("") == '""'


def test_render_and_write_autostart(xdg_env):
    path = xdg_env / "config" / "autostart" / "touchpad-auto-disable.desktop"
    assert is_autostart_enabled(path) is False

    result = set_autostart(True, command=["/home/user/.local/bin/touchpad-auto-disable", "--minimized"], path=path)
    assert result is True
    content = path.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in content
    assert "Exec=/home/user/.local/bin/touchpad-auto-disable --minimized" in content
    assert "Icon=touchpad-auto-disable" in content
    assert "X-GNOME-Autostart-enabled=true" in content

    # Hidden=true desativa o autostart sem remover o arquivo.
    path.write_text(content + "Hidden=true\n", encoding="utf-8")
    assert is_autostart_enabled(path) is False

    assert set_autostart(False, path=path) is False
    assert not path.exists()
    # Remover duas vezes não levanta erro.
    assert set_autostart(False, path=path) is False


def test_build_launch_command_prefers_env_and_appends_minimized(monkeypatch, xdg_env):
    monkeypatch.setenv("TOUCHPAD_AUTO_DISABLE_BIN", "/opt/app/touchpad-auto-disable")
    cmd = build_launch_command(minimized=True)
    assert cmd == ["/opt/app/touchpad-auto-disable", "--minimized"]
    cmd = build_launch_command(minimized=False)
    assert cmd == ["/opt/app/touchpad-auto-disable"]
    monkeypatch.setenv("TOUCHPAD_AUTO_DISABLE_BIN", "/opt/app com espaço/touchpad-auto-disable")
    cmd = build_launch_command(minimized=True)
    assert cmd == ["/opt/app com espaço/touchpad-auto-disable", "--minimized"]
    # O caminho com espaços é colocado entre aspas no arquivo .desktop.
    assert 'Exec="/opt/app com espaço/touchpad-auto-disable" --minimized' in render_autostart(cmd)


def test_write_autostart_default_path_uses_xdg(xdg_env, monkeypatch):
    monkeypatch.setenv("TOUCHPAD_AUTO_DISABLE_BIN", "/usr/local/bin/touchpad-auto-disable")
    path = write_autostart()
    assert path == xdg_env / "config" / "autostart" / "touchpad-auto-disable.desktop"
    assert "--minimized" in path.read_text(encoding="utf-8")
    assert is_autostart_enabled() is True


def test_send_notification_respects_env_and_missing_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("TOUCHPAD_AUTO_DISABLE_NO_NOTIFY", "1")
    assert send_desktop_notification("Titulo", "Corpo") is False

    monkeypatch.delenv("TOUCHPAD_AUTO_DISABLE_NO_NOTIFY", raising=False)
    monkeypatch.setattr("touchpad_auto_disable.notifications.shutil.which", lambda _name: None)
    assert send_desktop_notification("Titulo", "Corpo") is False

    marker = tmp_path / "notified"
    fake = tmp_path / "notify-send"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {marker}\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr("touchpad_auto_disable.notifications.shutil.which", lambda _name: str(fake))
    assert send_desktop_notification("Mouse conectado", "Touchpad desativado", urgency="invalida") is True
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not marker.exists():
        time.sleep(0.02)
    assert marker.exists()
    args = marker.read_text(encoding="utf-8")
    assert "--urgency\nnormal" in args
    assert "Mouse conectado" in args and "Touchpad desativado" in args


def test_autostart_path_constant_under_xdg_config(xdg_env):
    assert autostart.autostart_path() == Path(os.environ["XDG_CONFIG_HOME"]) / "autostart" / "touchpad-auto-disable.desktop"
