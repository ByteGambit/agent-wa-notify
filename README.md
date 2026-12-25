# agent-wa-notify

**Cross-platform (Windows, macOS, Linux)** **WhatsApp Web Event (+1 min) notifications** whenever **Antigravity**, **Claude Code**, **OpenAI Codex CLI**, or **OpenCode** finishes a task, hits a rate limit / quota error, or needs your attention — using each tool's **official lifecycle hooks**.

> **Why a WhatsApp Event (+1 minute)?**  
> Normal self-messages often stay silent on your phone. Creating a WhatsApp **Event** scheduled for **+1 minute** inside your private notification group triggers a real push notification / event reminder straight to your phone so you know immediately when your agent finishes or stops.

---

## Supported Platforms / Desteklenen İşletim Sistemleri

| OS | Support | Browser Auto-Detection | Hook Shell & Shortcuts |
| :--- | :--- | :--- | :--- |
| **Windows 10/11** | Full | Chrome → Edge → Playwright Chromium | `cmd /c` quoting, `Control+A`, detached background process |
| **macOS (Apple Silicon & Intel)** | Full | Chrome → Edge → Playwright Chromium | POSIX `sh -c` (`shlex.quote`), `Meta+A` (`⌘A`), `start_new_session` |
| **Linux (X11 / Wayland / Headless)** | Full | Chrome → Chromium → Playwright Chromium | POSIX `sh -c` (`shlex.quote`), `Control+A`, auto-headless if no `$DISPLAY` |

---

## Features / Özellikler

- **4 Coding Agents Supported Out of the Box (Official Hooks):**
  - **Antigravity** — `~/.gemini/config/hooks.json` (`Stop` hook: detects `NO_TOOL_CALL`, `ERROR`, `MAX_INVOCATIONS`, `MAX_TOKEN_BUDGET_EXCEEDED`, skips `USER_CANCELED`)
  - **Claude Code** — `~/.claude/settings.json` (`Stop` + `Notification` hooks)
  - **OpenAI Codex CLI** — `~/.codex/config.toml` (root `notify` hook)
  - **OpenCode** — `~/.config/opencode/plugins/agent-wa-notify.js` (`session.idle`, `session.error`, `permission.updated`)
