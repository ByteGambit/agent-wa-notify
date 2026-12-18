"""Cross-platform login autostart helpers for agent-wa-notify tray app.

- Windows: %APPDATA%/Microsoft/Windows/Start Menu/Programs/Startup/agent-wa-notify-tray.vbs
- macOS:   ~/Library/LaunchAgents/com.bytegambit.agent-wa-notify.plist
- Linux:   ~/.config/autostart/agent-wa-notify.desktop
"""

from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import sys
from pathlib import Path

MACOS_LABEL = "com.bytegambit.agent-wa-notify"


def resolve_tray_argv(platform: str | None = None) -> list[str]:
    """Return an absolute command argv that launches the GUI tray app silently."""
    plat = platform or sys.platform
    is_win = plat == "win32"
    tray_name = "agent-wa-notify-tray.exe" if is_win else "agent-wa-notify-tray"

    exe = shutil.which(tray_name)
    if not exe:
        candidate = Path.home() / ".local" / "bin" / tray_name
        if candidate.exists():
            exe = str(candidate)
    if exe:
        return [exe]

    if is_win:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        py = str(pythonw) if pythonw.exists() else sys.executable
        return [py, "-m", "agent_wa_notify.tray"]
    return [sys.executable, "-m", "agent_wa_notify.tray"]


def get_autostart_path(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: Path | None = None,
) -> Path:
    plat = platform or sys.platform
    base_home = home or Path.home()

    if plat == "win32":
        roaming = appdata or Path(os.environ.get("APPDATA", base_home / "AppData" / "Roaming"))
        return (
            roaming
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
            / "agent-wa-notify-tray.vbs"
        )
    if plat == "darwin":
        return base_home / "Library" / "LaunchAgents" / f"{MACOS_LABEL}.plist"
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", base_home / ".config")) if home is None else (base_home / ".config")
    return xdg_config / "autostart" / "agent-wa-notify.desktop"


def is_autostart_enabled(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: Path | None = None,
) -> bool:
    return get_autostart_path(platform=platform, home=home, appdata=appdata).exists()


def enable_autostart(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: Path | None = None,
    argv: list[str] | None = None,
) -> Path:
    plat = platform or sys.platform
    path = get_autostart_path(platform=plat, home=home, appdata=appdata)
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = argv or resolve_tray_argv(plat)

    if plat == "win32":
        # VBScript launches the tray app completely silently (no console flash)
        escaped = " ".join(f'""{part}""' if " " in part else part for part in cmd)
        vbs = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.Run "{escaped}", 0, False\n'
        )
        path.write_text(vbs, encoding="utf-8")
        return path

    if plat == "darwin":
        plist_data = {
            "Label": MACOS_LABEL,
            "ProgramArguments": cmd,
            "RunAtLoad": True,
            "KeepAlive": False,
        }
        path.write_bytes(plistlib.dumps(plist_data))
        return path

    # Linux XDG desktop autostart
    exec_line = " ".join(shlex.quote(part) for part in cmd)
    desktop = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=agent-wa-notify\n"
        "Comment=WhatsApp Web Event notifier for coding agents\n"
        f"Exec={exec_line}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    path.write_text(desktop, encoding="utf-8")
    return path


def disable_autostart(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: Path | None = None,
) -> bool:
    path = get_autostart_path(platform=platform, home=home, appdata=appdata)
    if not path.exists():
        return False
    path.unlink()
    return True
