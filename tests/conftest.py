"""Fixtures compartilhadas: isolamento XDG e QApplication offscreen."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TOUCHPAD_AUTO_DISABLE_NO_NOTIFY", "1")


@pytest.fixture
def xdg_env(tmp_path, monkeypatch):
    """Isola config, dados e runtime do usuário real."""
    config_home = tmp_path / "config"
    data_home = tmp_path / "data"
    runtime = tmp_path / "run"
    runtime.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("TOUCHPAD_AUTO_DISABLE_NO_NOTIFY", "1")
    return tmp_path


@pytest.fixture(scope="session")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["pytest"])
    app.setStyle("Fusion")
    yield app
    app.processEvents()