- **Non-Blocking Hook Dispatch (<100 ms):** Hooks enqueue the event and exit immediately with `{}` so your agent loop never slows down.
- **Playwright Persistent Session:** Scan the WhatsApp Web QR code **once** (`agent-wa-notify login`); all future notifications reuse the saved local session (`~/.agent-wa-notify/wa-profile`).
- **Smart +1 Minute Event Creation (TR & EN UI):** Automatically schedules a WhatsApp Event 1 minute ahead (or +2 minutes if the clock is past `:45` seconds so the minute doesn't roll over mid-form) and cleanly falls back to a normal WhatsApp message if Event creation isn't available.
- **Queue & Lock Safe:** Multiple agents finishing at the same time share a file-locked queue processed in a single browser session.
- **Weekly ≤ 5% Quota Auto-Stop & AI Handoff (`Codex`, `Claude Code`, `Antigravity`):**
  - **Codex:** Tracks live 7-day weekly quota (`rate_limits.secondary`) from rollout sessions.
  - **Claude Code:** Reads live 5h & 7d quotas via official `statusLine` and automatically stops tool execution via official `PreToolUse` guard (exit code `2`) at ≤ 5% weekly remaining.
  - **Antigravity:** Polls official `agy usage --json` / `statusLine` and cleanly terminates the turn via official `PreInvocation` (`terminationBehavior: "terminate"`) at ≤ 5% weekly remaining.
  - In all 3 agents, it extracts your current goal, progress, edited files & `git diff --stat`, writes **`AI_HANDOFF.md`**, copies the ready-to-paste handoff prompt to your clipboard (`Ctrl+V` straight into another AI), and sends a WhatsApp Event!
- **Real-Time Rate-Limit / Quota Hit Watcher (Codex, Claude Code, Antigravity, OpenCode):** Catches Codex `usage_limit_exceeded`, OpenCode `Free usage limit reached`, Claude 5-hour limits, and Antigravity `RESOURCE_EXHAUSTED` within 3 seconds — even when an agent aborts without calling its hook.
- **Zero Terminal Flash on Windows:** All hooks run via a silent GUI-subsystem shim (`agent-wa-notify-hook.exe` / `pythonw.exe`) so no black console window ever pops up on your screen.
- **100% Invisible Background Delivery (Headless):** After scanning the WhatsApp Web QR code once, all future events are created silently in the background (`headless: true`) — no browser window popping up in front of your work!
- **Dark-Mode Desktop Control Panel GUI + System Tray (Windows, macOS, Linux):** Run `agent-wa-notify ui` (or click the system tray / menu bar icon) to toggle ON/OFF with one big switch, change group name & delay, enable/disable agents, send tests, trigger QR login, and watch live notification logs — zero terminal typing needed!
- **Instant CLI Pause/Resume:** `agent-wa-notify off`, `agent-wa-notify on`, `agent-wa-notify toggle` — also available if you prefer the CLI.
- **Official Permissions Guide:** Want fewer repetitive prompts safely? See [docs/official-permissions.md](docs/official-permissions.md) for each agent's documented native permission settings.

---

## Quick Start / Hızlı Kurulum

### 1. Create a Private 1-Person WhatsApp Group (15 seconds)
WhatsApp's **Event (Etkinlik)** feature is only available inside **groups**.
1. In WhatsApp, create a new group (e.g. **`Agent Notifications`**) by adding 1 friend or alt number.
2. Remove that person from the group.
3. Done — you now have a private solo group that supports WhatsApp Events!

*(Or use any existing group name you prefer.)*

### 2. Install

With [`uv`](https://docs.astral.sh/uv/) (recommended):

```bash
uv tool install git+https://github.com/ByteGambit/agent-wa-notify.git
```

Or from a local clone:

```bash
git clone https://github.com/ByteGambit/agent-wa-notify.git
cd agent-wa-notify
uv tool install .
```

*(If you don't have Google Chrome or Microsoft Edge installed, install Playwright's Chromium once: `playwright install chromium`.)*

### 3. Run the Setup Wizard

```bash
agent-wa-notify setup
```

The wizard will:
1. Ask for your WhatsApp group name, event delay (default: `1` min), and language (`tr` / `en`).
2. Save your settings to `~/.agent-wa-notify/config.json`.
3. Install the official lifecycle hooks for the agents you select.
4. Open WhatsApp Web so you can scan the QR code once.

### 4. Send a Test Notification

```bash
agent-wa-notify test
# Or simulate a rate-limit alert:
agent-wa-notify test --agent claude-code --kind limit --message "Rate limit exceeded (429)"
```

---

## Türkçe Kurulum & Kullanım

### 1. Tek Kişilik WhatsApp Bildirim Grubu Oluştur (15 saniye)
WhatsApp'ın **Etkinlik (Event)** özelliği sadece gruplarda çalışır.
1. WhatsApp'ta 1 arkadaşını veya yedek numaranı ekleyerek yeni bir grup aç (ör. **`Agent Notifications`**).
2. Eklediğin kişiyi gruptan çıkar.
3. Artık sadece sana ait ve telefonuna gerçek etkinlik bildirimi düşüren özel grubun hazır! *(Dilersen mevcut herhangi bir grup adını da kullanabilirsin.)*

### 2. Kurulum
Bilgisayarında Python 3.10+ ve [`uv`](https://docs.astral.sh/uv/) varsa tek komutla kur:

```bash
uv tool install git+https://github.com/ByteGambit/agent-wa-notify.git
```

*(Alternatif olarak `pip install git+https://github.com/ByteGambit/agent-wa-notify.git` de çalışır. Chrome veya Edge yoksa bir kez `playwright install chromium` çalıştır.)*

### 3. Kurulum Sihirbazını Çalıştır

```bash
agent-wa-notify setup
```

Sihirbaz sırayla şunları yapar:
1. WhatsApp grup adını, etkinlik dakikasını (varsayılan `+1` dk) ve dili (`tr` / `en`) sorar.
2. Seçtiğin ajanların (**Antigravity, Claude Code, Codex, OpenCode**) resmi hook'larını otomatik bağlar.
3. WhatsApp Web'i açar; telefonundan QR kodunu **tek sefer** okutursun ve oturum sadece kendi bilgisayarında (`~/.agent-wa-notify/wa-profile`) saklanır.

### 4. Test Et & İstediğin Zaman Aç / Kapat

```bash
agent-wa-notify test              # Canlı test bildirimi gönder
agent-wa-notify off               # Bildirimleri anında duraklat
agent-wa-notify on                # Bildirimleri tekrar aç
agent-wa-notify tray --background # Sağ alt tepsi / menü çubuğu ikonunu başlat
agent-wa-notify autostart enable  # Bilgisayar açılınca ikon otomatik gelsin
```

Sistem tepsisindeki (Windows sağ alt / macOS üst menü / Linux tray) **yeşil/gri ikona** tıklayarak tek tıkla açıp kapatabilir, test gönderebilir veya log'u açabilirsin.

Artık ajanlardan biri task'ı bitirdiğinde, limite/hataya düştüğünde veya onay beklediğinde seçtiğin WhatsApp grubunda **+1 dakika** sonrasına otomatik etkinlik açılır ve telefonuna bildirim gelir.

### Canlı Log İzleme (Windows / macOS / Linux)

- **Windows (PowerShell):**
  ```powershell
  Get-Content "$env:USERPROFILE\.agent-wa-notify\notifier.log" -Wait
  ```
- **macOS & Linux:**
  ```bash
  tail -f ~/.agent-wa-notify/notifier.log
  ```

---

## CLI Commands

| Command | Description |
| :--- | :--- |
| `agent-wa-notify setup` | Interactive setup wizard (config + hooks + QR login + tray) |
| `agent-wa-notify on` / `off` / `toggle` | Instantly enable, pause, or toggle notifications |
| `agent-wa-notify ui` (`agent-wa-notify-ui`) | Open the dark-mode desktop Control Panel GUI |
| `agent-wa-notify shortcut` | Create Desktop / Start Menu / App launcher shortcut with icon |
| `agent-wa-notify tray --background` | Launch the system tray / menu bar icon (green = ON, gray = OFF) |
| `agent-wa-notify autostart enable\|disable\|status` | Start the tray icon automatically on login (Win/macOS/Linux) |
| `agent-wa-notify login` | Re-open WhatsApp Web to scan QR code |
| `agent-wa-notify status` | Show ON/OFF state, config, session, startup, and installed hooks |
| `agent-wa-notify test` | Send a live test WhatsApp Event right now |
| `agent-wa-notify install-hooks` | Install/refresh official hooks for selected agents |
| `agent-wa-notify uninstall-hooks` | Cleanly remove installed hooks without touching your other settings |

---

## Configuration (`~/.agent-wa-notify/config.json`)

```json
{
  "enabled": true,
  "group_name": "Agent Notifications",
  "event_delay_minutes": 1,
  "smart_minute_buffer": true,
  "use_whatsapp_event": true,
  "fallback_to_message": true,
  "headless": true,
  "browser_channel": "auto",
  "notify_on_complete": true,
  "notify_on_limit": true,
  "notify_on_error": true,
  "notify_on_attention": true,
  "notify_on_cancel": false,
  "cooldown_seconds": 120,
  "language": "tr",
  "enabled_agents": ["antigravity", "claude-code", "codex", "opencode"]
}
```

---

## Privacy & Security

- Your WhatsApp session lives **100% locally** in `~/.agent-wa-notify/wa-profile` and is never uploaded anywhere.
- This project only uses **official lifecycle hooks** — it never intercepts, tampers with, or bypasses agent security prompts.

## License

MIT © [ByteGambit](https://github.com/ByteGambit)
