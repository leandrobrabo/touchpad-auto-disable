from __future__ import annotations

import json

from touchpad_auto_disable import config as cfgmod
from touchpad_auto_disable.config import (
    Config,
    config_path,
    is_device_ignored,
    load_config,
    save_config,
)


def test_defaults_when_file_missing(xdg_env):
    cfg = load_config()
    assert cfg == Config()
    assert cfg.automation_enabled is True
    assert cfg.notifications is True
    assert cfg.detection_delay_ms == 350
    assert cfg.ignored_devices == []
    assert config_path() == xdg_env / "config" / "touchpad-auto-disable" / "config.json"


def test_save_and_load_roundtrip(xdg_env):
    cfg = Config(
        automation_enabled=False,
        autostart=True,
        start_minimized=True,
        notifications=False,
        detection_delay_ms=750,
        ignored_devices=["Logitech", "Mouse  Bluetooth", "logitech", "  "],
    )
    path = save_config(cfg)
    assert path.exists()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert raw["ignored_devices"] == ["Logitech", "Mouse Bluetooth"]
    loaded = load_config()
    assert loaded.automation_enabled is False
    assert loaded.autostart is True
    assert loaded.start_minimized is True
    assert loaded.notifications is False
    assert loaded.detection_delay_ms == 750
    assert loaded.ignored_devices == ["Logitech", "Mouse Bluetooth"]
    assert not list(path.parent.glob("*.tmp"))


def test_invalid_json_and_unknown_fields(xdg_env):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ isto não é json", encoding="utf-8")
    assert load_config() == Config()
    path.write_text(json.dumps({"automation_enabled": "nao", "notifications": "sim", "detection_delay_ms": 99999, "ignored_devices": "Logitech", "extra": 1}))
    cfg = load_config()
    assert cfg.automation_enabled is False
    assert cfg.notifications is True
    assert cfg.detection_delay_ms == 10000
    assert cfg.ignored_devices == ["Logitech"]


def test_normalization_clamps_and_handles_types():
    cfg = Config.from_dict({"detection_delay_ms": -5, "ignored_devices": ["A", 42, "a", "B"], "autostart": "yes", "start_minimized": 1})
    cfg = cfg.normalized()
    assert cfg.detection_delay_ms == 0
    assert cfg.ignored_devices == ["A", "B"]
    assert cfg.autostart is True
    assert cfg.start_minimized is True
    assert Config.from_dict("não é dict") == Config()


def test_ignore_matching_substring_case_and_glob():
    patterns = ["logitech", "HyperX*", "*VirtualBox*"]
    assert is_device_ignored("Logitech USB Receiver", "", patterns)
    assert is_device_ignored("HyperX Pulsefire", "", patterns)
    assert is_device_ignored("VirtualBox USB Tablet", "", patterns)
    assert not is_device_ignored("Microsoft Basic Mouse", "", patterns)
    assert is_device_ignored("Qualquer", "/devices/usb/1-2/hyperx", ["*hyperx"])
    assert not is_device_ignored("Mouse", "", ["", "  "])


def test_save_is_atomic_and_handles_corrupt_target(xdg_env):
    target = xdg_env / "custom" / "config.json"
    target.parent.mkdir(parents=True)
    target.write_text("corrompido", encoding="utf-8")
    assert load_config(target) == Config()
    save_config(Config(detection_delay_ms=0), target)
    assert load_config(target).detection_delay_ms == 0
    assert cfgmod.APP_ID == "touchpad-auto-disable"
