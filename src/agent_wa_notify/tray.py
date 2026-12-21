"""Cross-platform System Tray / Menu Bar app for agent-wa-notify.

- Windows: Taskbar notification area (bottom-right)
- macOS:   Menu bar status icon (top-right)
- Linux:   System tray / AppIndicator
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .autostart import disable_autostart, enable_autostart, is_autostart_enabled, resolve_tray_argv
from .config import (
    auto_resume_if_paused_by_quit,
    get_app_dir,
    get_config_path,
    get_log_path,
    load_config,
    save_config,
)
from .dispatcher import _acquire_worker_lock, _is_pid_alive
from .events import AgentEvent
from .gui import launch_gui_background
from .watcher import SessionLimitWatcher
from .whatsapp import interactive_login, send_events_batch

logger = logging.getLogger("agent_wa_notify.tray")


def create_tray_icon_image(enabled: bool, size: int = 64) -> Any:
    """Generate a crisp 64x64 WhatsApp-style ON (green) or OFF (muted gray/red) icon."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 4
    bg = (37, 211, 102, 255) if enabled else (115, 120, 130, 255)
    ring = (255, 255, 255, 240)

    # Outer chat-bubble circle
    draw.ellipse((pad, pad, size - pad, size - pad), fill=bg, outline=ring, width=3)

    if enabled:
        # Clean checkmark inside the green circle
        draw.line(
            [
                (int(size * 0.28), int(size * 0.52)),
                (int(size * 0.44), int(size * 0.67)),
                (int(size * 0.72), int(size * 0.34)),
            ],
            fill=(255, 255, 255, 255),
            width=6,
            joint="curve",
        )
    else:
        # Pause bars inside gray circle + small red status dot
        bar_w = max(5, size // 10)
        y1, y2 = int(size * 0.30), int(size * 0.70)
        x1 = int(size * 0.33)
        x2 = int(size * 0.55)
        draw.rounded_rectangle((x1, y1, x1 + bar_w, y2), radius=2, fill=(255, 255, 255, 255))
        draw.rounded_rectangle((x2, y1, x2 + bar_w, y2), radius=2, fill=(255, 255, 255, 255))
        dot = int(size * 0.28)
        draw.ellipse((size - dot - 2, size - dot - 2, size - 2, size - 2), fill=(235, 68, 68, 255))

    return img


def _open_path_in_os(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch()
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def is_tray_running() -> bool:
    """Return True if a single-instance tray process is currently alive."""
    lock_path = get_app_dir() / "tray.lock"
    if not lock_path.exists():
        return False
    try:
        raw_pid = lock_path.read_text(encoding="ascii", errors="ignore").strip()
        return raw_pid.isdigit() and _is_pid_alive(int(raw_pid))
    except OSError:
        return False


def ensure_tray_running() -> bool:
    """Start the background system tray icon if it is not already running."""
    if is_tray_running():
        return False
    spawn_tray_background()
    return True


def spawn_tray_background() -> None:
    """Launch the tray app detached in the background with no console window."""
    cmd = resolve_tray_argv()
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def run_tray() -> int:
    """Start the blocking system tray event loop (single-instance)."""
    log_path = get_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    import pystray

    lock_path = get_app_dir() / "tray.lock"
    if not _acquire_worker_lock(lock_path, stale_seconds=86400):
        print("agent-wa-notify tray zaten çalışıyor.")
        return 0

    stop_sync = threading.Event()
    initial_cfg = auto_resume_if_paused_by_quit()
    last_state = {"enabled": initial_cfg.enabled}

    def _lang() -> str:
        return load_config().language

    def _title_for(enabled: bool) -> str:
        if _lang() == "en":
            return f"agent-wa-notify ({'ON' if enabled else 'OFF'})"
        return f"agent-wa-notify ({'AÇIK' if enabled else 'KAPALI'})"

    def _status_label(_item: Any) -> str:
        cfg = load_config()
        if cfg.language == "en":
            state = "ON (Active)" if cfg.enabled else "OFF (Paused)"
            return f"Status: {state} — {cfg.group_name}"
        state = "AÇIK (Aktif)" if cfg.enabled else "KAPALI (Duraklatıldı)"
        return f"Durum: {state} — {cfg.group_name}"

    def _toggle_label(_item: Any) -> str:
        cfg = load_config()
        if cfg.language == "en":
            return "Pause Notifications" if cfg.enabled else "Enable Notifications"
        return "Bildirimleri Kapat (Duraklat)" if cfg.enabled else "Bildirimleri Aç"

    def _refresh_icon(icon: Any, enabled: bool) -> None:
        last_state["enabled"] = enabled
        icon.icon = create_tray_icon_image(enabled)
        icon.title = _title_for(enabled)
        try:
            icon.update_menu()
        except Exception:  # noqa: BLE001
            pass

    def _on_toggle(icon: Any, _item: Any) -> None:
        cfg = load_config()
        cfg.enabled = not cfg.enabled
        cfg.paused_by_quit = False
        save_config(cfg)
        _refresh_icon(icon, cfg.enabled)

    def _on_toggle_limit_notify(icon: Any, _item: Any) -> None:
        cfg = load_config()
        cfg.notify_on_limit = not cfg.notify_on_limit
        save_config(cfg)
        try:
            icon.update_menu()
        except Exception:  # noqa: BLE001
            pass

    def _on_test(_icon: Any, _item: Any) -> None:
        def _worker() -> None:
            try:
                cfg = load_config()
                ev = AgentEvent(
                    agent="antigravity",
                    kind="completed",
                    project="TrayTest",
                    summary="Sistem tepsisinden test bildirimi!",
                    raw_reason="TRAY_TEST",
                )
                send_events_batch([ev], cfg)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Tray test failed: %s", exc)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_login(_icon: Any, _item: Any) -> None:
        def _worker() -> None:
            try:
                interactive_login(load_config())
            except Exception as exc:  # noqa: BLE001
                logger.exception("Tray login failed: %s", exc)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_open_log(_icon: Any, _item: Any) -> None:
        _open_path_in_os(get_log_path())

    def _on_open_config(_icon: Any, _item: Any) -> None:
        cfg_path = get_config_path()
        if not cfg_path.exists():
            save_config(load_config(), cfg_path)
        _open_path_in_os(cfg_path)

    def _on_toggle_autostart(icon: Any, _item: Any) -> None:
        if is_autostart_enabled():
            disable_autostart()
        else:
            enable_autostart()
        try:
            icon.update_menu()
        except Exception:  # noqa: BLE001
            pass

    def _on_open_gui(_icon: Any, _item: Any) -> None:
        launch_gui_background()

    def _on_hide_tray(icon: Any, _item: Any) -> None:
        stop_sync.set()
        icon.stop()

    def _on_quit(icon: Any, _item: Any) -> None:
        # Quitting the app pauses notifications and marks paused_by_quit=True so
        # relaunching the app later automatically resumes notifications!
        cfg = load_config()
        cfg.enabled = False
        cfg.paused_by_quit = True
        save_config(cfg)
        qdir = get_app_dir() / "queue"
        if qdir.exists():
            for f in qdir.glob("*.json"):
                f.unlink(missing_ok=True)
        stop_sync.set()
        icon.stop()

    is_en = _lang() == "en"
    menu = pystray.Menu(
        pystray.MenuItem(_status_label, None, enabled=False),
        pystray.MenuItem("Open Control Panel" if is_en else "Kontrol Panelini Aç", _on_open_gui, default=True),
        pystray.MenuItem(_toggle_label, _on_toggle),
        pystray.MenuItem(
            "Notify on Rate Limit / Quota Hit" if is_en else "Limit / Kota (Hit) Bildirimi",
            _on_toggle_limit_notify,
            checked=lambda _item: load_config().notify_on_limit,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Send Test Notification" if is_en else "Test Bildirimi Gönder", _on_test),
        pystray.MenuItem("WhatsApp QR Login" if is_en else "WhatsApp QR Girişi", _on_login),
        pystray.MenuItem("Open Log File" if is_en else "Log Dosyasını Aç", _on_open_log),
        pystray.MenuItem("Open Config File" if is_en else "Ayar Dosyasını Aç", _on_open_config),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Start on Login" if is_en else "Bilgisayar Açılınca Başlat",
            _on_toggle_autostart,
            checked=lambda _item: is_autostart_enabled(),
        ),
        pystray.MenuItem(
            "Hide Tray Icon Only" if is_en else "Sadece İkonu Gizle",
            _on_hide_tray,
        ),
        pystray.MenuItem(
            "Quit (Stop Notifications)" if is_en else "Çıkış (Bildirimleri Durdur)",
            _on_quit,
        ),
    )

    icon = pystray.Icon(
        "agent-wa-notify",
        create_tray_icon_image(last_state["enabled"]),
        _title_for(last_state["enabled"]),
        menu,
    )

    def _sync_loop() -> None:
        while not stop_sync.wait(2.0):
            try:
                cur = load_config().enabled
                if cur != last_state["enabled"]:
                    _refresh_icon(icon, cur)
            except Exception:  # noqa: BLE001
                pass

    sync_thread = threading.Thread(target=_sync_loop, daemon=True)
    sync_thread.start()

    # Background session watcher catches Codex / Claude / Antigravity rate-limit hits
    # even when the agent aborts without invoking its Stop / notify hook!
    watcher = SessionLimitWatcher(poll_interval=3.0)
    watch_thread = threading.Thread(target=watcher.run_forever, args=(stop_sync,), daemon=True)
    watch_thread.start()

    try:
        icon.run()
    except Exception:  # noqa: BLE001
        logger.exception("System tray exited with an unexpected error")
        return 1
    finally:
        stop_sync.set()
        lock_path.unlink(missing_ok=True)
    return 0


def main() -> int:
    return run_tray()


if __name__ == "__main__":
    raise SystemExit(main())
