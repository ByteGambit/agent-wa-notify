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


def resolve_ui_argv(platform: str | None = None) -> list[str]:
    """Return an absolute command argv that launches the Control Panel GUI."""
    plat = platform or sys.platform
    is_win = plat == "win32"
    ui_name = "agent-wa-notify-ui.exe" if is_win else "agent-wa-notify-ui"

    exe = shutil.which(ui_name)
    if not exe:
        candidate = Path.home() / ".local" / "bin" / ui_name
        if candidate.exists():
            exe = str(candidate)
    if exe:
        return [exe]

    if is_win:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        py = str(pythonw) if pythonw.exists() else sys.executable
        return [py, "-m", "agent_wa_notify.gui"]
    return [sys.executable, "-m", "agent_wa_notify.gui"]


def create_app_shortcuts(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: Path | None = None,
) -> list[Path]:
    """Create clickable Desktop / App Menu shortcuts on Windows, macOS, or Linux."""
    import subprocess
    from .config import get_app_dir
    from .tray import create_tray_icon_image

    plat = platform or sys.platform
    base_home = home or Path.home()
    app_dir = get_app_dir()
    app_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    ui_cmd = resolve_ui_argv(plat)

    if plat == "win32":
        ico_path = app_dir / "icon.ico"
        img = create_tray_icon_image(True, size=256)
        img.save(ico_path, format="ICO", sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)])

        roaming = appdata or Path(os.environ.get("APPDATA", base_home / "AppData" / "Roaming"))
        targets = [
            base_home / "Desktop" / "Agent WA Notify.lnk",
            roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Agent WA Notify.lnk",
        ]
        target_exe = ui_cmd[0].replace("'", "''")
        target_args = " ".join(ui_cmd[1:]).replace("'", "''")
        icon_loc = f"{ico_path},0".replace("'", "''")
        for lnk in targets:
            lnk.parent.mkdir(parents=True, exist_ok=True)
            lnk_str = str(lnk).replace("'", "''")
            ps = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$sc = $ws.CreateShortcut('{lnk_str}'); "
                f"$sc.TargetPath = '{target_exe}'; "
                f"$sc.Arguments = '{target_args}'; "
                f"$sc.IconLocation = '{icon_loc}'; "
                "$sc.Description = 'agent-wa-notify Control Panel'; "
                "$sc.Save()"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
            created.append(lnk)
        return created

    if plat == "darwin":
        cmd_path = base_home / "Desktop" / "Agent WA Notify.command"
        cmd_path.parent.mkdir(parents=True, exist_ok=True)
        exec_line = " ".join(shlex.quote(p) for p in ui_cmd)
        cmd_path.write_text(f"#!/bin/sh\nnohup {exec_line} >/dev/null 2>&1 &\n", encoding="utf-8")
        cmd_path.chmod(0o755)
        created.append(cmd_path)
        return created

    # Linux (.desktop in ~/.local/share/applications)
    png_path = app_dir / "icon.png"
    create_tray_icon_image(True, size=256).save(png_path, format="PNG")
    desktop_path = base_home / ".local" / "share" / "applications" / "agent-wa-notify.desktop"
    desktop_path.parent.mkdir(parents=True, exist_ok=True)
    exec_line = " ".join(shlex.quote(p) for p in ui_cmd)
    desktop_path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Agent WA Notify\n"
        "Comment=WhatsApp Web Event notifier Control Panel\n"
        f"Exec={exec_line}\n"
        f"Icon={png_path}\n"
        "Terminal=false\n"
        "Categories=Development;Utility;\n",
        encoding="utf-8",
    )
    created.append(desktop_path)
    return created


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
