"""Tests for ON/OFF toggle, CLI commands, and cross-platform autostart/tray."""

import json
import plistlib
from pathlib import Path

from agent_wa_notify.autostart import (
    disable_autostart,
    enable_autostart,
    is_autostart_enabled,
)
from agent_wa_notify.cli import main as cli_main
from agent_wa_notify.config import NotifyConfig, load_config, save_config
from agent_wa_notify.dispatcher import handle_hook_invocation


def test_enabled_false_blocks_hook_dispatch(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(tmp_path))
    save_config(NotifyConfig(enabled=False, group_name="Test Group"))

    payload = json.dumps({"terminationReason": "NO_TOOL_CALL", "fullyIdle": True})
    sent = handle_hook_invocation("antigravity", payload, spawn_worker=False)
    assert sent is False
    assert not list((tmp_path / "queue").glob("*.json"))


def test_cli_on_off_toggle(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(tmp_path))
    save_config(NotifyConfig(enabled=True, group_name="Demo"))

    assert cli_main(["off"]) == 0
    assert load_config().enabled is False

    assert cli_main(["on"]) == 0
    assert load_config().enabled is True

    assert cli_main(["toggle"]) == 0
    assert load_config().enabled is False

    assert cli_main(["toggle"]) == 0
    assert load_config().enabled is True


def test_autostart_windows_macos_linux(tmp_path: Path):
    # Windows (.vbs)
    win_path = enable_autostart(
        platform="win32",
        home=tmp_path,
        appdata=tmp_path / "Roaming",
        argv=[r"C:\Users\demo\.local\bin\agent-wa-notify-tray.exe"],
    )
    assert win_path.exists()
    assert win_path.suffix == ".vbs"
    assert "WshShell.Run" in win_path.read_text(encoding="utf-8")
    assert is_autostart_enabled(platform="win32", home=tmp_path, appdata=tmp_path / "Roaming")
    assert disable_autostart(platform="win32", home=tmp_path, appdata=tmp_path / "Roaming") is True
    assert not win_path.exists()

    # macOS (.plist)
    mac_path = enable_autostart(
        platform="darwin",
        home=tmp_path,
        argv=["/Users/demo/.local/bin/agent-wa-notify-tray"],
    )
    assert mac_path.exists()
    plist = plistlib.loads(mac_path.read_bytes())
    assert plist["RunAtLoad"] is True
    assert plist["ProgramArguments"] == ["/Users/demo/.local/bin/agent-wa-notify-tray"]
    assert disable_autostart(platform="darwin", home=tmp_path) is True

    # Linux (.desktop)
    lin_path = enable_autostart(
        platform="linux",
        home=tmp_path,
        argv=["/home/demo/.local/bin/agent-wa-notify-tray"],
    )
    assert lin_path.exists()
    desktop_text = lin_path.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in desktop_text
    assert "Exec=/home/demo/.local/bin/agent-wa-notify-tray" in desktop_text
    assert disable_autostart(platform="linux", home=tmp_path) is True
