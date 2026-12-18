"""Cross-platform (Windows, macOS, Linux) compatibility tests."""

from pathlib import Path

from agent_wa_notify.dispatcher import _acquire_worker_lock
from agent_wa_notify.hooks import _quote_cmd
from agent_wa_notify.whatsapp import (
    get_browser_channels,
    get_default_user_agent,
    get_select_all_shortcut,
)


def test_select_all_shortcut_per_os():
    assert get_select_all_shortcut("darwin") == "Meta+A"
    assert get_select_all_shortcut("win32") == "Control+A"
    assert get_select_all_shortcut("linux") == "Control+A"


def test_user_agent_per_os():
    assert "Macintosh" in get_default_user_agent("darwin")
    assert "Linux" in get_default_user_agent("linux")
    assert "Windows" in get_default_user_agent("win32")


def test_browser_channels_per_os():
    assert get_browser_channels("auto", "linux") == ["chrome", "chromium", None]
    assert get_browser_channels("auto", "darwin") == ["chrome", "msedge", None]
    assert get_browser_channels("auto", "win32") == ["chrome", "msedge", None]
    assert get_browser_channels("chromium", "linux") == [None]


def test_command_quoting_windows_vs_posix():
    argv = ["/Users/john doe/.local/bin/agent-wa-notify", "hook", "--agent", "antigravity"]
    posix_cmd = _quote_cmd(argv, is_windows=False)
    assert "'/Users/john doe/.local/bin/agent-wa-notify'" in posix_cmd

    win_argv = [r"C:\Program Files\agent-wa-notify.exe", "hook", "--agent", "antigravity"]
    win_cmd = _quote_cmd(win_argv, is_windows=True)
    assert '"C:\\Program Files\\agent-wa-notify.exe"' in win_cmd


def test_dead_pid_lock_recovery(tmp_path: Path):
    lock_path = tmp_path / "worker.lock"
    # Write an almost certainly non-existent PID
    lock_path.write_text("99999999", encoding="ascii")
    assert _acquire_worker_lock(lock_path, stale_seconds=9999) is True
    lock_path.unlink(missing_ok=True)
