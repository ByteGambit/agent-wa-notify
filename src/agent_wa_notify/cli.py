"""Command-line interface for agent-wa-notify."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .autostart import (
    create_app_shortcuts,
    disable_autostart,
    enable_autostart,
    get_autostart_path,
    is_autostart_enabled,
)
from .config import (
    NotifyConfig,
    get_config_path,
    get_log_path,
    get_profile_dir,
    load_config,
    save_config,
)
from .dispatcher import handle_hook_invocation, run_worker_once
from .events import AgentEvent
from .handoff import build_handoff_package
from .hooks import (
    contains_hook_marker,
    get_antigravity_hooks_path,
    get_claude_settings_path,
    get_codex_config_path,
    get_opencode_plugin_path,
    install_all_hooks,
    uninstall_all_hooks,
)
from .gui import launch_gui_background, run_gui
from .tray import run_tray, spawn_tray_background
from .watcher import SessionLimitWatcher
from .whatsapp import interactive_login, send_events_batch

ALL_AGENTS = ["antigravity", "claude-code", "codex", "opencode"]


def _prompt(label: str, default: str) -> str:
    raw = input(f"{label} [{default}]: ").strip()
    return raw if raw else default


def _prompt_bool(label: str, default: bool) -> bool:
    hint = "E/h" if default else "e/H"
    raw = input(f"{label} ({hint}): ").strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes", "e", "evet", "1", "true"}


def cmd_setup(_args: argparse.Namespace) -> int:
    cfg = load_config()
    print("=== agent-wa-notify Kurulum Sihirbazı ===\n")
    print(
        "İpucu: WhatsApp 'Etkinlik (Event)' özelliği sadece gruplarda çalışır.\n"
        "Kendine özel tek kişilik bildirim grubu açmak için: WhatsApp'ta 1 kişiyle\n"
        "grup oluştur → o kişiyi gruptan çıkar → artık sadece sana ait bildirim grubun var!\n"
    )

    cfg.group_name = _prompt("WhatsApp grup adı", cfg.group_name)
    delay_raw = _prompt("Etkinlik kaç dakika sonraya kurulsun?", str(cfg.event_delay_minutes))
    try:
        cfg.event_delay_minutes = max(1, int(delay_raw))
    except ValueError:
        cfg.event_delay_minutes = 1

    cfg.language = _prompt("Bildirim dili (tr / en)", cfg.language).lower()
    if cfg.language not in {"tr", "en"}:
        cfg.language = "tr"

    cfg.use_whatsapp_event = _prompt_bool(
        "WhatsApp Etkinlik (+dk) olarak gönderilsin mi? (Hayır dersen normal mesaj atar)",
        cfg.use_whatsapp_event,
    )
    cfg.fallback_to_message = _prompt_bool(
        "Etkinlik açılamazsa normal mesaja düşsün mü? (Önerilen)",
        cfg.fallback_to_message,
    )

    print("\nHangi ajanların resmi hook'ları bağlansın?")
    selected: list[str] = []
    for agent in ALL_AGENTS:
        if _prompt_bool(f"  - {agent}", agent in cfg.enabled_agents):
            selected.append(agent)
    cfg.enabled_agents = selected or ALL_AGENTS

    saved = save_config(cfg)
    print(f"\n✅ Ayarlar kaydedildi: {saved}")

    if selected:
        installed = install_all_hooks(selected)
        print("\n✅ Resmi hook'lar kuruldu:")
        for agent, path in installed.items():
            print(f"  - {agent}: {path}")

    if _prompt_bool("\nŞimdi WhatsApp Web QR girişi yapılsın mı?", True):
        interactive_login(cfg)

    if _prompt_bool("\nBilgisayar açılınca sistem tepsisi (sağ alt ikon) otomatik başlasın mı?", True):
        p = enable_autostart()
        print(f"✅ Otomatik başlatma eklendi: {p}")

    if _prompt_bool("Masaüstü / Başlat Menüsü kısayolu oluşturulsun mu?", True):
        for sc in create_app_shortcuts():
            print(f"✅ Kısayol oluşturuldu: {sc}")

    if _prompt_bool("Sistem tepsisi ikonunu şimdi başlatayım mı?", True):
        spawn_tray_background()
        print("✅ Sistem tepsisi ikonu başlatıldı (sağ alt / menü çubuğundan açıp kapatabilirsin)!")

    print("\nKurulum tamam! Test için çalıştırabilirsin:")
    print("  agent-wa-notify test")
    return 0


def cmd_on(_args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg.enabled = True
    cfg.paused_by_quit = False
    save_config(cfg)
    print("✅ agent-wa-notify AÇILDI (bildirimler aktif).")
    return 0


def cmd_off(_args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg.enabled = False
    cfg.paused_by_quit = False
    save_config(cfg)
    print("⏸️ agent-wa-notify KAPATILDI (bildirimler duraklatıldı).")
    return 0


def cmd_toggle(_args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg.enabled = not cfg.enabled
    cfg.paused_by_quit = False
    save_config(cfg)
    if cfg.enabled:
        print("✅ agent-wa-notify AÇILDI (bildirimler aktif).")
    else:
        print("⏸️ agent-wa-notify KAPATILDI (bildirimler duraklatıldı).")
    return 0


def cmd_tray(args: argparse.Namespace) -> int:
    if args.background:
        spawn_tray_background()
        print("✅ Sistem tepsisi ikonu arka planda başlatıldı.")
        return 0
    return run_tray()


def cmd_ui(args: argparse.Namespace) -> int:
    if args.background:
        launch_gui_background()
        return 0
    return run_gui()


def cmd_shortcut(_args: argparse.Namespace) -> int:
    paths = create_app_shortcuts()
    for p in paths:
        print(f"✅ Kısayol oluşturuldu: {p}")
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    if args.action == "enable":
        path = enable_autostart()
        print(f"✅ Otomatik başlatma açıldı: {path}")
        return 0
    if args.action == "disable":
        removed = disable_autostart()
        print("⏸️ Otomatik başlatma kapatıldı." if removed else "Otomatik başlatma zaten kapalı.")
        return 0
    enabled = is_autostart_enabled()
    print(f"Autostart: {'ENABLED' if enabled else 'disabled'} ({get_autostart_path()})")
    return 0


def cmd_login(_args: argparse.Namespace) -> int:
    cfg = load_config()
    ok = interactive_login(cfg)
    return 0 if ok else 1


def cmd_install_hooks(args: argparse.Namespace) -> int:
    agents = args.agents or load_config().enabled_agents or ALL_AGENTS
    installed = install_all_hooks(agents)
    for agent, path in installed.items():
        print(f"[OK] {agent} -> {path}")
    return 0


def cmd_uninstall_hooks(args: argparse.Namespace) -> int:
    agents = args.agents or ALL_AGENTS
    removed = uninstall_all_hooks(agents)
    for agent, was_removed in removed.items():
        status = "removed" if was_removed else "not found"
        print(f"[{status}] {agent}")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg_path = get_config_path()
    profile_dir = get_profile_dir()
    print(f"agent-wa-notify v{__version__}")
    print(f"Enabled: {'ON (active)' if cfg.enabled else 'OFF (paused)'}")
    print(f"Config:  {cfg_path} ({'exists' if cfg_path.exists() else 'default'})")
    print(f"Profile: {profile_dir} ({'exists' if profile_dir.exists() else 'not logged in'})")
    print(f"Log:     {get_log_path()}")
    print(f"Group:   {cfg.group_name} (event=+{cfg.event_delay_minutes}m, lang={cfg.language})")
    print(
        f"Alerts:  complete={'ON' if cfg.notify_on_complete else 'OFF'}, "
        f"limit/hit={'ON' if cfg.notify_on_limit else 'OFF'}, "
        f"error={'ON' if cfg.notify_on_error else 'OFF'}, "
        f"attention={'ON' if cfg.notify_on_attention else 'OFF'}"
    )
    print(f"Startup: {'ENABLED' if is_autostart_enabled() else 'disabled'} ({get_autostart_path()})")
    print("\nHook files:")
    checks = {
        "antigravity": get_antigravity_hooks_path(),
        "claude-code": get_claude_settings_path(),
        "codex": get_codex_config_path(),
        "opencode": get_opencode_plugin_path(),
    }
    for name, path in checks.items():
        present = path.exists() and contains_hook_marker(path.read_text(encoding="utf-8", errors="ignore"))
        mark = "INSTALLED" if present else "not installed"
        print(f"  - {name:12s}: {mark:13s} ({path})")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.group:
        cfg.group_name = args.group
    event = AgentEvent(
        agent=args.agent,
        kind=args.kind,
        project=args.project or Path.cwd().name or "TestProject",
        summary=args.message or "Test bildirimi: agent-wa-notify çalışıyor!",
        raw_reason="MANUAL_TEST",
    )
    print(f"'{cfg.group_name}' grubuna +{cfg.event_delay_minutes} dk etkinlik gönderiliyor...")
    delivered = send_events_batch([event], cfg)
    if delivered:
        print("✅ Test bildirimi gönderildi!")
        return 0
    print("❌ Bildirim gönderilemedi. Log dosyasını kontrol et:", get_log_path())
    return 1


def cmd_hook(args: argparse.Namespace) -> int:
    """Fast entrypoint called by agent lifecycle hooks."""
    raw = ""
    if args.payload:
        raw = args.payload
    elif not sys.stdin.isatty():
        try:
            raw = sys.stdin.read()
        except OSError:
            raw = ""

    try:
        handle_hook_invocation(
            agent=args.agent,
            raw_payload=raw,
            event_hint=args.event or "",
            spawn_worker=not args.no_spawn,
        )
    except Exception:  # noqa: BLE001
        # Never fail an agent hook
        pass

    # Antigravity & Claude Code expect valid JSON on stdout (empty object = allow/no-op)
    sys.stdout.write(json.dumps({}) + "\n")
    sys.stdout.flush()
    return 0


def cmd_worker(_args: argparse.Namespace) -> int:
    run_worker_once()
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    import threading

    stop_event = threading.Event()
    watcher = SessionLimitWatcher(poll_interval=max(1.0, float(args.interval)))
    print(f"👀 Session rate-limit watcher aktif (her {args.interval} sn, Ctrl+C ile çık)...")
    try:
        watcher.run_forever(stop_event)
    except KeyboardInterrupt:
        stop_event.set()
    return 0


def cmd_handoff(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.target:
        cfg.handoff_target_ai = args.target
    if args.no_clipboard:
        cfg.handoff_copy_to_clipboard = False
    proj_dir = Path(args.project).expanduser() if args.project else None
    res = build_handoff_package(cfg, source_agent=args.source, project_dir=proj_dir)
    print(f"✅ Handoff paketi oluşturuldu ({res.project_name} → {res.target_agent}):")
    for p in res.saved_paths:
        print(f"  - {p}")
    if res.copied_to_clipboard:
        print("📋 Handoff promptu panoya kopyalandı — diğer AI'a Ctrl+V ile yapıştırabilirsin!")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-wa-notify",
        description=(
            "WhatsApp Web Event (+1 min) notifications for Antigravity, "
            "Claude Code, Codex CLI, and OpenCode."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_setup = sub.add_parser("setup", help="Interactive setup wizard")
    p_setup.set_defaults(func=cmd_setup)

    p_on = sub.add_parser("on", help="Enable WhatsApp notifications")
    p_on.set_defaults(func=cmd_on)

    p_off = sub.add_parser("off", help="Pause/disable WhatsApp notifications")
    p_off.set_defaults(func=cmd_off)

    p_toggle = sub.add_parser("toggle", help="Toggle notifications ON/OFF")
    p_toggle.set_defaults(func=cmd_toggle)

    p_tray = sub.add_parser("tray", help="Start the cross-platform system tray / menu bar icon")
    p_tray.add_argument(
        "--background",
        "-b",
        action="store_true",
        help="Launch tray icon detached in the background",
    )
    p_tray.set_defaults(func=cmd_tray)

    p_ui = sub.add_parser("ui", aliases=["gui"], help="Open the desktop Control Panel GUI")
    p_ui.add_argument("--background", "-b", action="store_true", help="Launch GUI detached")
    p_ui.set_defaults(func=cmd_ui)

    p_sc = sub.add_parser("shortcut", help="Create Desktop / App Menu shortcut with icon")
    p_sc.set_defaults(func=cmd_shortcut)

    p_auto = sub.add_parser("autostart", help="Manage login autostart for the tray icon")
    p_auto.add_argument("action", choices=["enable", "disable", "status"])
    p_auto.set_defaults(func=cmd_autostart)

    p_login = sub.add_parser("login", help="Open WhatsApp Web to scan QR code once")
    p_login.set_defaults(func=cmd_login)

    p_install = sub.add_parser("install-hooks", help="Install official lifecycle hooks")
    p_install.add_argument("--agents", nargs="+", choices=ALL_AGENTS)
    p_install.set_defaults(func=cmd_install_hooks)

    p_uninstall = sub.add_parser("uninstall-hooks", help="Remove installed hooks")
    p_uninstall.add_argument("--agents", nargs="+", choices=ALL_AGENTS)
    p_uninstall.set_defaults(func=cmd_uninstall_hooks)

    p_status = sub.add_parser("status", help="Show current configuration and hook status")
    p_status.set_defaults(func=cmd_status)

    p_test = sub.add_parser("test", help="Send a live test WhatsApp Event right now")
    p_test.add_argument("--agent", default="antigravity", choices=ALL_AGENTS)
    p_test.add_argument(
        "--kind", default="completed", choices=["completed", "limit", "error", "attention"]
    )
    p_test.add_argument("--group", default="", help="Override configured group name")
    p_test.add_argument("--project", default="", help="Project name to display")
    p_test.add_argument("--message", default="", help="Custom summary text")
    p_test.set_defaults(func=cmd_test)

    p_hook = sub.add_parser("hook", help="Internal hook receiver called by coding agents")
    p_hook.add_argument("--agent", required=True)
    p_hook.add_argument("--event", default="")
    p_hook.add_argument("--no-spawn", action="store_true")
    p_hook.add_argument("payload", nargs="?", default="")
    p_hook.set_defaults(func=cmd_hook)

    p_worker = sub.add_parser("worker", help="Internal background WhatsApp delivery worker")
    p_worker.set_defaults(func=cmd_worker)

    p_watch = sub.add_parser(
        "watch",
        help="Run standalone session watcher for real-time Codex/Claude/Antigravity rate-limit hits",
    )
    p_watch.add_argument("--interval", type=float, default=3.0, help="Poll interval in seconds")
    p_watch.set_defaults(func=cmd_watch)

    p_handoff = sub.add_parser(
        "handoff",
        help="Generate a cross-AI handoff prompt (AI_HANDOFF.md + clipboard) from the latest session",
    )
    p_handoff.add_argument("--source", default="codex", choices=ALL_AGENTS)
    p_handoff.add_argument("--target", default="", help="Target AI name (e.g. Antigravity, Claude Code, OpenCode)")
    p_handoff.add_argument("--project", default="", help="Override project directory")
    p_handoff.add_argument("--no-clipboard", action="store_true", help="Do not copy to clipboard")
    p_handoff.set_defaults(func=cmd_handoff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
