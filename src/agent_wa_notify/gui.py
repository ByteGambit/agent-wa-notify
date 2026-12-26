"""Cross-platform dark-mode Control Panel GUI for agent-wa-notify (Windows, macOS, Linux)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from . import __version__
from .autostart import disable_autostart, enable_autostart, is_autostart_enabled
from .config import (
    NotifyConfig,
    auto_resume_if_paused_by_quit,
    get_app_dir,
    get_log_path,
    get_profile_dir,
    load_config,
    save_config,
)
from .events import AgentEvent
from .handoff import build_handoff_package
from .hooks import install_all_hooks, uninstall_all_hooks
from .whatsapp import interactive_login, send_events_batch

ALL_AGENTS = [
    ("antigravity", "Antigravity"),
    ("claude-code", "Claude Code"),
    ("codex", "OpenAI Codex CLI"),
    ("opencode", "OpenCode"),
]

# Modern WhatsApp-inspired dark palette
BG = "#0F1419"
CARD = "#19222B"
INPUT_BG = "#222E3A"
BORDER = "#2B3A48"
FG = "#E9EDEF"
MUTED = "#8696A0"
GREEN = "#25D366"
GREEN_DARK = "#128C7E"
RED = "#EF4444"
BLUE = "#38BDF8"
AMBER = "#F59E0B"
AMBER_BG = "#3B2809"


def launch_gui_background() -> None:
    """Spawn the desktop GUI detached so tray/CLI never block."""
    if os.name == "nt":
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        py = str(pythonw) if pythonw.exists() else sys.executable
        cmd = [py, "-m", "agent_wa_notify.gui"]
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x00000008 | 0x00000200 | 0x08000000,
        )
    else:
        subprocess.Popen(
            [sys.executable, "-m", "agent_wa_notify.gui"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def run_gui() -> int:
    """Open the cross-platform tkinter Control Panel window."""
    import tkinter as tk
    from tkinter import messagebox, scrolledtext

    gui_lock = get_app_dir() / "gui.lock"
    gui_lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        gui_lock.write_text(str(os.getpid()), encoding="ascii")
    except OSError:
        pass

    # Automatically ensure the system tray icon is running alongside the Control Panel
    try:
        from .tray import ensure_tray_running

        ensure_tray_running()
    except Exception:  # noqa: BLE001
        pass

    cfg = auto_resume_if_paused_by_quit()

    root = tk.Tk()
    root.title(f"agent-wa-notify v{__version__}")
    root.configure(bg=BG)
    root.geometry("600x830")
    root.minsize(540, 740)

    # Set window icon if Pillow is installed
    try:
        from PIL import ImageTk

        from .tray import create_tray_icon_image

        _tk_icon = ImageTk.PhotoImage(create_tray_icon_image(cfg.enabled, size=64))
        root.iconphoto(True, _tk_icon)
    except Exception:  # noqa: BLE001
        pass

    font_title = ("Segoe UI" if sys.platform == "win32" else "Helvetica", 15, "bold")
    font_h2 = ("Segoe UI" if sys.platform == "win32" else "Helvetica", 10, "bold")
    font_body = ("Segoe UI" if sys.platform == "win32" else "Helvetica", 10)
    font_small = ("Segoe UI" if sys.platform == "win32" else "Helvetica", 9)
    font_mono = ("Consolas" if sys.platform == "win32" else "Menlo", 9)

    state_enabled = tk.BooleanVar(value=cfg.enabled)
    var_group = tk.StringVar(value=cfg.group_name)
    var_delay = tk.StringVar(value=str(cfg.event_delay_minutes))
    var_cooldown = tk.StringVar(value=str(cfg.cooldown_seconds))
    var_lang = tk.StringVar(value=cfg.language)
    var_headless = tk.BooleanVar(value=cfg.headless)
    var_event = tk.BooleanVar(value=cfg.use_whatsapp_event)
    var_fallback = tk.BooleanVar(value=cfg.fallback_to_message)
    var_notify_complete = tk.BooleanVar(value=cfg.notify_on_complete)
    var_notify_limit = tk.BooleanVar(value=cfg.notify_on_limit)
    var_notify_error = tk.BooleanVar(value=cfg.notify_on_error)
    var_notify_permission = tk.BooleanVar(value=cfg.notify_on_permission)
    var_notify_question = tk.BooleanVar(value=cfg.notify_on_question)
    var_notify_weekly = tk.BooleanVar(value=cfg.notify_on_low_weekly)
    var_auto_stop_weekly = tk.BooleanVar(value=cfg.auto_stop_on_low_weekly)
    var_weekly_pct = tk.StringVar(value=str(cfg.weekly_handoff_threshold_percent))
    var_handoff_target = tk.StringVar(value=cfg.handoff_target_ai)
    var_autostart = tk.BooleanVar(value=is_autostart_enabled())
    var_status = tk.StringVar(value="Hazır")

    agent_vars: dict[str, tk.BooleanVar] = {
        key: tk.BooleanVar(value=(key in cfg.enabled_agents))
        for key, _ in ALL_AGENTS
    }

    # --- Header + Big ON/OFF Power Button ---
    header = tk.Frame(root, bg=CARD, padx=16, pady=14, highlightbackground=BORDER, highlightthickness=1)
    header.pack(fill="x", padx=14, pady=(14, 10))

    header_left = tk.Frame(header, bg=CARD)
    header_left.pack(side="left", fill="x", expand=True)
    tk.Label(header_left, text="agent-wa-notify", font=font_title, bg=CARD, fg=FG).pack(anchor="w")
    lbl_sub = tk.Label(
        header_left,
        text="Antigravity • Claude Code • Codex • OpenCode",
        font=font_small,
        bg=CARD,
        fg=MUTED,
    )
    lbl_sub.pack(anchor="w")

    toggle_btn = tk.Button(
        header,
        text="",
        font=("Segoe UI" if sys.platform == "win32" else "Helvetica", 11, "bold"),
        width=13,
        bd=0,
        cursor="hand2",
        padx=12,
        pady=8,
    )
    toggle_btn.pack(side="right")

    def _refresh_toggle_ui() -> None:
        is_on = state_enabled.get()
        if is_on:
            toggle_btn.configure(text="● AÇIK (ON)", bg=GREEN, fg="#0B141A", activebackground=GREEN_DARK)
        else:
            toggle_btn.configure(text="⏸ KAPALI (OFF)", bg=RED, fg="#FFFFFF", activebackground="#DC2626")

    def _collect_config() -> NotifyConfig:
        cur = load_config()
        cur.enabled = state_enabled.get()
        cur.paused_by_quit = False
        cur.group_name = var_group.get().strip() or "Agent Notifications"
        try:
            cur.event_delay_minutes = max(1, int(var_delay.get().strip()))
        except ValueError:
            cur.event_delay_minutes = 1
        try:
            cur.cooldown_seconds = max(0, int(var_cooldown.get().strip()))
        except ValueError:
            cur.cooldown_seconds = 120
        cur.language = "en" if var_lang.get() == "en" else "tr"
        cur.headless = var_headless.get()
        cur.use_whatsapp_event = var_event.get()
        cur.fallback_to_message = var_fallback.get()
        cur.notify_on_complete = var_notify_complete.get()
        cur.notify_on_limit = var_notify_limit.get()
        cur.notify_on_error = var_notify_error.get()
        cur.notify_on_permission = var_notify_permission.get()
        cur.notify_on_question = var_notify_question.get()
        cur.notify_on_attention = cur.notify_on_permission or cur.notify_on_question
        cur.notify_on_low_weekly = var_notify_weekly.get()
        cur.auto_stop_on_low_weekly = var_auto_stop_weekly.get()
        try:
            cur.weekly_handoff_threshold_percent = max(1, min(50, int(var_weekly_pct.get().strip())))
        except ValueError:
            cur.weekly_handoff_threshold_percent = 5
        cur.handoff_target_ai = var_handoff_target.get().strip() or "Antigravity"
        cur.enabled_agents = [k for k, v in agent_vars.items() if v.get()]
        return cur

    def _set_status(msg: str, color: str = MUTED) -> None:
        root.after(0, lambda: (var_status.set(msg), lbl_status.configure(fg=color)))

    def _on_toggle_click() -> None:
        state_enabled.set(not state_enabled.get())
        new_cfg = _collect_config()
        save_config(new_cfg)
        _refresh_toggle_ui()
        _set_status(
            "✅ Bildirimler AÇILDI" if new_cfg.enabled else "⏸️ Bildirimler KAPATILDI",
            GREEN if new_cfg.enabled else RED,
        )

    toggle_btn.configure(command=_on_toggle_click)
    _refresh_toggle_ui()

    # --- Settings Card ---
    settings_card = tk.Frame(root, bg=CARD, padx=16, pady=12, highlightbackground=BORDER, highlightthickness=1)
    settings_card.pack(fill="x", padx=14, pady=(0, 10))

    tk.Label(settings_card, text="WhatsApp Ayarları", font=font_h2, bg=CARD, fg=GREEN).grid(
        row=0, column=0, columnspan=4, sticky="w", pady=(0, 8)
    )

    tk.Label(settings_card, text="Grup Adı:", font=font_body, bg=CARD, fg=FG).grid(
        row=1, column=0, sticky="w", pady=4
    )
    tk.Entry(
        settings_card,
        textvariable=var_group,
        font=font_body,
        bg=INPUT_BG,
        fg=FG,
        insertbackground=FG,
        relief="flat",
        width=28,
    ).grid(row=1, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=4, ipady=4)

    tk.Label(settings_card, text="Etkinlik (+dk):", font=font_body, bg=CARD, fg=FG).grid(
        row=2, column=0, sticky="w", pady=4
    )
    tk.Entry(
        settings_card,
        textvariable=var_delay,
        font=font_body,
        bg=INPUT_BG,
        fg=FG,
        insertbackground=FG,
        relief="flat",
        width=6,
    ).grid(row=2, column=1, sticky="w", padx=(8, 12), pady=4, ipady=3)

    tk.Label(settings_card, text="Cooldown (sn):", font=font_body, bg=CARD, fg=FG).grid(
        row=2, column=2, sticky="w", pady=4
    )
    tk.Entry(
        settings_card,
        textvariable=var_cooldown,
        font=font_body,
        bg=INPUT_BG,
        fg=FG,
        insertbackground=FG,
        relief="flat",
        width=6,
    ).grid(row=2, column=3, sticky="w", padx=(8, 0), pady=4, ipady=3)

    cb_style: dict[str, Any] = {
        "bg": CARD,
        "fg": FG,
        "selectcolor": INPUT_BG,
        "activebackground": CARD,
        "activeforeground": FG,
        "font": font_body,
    }
    tk.Checkbutton(
        settings_card,
        text="Tamamen arka planda gizli çalış (tarayıcı açma)",
        variable=var_headless,
        **cb_style,
    ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 2))

    tk.Checkbutton(
        settings_card,
        text="WhatsApp Etkinliği (+dk) oluştur (kapalıysa normal mesaj atar)",
        variable=var_event,
        **cb_style,
    ).grid(row=4, column=0, columnspan=4, sticky="w", pady=2)

    tk.Checkbutton(
        settings_card,
        text="Etkinlik açılamazsa normal mesaja düş (yedek)",
        variable=var_fallback,
        **cb_style,
    ).grid(row=5, column=0, columnspan=4, sticky="w", pady=2)

    def _on_autostart_toggle() -> None:
        if var_autostart.get():
            enable_autostart()
            _set_status("🚀 Bilgisayar açılınca otomatik başlatma AÇILDI", BLUE)
        else:
            disable_autostart()
            _set_status("Otomatik başlatma kapatıldı", MUTED)

    tk.Checkbutton(
        settings_card,
        text="Bilgisayar açılınca sistem tepsisini otomatik başlat",
        variable=var_autostart,
        command=_on_autostart_toggle,
        **cb_style,
    ).grid(row=6, column=0, columnspan=4, sticky="w", pady=2)

    settings_card.columnconfigure(1, weight=1)
    settings_card.columnconfigure(3, weight=1)

    # --- Notification Types Card ---
    types_card = tk.Frame(root, bg=CARD, padx=16, pady=10, highlightbackground=BORDER, highlightthickness=1)
    types_card.pack(fill="x", padx=14, pady=(0, 10))

    tk.Label(types_card, text="Bildirim Türleri (Aç / Kapat)", font=font_h2, bg=CARD, fg=GREEN).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
    )
    tk.Checkbutton(types_card, text="✅ Task bitince bildir", variable=var_notify_complete, **cb_style).grid(
        row=1, column=0, sticky="w", padx=(0, 16), pady=2
    )
    tk.Checkbutton(types_card, text="🚫 Limit / Kota (Hit) yiyince bildir", variable=var_notify_limit, **cb_style).grid(
        row=1, column=1, sticky="w", pady=2
    )
    tk.Checkbutton(types_card, text="🔐 İzin / onay isteyince bildir", variable=var_notify_permission, **cb_style).grid(
        row=2, column=0, sticky="w", padx=(0, 16), pady=2
    )
    tk.Checkbutton(types_card, text="❓ Soru sorup yanıt bekleyince bildir", variable=var_notify_question, **cb_style).grid(
        row=2, column=1, sticky="w", pady=2
    )
    tk.Checkbutton(types_card, text="⚠️ Hata alıp durunca bildir", variable=var_notify_error, **cb_style).grid(
        row=3, column=0, columnspan=2, sticky="w", pady=2
    )

    handoff_row = tk.Frame(types_card, bg=CARD)
    handoff_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
    tk.Checkbutton(
        handoff_row,
        text="🔁 Haftalık kota ≤ %",
        variable=var_notify_weekly,
        **cb_style,
    ).pack(side="left")
    tk.Entry(
        handoff_row,
        textvariable=var_weekly_pct,
        font=font_body,
        bg=INPUT_BG,
        fg=FG,
        insertbackground=FG,
        relief="flat",
        width=3,
    ).pack(side="left", padx=4, ipady=2)
    tk.Label(handoff_row, text="kalınca Handoff →", font=font_body, bg=CARD, fg=FG).pack(side="left", padx=(2, 4))
    tk.Entry(
        handoff_row,
        textvariable=var_handoff_target,
        font=font_body,
        bg=INPUT_BG,
        fg=FG,
        insertbackground=FG,
        relief="flat",
        width=13,
    ).pack(side="left", ipady=2)

    tk.Checkbutton(
        types_card,
        text="🛑 Haftalık kota eşiğinde aktif görevi otomatik durdur (Antigravity & Claude Code)",
        variable=var_auto_stop_weekly,
        **cb_style,
    ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

    types_card.columnconfigure(0, weight=1)
    types_card.columnconfigure(1, weight=1)

    # --- Agents Card ---
    agents_card = tk.Frame(root, bg=CARD, padx=16, pady=12, highlightbackground=BORDER, highlightthickness=1)
    agents_card.pack(fill="x", padx=14, pady=(0, 10))

    tk.Label(agents_card, text="Bağlı Ajanlar (Resmi Hook'lar)", font=font_h2, bg=CARD, fg=GREEN).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
    )
    for idx, (key, label) in enumerate(ALL_AGENTS):
        r, c = divmod(idx, 2)
        tk.Checkbutton(agents_card, text=label, variable=agent_vars[key], **cb_style).grid(
            row=r + 1, column=c, sticky="w", padx=(0, 20), pady=2
        )
    agents_card.columnconfigure(0, weight=1)
    agents_card.columnconfigure(1, weight=1)

    # --- Unsaved-changes banner (hidden until a field changes) ---
    dirty_state = {"dirty": False, "ready": False}
    unsaved_banner = tk.Label(
        root,
        text="⚠️  Lütfen değişikliğinizi kaydedin!",
        font=font_h2,
        bg=AMBER_BG,
        fg=AMBER,
        pady=6,
        highlightbackground=AMBER,
        highlightthickness=1,
    )

    # --- Action Buttons ---
    btn_row = tk.Frame(root, bg=BG)
    btn_row.pack(fill="x", padx=14, pady=(0, 10))

    def _mark_dirty(*_args: Any) -> None:
        if not dirty_state["ready"]:
            return
        if not dirty_state["dirty"]:
            dirty_state["dirty"] = True
            unsaved_banner.pack(fill="x", padx=14, pady=(0, 8), before=btn_row)
            save_btn.configure(text="💾 Değişiklikleri Kaydet *", bg=AMBER, fg="#0B141A")
        _set_status("⚠️ Lütfen değişikliğinizi kaydedin!", AMBER)

    def _clear_dirty() -> None:
        dirty_state["dirty"] = False
        unsaved_banner.pack_forget()
        save_btn.configure(text="💾 Kaydet & Hook Kur", bg=GREEN_DARK, fg="#FFFFFF")

    def _on_save() -> None:
        new_cfg = _collect_config()
        save_config(new_cfg)
        selected = new_cfg.enabled_agents
        unselected = [k for k, _ in ALL_AGENTS if k not in selected]
        if selected:
            install_all_hooks(selected)
        if unselected:
            uninstall_all_hooks(unselected)
        _clear_dirty()
        _refresh_toggle_ui()
        _set_status("💾 Değişiklikleriniz ve ajan hook'ları kaydedildi!", GREEN)

    def _on_test() -> None:
        new_cfg = _collect_config()
        save_config(new_cfg)
        _clear_dirty()
        _set_status("⏳ Arka planda test etkinliği gönderiliyor...", BLUE)

        def _worker() -> None:
            try:
                ev = AgentEvent(
                    agent="antigravity",
                    kind="completed",
                    project="ControlPanel",
                    summary="Arayüzden gönderilen test bildirimi!",
                    raw_reason="GUI_TEST",
                )
                ok = send_events_batch([ev], new_cfg)
                if ok:
                    _set_status("✅ Test etkinliği başarıyla gönderildi!", GREEN)
                else:
                    _set_status("❌ Gönderilemedi — log'u kontrol et.", RED)
            except Exception as exc:  # noqa: BLE001
                _set_status(f"❌ Hata: {exc}", RED)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_qr_login() -> None:
        new_cfg = _collect_config()
        save_config(new_cfg)
        _clear_dirty()
        _set_status("📱 WhatsApp Web QR penceresi açılıyor...", BLUE)

        def _worker() -> None:
            try:
                ok = interactive_login(new_cfg)
                _set_status(
                    "✅ WhatsApp oturumu kaydedildi!" if ok else "❌ QR girişi zaman aşımına uğradı.",
                    GREEN if ok else RED,
                )
            except Exception as exc:  # noqa: BLE001
                _set_status(f"❌ QR Hatası: {exc}", RED)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_handoff_now() -> None:
        new_cfg = _collect_config()
        save_config(new_cfg)
        _clear_dirty()
        _set_status("📋 Son Codex oturumundan Handoff hazırlanıyor...", BLUE)

        def _worker() -> None:
            try:
                res = build_handoff_package(new_cfg, source_agent="codex")
                clip = "Pano kopyalandı (Ctrl+V)!" if res.copied_to_clipboard else "Dosyaya yazıldı!"
                _set_status(f"🔁 {res.project_name} Handoff hazır ({res.target_agent}) — {clip}", GREEN)
            except Exception as exc:  # noqa: BLE001
                _set_status(f"❌ Handoff Hatası: {exc}", RED)

        threading.Thread(target=_worker, daemon=True).start()

    btn_common: dict[str, Any] = {"font": font_h2, "bd": 0, "cursor": "hand2", "padx": 10, "pady": 8}
    save_btn = tk.Button(
        btn_row, text="💾 Kaydet & Hook Kur", bg=GREEN_DARK, fg="#FFFFFF", command=_on_save, **btn_common
    )
    save_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))
    tk.Button(btn_row, text="📋 Handoff Kopyala", bg="#1D4ED8", fg="#FFFFFF", command=_on_handoff_now, **btn_common).pack(
        side="left", fill="x", expand=True, padx=3
    )
    tk.Button(btn_row, text="🧪 Test", bg=INPUT_BG, fg=FG, command=_on_test, **btn_common).pack(
        side="left", fill="x", expand=True, padx=3
    )
    tk.Button(btn_row, text="📱 QR", bg=INPUT_BG, fg=FG, command=_on_qr_login, **btn_common).pack(
        side="left", fill="x", expand=True, padx=(4, 0)
    )

    # Watch all editable fields for unsaved changes
    for tracked_var in (
        var_group,
        var_delay,
        var_cooldown,
        var_lang,
        var_headless,
        var_event,
        var_fallback,
        var_notify_complete,
        var_notify_limit,
        var_notify_error,
        var_notify_permission,
        var_notify_question,
        var_notify_weekly,
        var_auto_stop_weekly,
        var_weekly_pct,
        var_handoff_target,
        *agent_vars.values(),
    ):
        tracked_var.trace_add("write", _mark_dirty)

    def _on_close() -> None:
        if dirty_state["dirty"]:
            choice = messagebox.askyesnocancel(
                "Kaydedilmemiş Değişiklikler",
                "Kaydedilmemiş değişiklikleriniz var. Çıkmadan önce kaydetmek ister misiniz?",
            )
            if choice is None:
                return
            if choice is True:
                _on_save()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    dirty_state["ready"] = True

    # --- Live Log Card ---
    log_card = tk.Frame(root, bg=CARD, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
    log_card.pack(fill="both", expand=True, padx=14, pady=(0, 10))

    prof_ok = get_profile_dir().exists()
    tk.Label(
        log_card,
        text=f"Canlı Bildirim Geçmişi   (WhatsApp Oturumu: {'Kayıtlı ✅' if prof_ok else 'QR Gerekli ⚠️'})",
        font=font_h2,
        bg=CARD,
        fg=MUTED,
    ).pack(anchor="w", pady=(0, 6))

    log_box = scrolledtext.ScrolledText(
        log_card,
        height=7,
        bg="#0B1015",
        fg="#CBD5E1",
        font=font_mono,
        relief="flat",
        state="disabled",
        wrap="word",
    )
    log_box.pack(fill="both", expand=True)

    # --- Footer status bar ---
    lbl_status = tk.Label(root, textvariable=var_status, font=font_small, bg=BG, fg=MUTED, anchor="w")
    lbl_status.pack(fill="x", padx=16, pady=(0, 10))

    last_log_text = {"val": ""}

    def _poll_updates() -> None:
        # Sync external ON/OFF changes (e.g. from tray or CLI)
        try:
            latest = load_config()
            if latest.enabled != state_enabled.get():
                state_enabled.set(latest.enabled)
                _refresh_toggle_ui()
        except Exception:  # noqa: BLE001
            pass

        # Refresh recent logs
        log_path = get_log_path()
        if log_path.exists():
            try:
                lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-25:]
                content = "\n".join(lines)
                if content != last_log_text["val"]:
                    last_log_text["val"] = content
                    log_box.configure(state="normal")
                    log_box.delete("1.0", "end")
                    log_box.insert("end", content)
                    log_box.see("end")
                    log_box.configure(state="disabled")
            except OSError:
                pass
        root.after(2000, _poll_updates)

    _poll_updates()
    try:
        root.mainloop()
    finally:
        gui_lock.unlink(missing_ok=True)
    return 0


def main() -> int:
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
