"""Playwright-based WhatsApp Web automation for +1 minute Event notifications."""

from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import NotifyConfig, get_profile_dir
from .events import AgentEvent

logger = logging.getLogger("agent_wa_notify.whatsapp")

WHATSAPP_URL = "https://web.whatsapp.com"


def get_select_all_shortcut(platform: str | None = None) -> str:
    """Return the OS-appropriate select-all key chord for Playwright."""
    plat = platform or sys.platform
    return "Meta+A" if plat == "darwin" else "Control+A"


def get_default_user_agent(platform: str | None = None) -> str:
    """Return a realistic desktop Chrome user-agent matching the host OS."""
    plat = platform or sys.platform
    if plat == "darwin":
        os_token = "Macintosh; Intel Mac OS X 10_15_7"
    elif plat.startswith("linux"):
        os_token = "X11; Linux x86_64"
    else:
        os_token = "Windows NT 10.0; Win64; x64"
    return (
        f"Mozilla/5.0 ({os_token}) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/134.0.0.0 Safari/537.36"
    )


def get_browser_channels(
    browser_channel: str = "auto", platform: str | None = None
) -> list[str | None]:
    """Return ordered Playwright browser channels to try for the current OS."""
    plat = platform or sys.platform
    if browser_channel == "chromium":
        return [None]
    if browser_channel != "auto":
        return [browser_channel, None]
    if plat.startswith("linux"):
        return ["chrome", "chromium", None]
    if plat == "darwin":
        return ["chrome", "msedge", None]
    return ["chrome", "msedge", None]


def _has_linux_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def compute_event_start_time(
    now: datetime | None = None,
    delay_minutes: int = 1,
    smart_buffer: bool = True,
) -> datetime:
    """Compute the WhatsApp Event start datetime.

    WhatsApp Events require a future minute. If `delay_minutes == 1` and the
    current clock is at second >= 45, `smart_buffer` bumps the offset to +2
    minutes so the minute does not expire while the form is being filled.
    """
    base = now or datetime.now()
    effective_delay = max(1, int(delay_minutes))
    if smart_buffer and effective_delay == 1 and base.second >= 45:
        effective_delay = 2
    target = (base + timedelta(minutes=effective_delay)).replace(second=0, microsecond=0)
    return target


def format_time_24h(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def format_date_iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def _launch_context(playwright: Any, config: NotifyConfig, *, headless: bool) -> Any:
    profile_dir = get_profile_dir()
    profile_dir.mkdir(parents=True, exist_ok=True)

    # On Linux servers/sessions without X11 or Wayland display, fall back to headless.
    effective_headless = headless
    if sys.platform.startswith("linux") and not headless and not _has_linux_display():
        logger.info("No DISPLAY/WAYLAND_DISPLAY detected on Linux; using headless mode.")
        effective_headless = True

    channels_to_try = get_browser_channels(config.browser_channel)
    ua = get_default_user_agent()

    last_err: Exception | None = None
    for channel in channels_to_try:
        kwargs: dict[str, Any] = {
            "user_data_dir": str(profile_dir),
            "headless": effective_headless,
            "viewport": {"width": 1280, "height": 900},
            "user_agent": ua,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if channel:
            kwargs["channel"] = channel
        try:
            return playwright.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.debug("Browser channel %s unavailable: %s", channel, exc)
            continue
    raise RuntimeError(
        "Could not launch Chrome/Edge/Chromium via Playwright. "
        "Run `playwright install chromium` or install Google Chrome."
    ) from last_err


def _wait_for_whatsapp_ready(page: Any, timeout_ms: int = 45_000) -> bool:
    """Return True once WhatsApp Web's main chat list is visible (logged in)."""
    ready_selectors = [
        'div[aria-label="Chat list"]',
        'div[aria-label="Sohbet listesi"]',
        '[data-testid="chat-list"]',
        '#pane-side',
    ]
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        for sel in ready_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=500):
                    return True
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.5)
    return False


def _first_visible(page: Any, selectors: list[str], timeout_ms: int = 4_000) -> Any | None:
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.is_visible(timeout=250):
                    return loc
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.2)
    return None


def _open_group_chat(page: Any, group_name: str) -> None:
    """Search for and open the target WhatsApp group."""
    search_selectors = [
        '#side input[data-tab="3"]',
        '#side [role="textbox"][data-tab="3"]',
        'input[aria-label="Search or start a new chat"]',
        'input[aria-label="Yeni sohbet arayın veya başlatın"]',
        'div[contenteditable="true"][data-tab="3"]',
        '#side input[type="text"]',
        'div[aria-label="Search input textbox"]',
        'div[aria-label="Arama metni kutusu"]',
    ]
    search_box = _first_visible(page, search_selectors, timeout_ms=12_000)
    if search_box is None:
        raise RuntimeError("WhatsApp Web search box not found. Is WhatsApp Web logged in?")

    search_box.click()
    page.keyboard.press(get_select_all_shortcut())
    page.keyboard.press("Backspace")
    try:
        search_box.fill(group_name)
    except Exception:  # noqa: BLE001
        page.keyboard.type(group_name)
    time.sleep(1.2)

    # Prefer exact title match on chat row
    escaped = group_name.replace('"', '\\"')
    chat_loc = _first_visible(
        page,
        [
            f'span[title="{escaped}"]',
            f'div[role="listitem"] span[title*="{escaped}"]',
            f'#pane-side span[title*="{escaped}"]',
        ],
        timeout_ms=8_000,
    )
    if chat_loc is None:
        raise RuntimeError(
            f"WhatsApp group '{group_name}' was not found. "
            "Check group_name in ~/.agent-wa-notify/config.json."
        )
    chat_loc.click()
    time.sleep(0.8)


def _type_multiline(page: Any, text: str) -> None:
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if line:
            page.keyboard.type(line)
        if idx < len(lines) - 1:
            page.keyboard.press("Shift+Enter")


def _create_whatsapp_event(
    page: Any,
    title: str,
    description: str,
    start_dt: datetime,
) -> bool:
    """Attempt to create a WhatsApp Event inside the currently open group chat."""
    attach_btn = _first_visible(
        page,
        [
            'footer button[aria-label="Attach"]',
            'footer button[aria-label="Ekle"]',
            'button[aria-label="Attach"]',
            'button[aria-label="Ekle"]',
            'button[title="Attach"]',
            'button[title="Ekle"]',
            'span[data-icon="plus"]',
            'span[data-icon="plus-rounded"]',
            'span[data-icon="attach-menu-plus"]',
        ],
        timeout_ms=6_000,
    )
    if attach_btn is None:
        logger.warning("Attach (+) button not found.")
        return False

    attach_btn.click()
    time.sleep(0.6)

    event_item = _first_visible(
        page,
        [
            'button[role="menuitem"]:has-text("Event")',
            'button[role="menuitem"]:has-text("Etkinlik")',
            '[role="menuitem"]:has-text("Event")',
            '[role="menuitem"]:has-text("Etkinlik")',
            'li:has-text("Event")',
            'li:has-text("Etkinlik")',
            '[role="button"]:has-text("Event")',
            '[role="button"]:has-text("Etkinlik")',
            'span[data-icon="calendar"]',
            'span[data-icon="event"]',
        ],
        timeout_ms=5_000,
    )
    if event_item is None:
        logger.warning("Event / Etkinlik menu item not found (chat may not be a group).")
        page.keyboard.press("Escape")
        return False

    try:
        event_item.click(timeout=5_000)
    except Exception:  # noqa: BLE001
        # Retry with force=True if WhatsApp Web's wf-loading overlay briefly intercepts pointer events
        event_item.click(force=True, timeout=5_000)
    time.sleep(0.9)

    # Locate Event dialog container
    dialog = _first_visible(
        page,
        [
            'div[role="dialog"]',
            '[data-animate-modal-popup="true"]',
            'div[aria-label*="Create event"]',
            'div[aria-label*="Etkinlik oluştur"]',
        ],
        timeout_ms=6_000,
    )
    scope = dialog if dialog is not None else page

    # 1. Fill Event Name (clear any saved draft first!)
    name_input = _first_visible(
        scope,
        [
            'div[contenteditable="true"][aria-label="Event name"]',
            'div[contenteditable="true"][aria-label="Etkinlik adı"]',
            'div[contenteditable="true"][aria-label*="Event name"]',
            'div[contenteditable="true"][aria-label*="Etkinlik"]',
            'input[placeholder*="Event name"]',
            'input[placeholder*="Etkinlik adı"]',
            'div[contenteditable="true"]',
            'input[type="text"]',
        ],
        timeout_ms=5_000,
    )
    if name_input is None:
        logger.warning("Event name input not found.")
        return False

    name_input.click()
    page.keyboard.press(get_select_all_shortcut())
    page.keyboard.press("Backspace")
    page.keyboard.type(title)

    # 2. Fill Description (optional second editable input)
    desc_input = _first_visible(
        scope,
        [
            'div[contenteditable="true"][aria-label="Event description"]',
            'div[contenteditable="true"][aria-label="Etkinlik açıklaması"]',
            'div[contenteditable="true"][aria-label*="description" i]',
            'div[contenteditable="true"][aria-label*="açıklama" i]',
            'textarea',
            'input[placeholder*="Description"]',
            'input[placeholder*="Açıklama"]',
        ],
        timeout_ms=2_000,
    )
    if desc_input is None:
        editables = scope.locator('div[contenteditable="true"]')
        if editables.count() >= 2:
            desc_input = editables.nth(1)
    if desc_input is not None:
        desc_input.click()
        page.keyboard.press(get_select_all_shortcut())
        page.keyboard.press("Backspace")
        if description:
            _type_multiline(page, description)

    # 3. Set Start Date to TODAY (or start_dt's date for midnight rollover)
    # WhatsApp Web defaults new Events to tomorrow and mounts <input type="date">
    # only after clicking the date button / textbox.
    target_date_iso = format_date_iso(start_dt)
    date_input = _first_visible(scope, ['input[type="date"]'], timeout_ms=500)
    if date_input is None:
        cal_trigger = _first_visible(
            scope,
            [
                'button[aria-label="Select date from calendar"]',
                'button[aria-label="Takvimden tarih seç"]',
                'button[aria-label*="date" i]',
                'button[aria-label*="tarih" i]',
                'span[role="textbox"]',
            ],
            timeout_ms=3_000,
        )
        if cal_trigger is not None:
            cal_trigger.click()
            time.sleep(0.35)
            date_input = _first_visible(scope, ['input[type="date"]'], timeout_ms=3_000)

    if date_input is not None:
        try:
            date_input.fill(target_date_iso)
            # Close native calendar popup if open
            page.keyboard.press("Escape")
            time.sleep(0.2)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not fill start date input: %s", exc)

    # 4. Fill Start Time (+1 min)
    target_time_24 = format_time_24h(start_dt)
    time_input = _first_visible(
        scope,
        [
            'input[type="time"][aria-label="Start time"]',
            'input[type="time"][aria-label="Başlangıç saati"]',
            'input[type="time"]',
            'input[aria-label*="Start time"]',
            'input[aria-label*="Başlangıç saati"]',
            'input[aria-label*="Time"]',
            'input[aria-label*="Saat"]',
        ],
        timeout_ms=3_000,
    )
    if time_input is not None:
        try:
            time_input.fill(target_time_24)
        except Exception:  # noqa: BLE001
            time_input.click()
            page.keyboard.press(get_select_all_shortcut())
            page.keyboard.type(target_time_24)
    else:
        time_btn = _first_visible(
            scope,
            [
                'button[aria-label*="Start time"]',
                'button[aria-label*="Başlangıç saati"]',
                'div[role="button"][aria-label*="time"]',
                'div[role="button"][aria-label*="saat"]',
            ],
            timeout_ms=2_000,
        )
        if time_btn is not None:
            time_btn.click()
            time.sleep(0.3)
            page.keyboard.type(target_time_24)
            page.keyboard.press("Enter")

    time.sleep(0.5)

    # 4. Submit / Create Event button
    send_btn = _first_visible(
        scope,
        [
            'button[aria-label="Create event"]',
            'button[aria-label="Etkinlik oluştur"]',
            'button[aria-label*="Create event" i]',
            'button[aria-label*="Etkinlik oluştur" i]',
            'button[aria-label="Send"]',
            'button[aria-label="Gönder"]',
            'div[role="button"][aria-label="Send"]',
            'div[role="button"][aria-label="Gönder"]',
            'span[data-icon="send"]',
            'span[data-icon="wds-ic-send-filled"]',
            'button:has-text("Create")',
            'button:has-text("Oluştur")',
        ],
        timeout_ms=5_000,
    )
    if send_btn is None:
        logger.warning("Event submit/send button not found.")
        return False

    send_btn.click()
    time.sleep(2.0)
    return True


def _send_fallback_message(page: Any, text: str) -> bool:
    """Send a regular WhatsApp message in the currently open chat."""
    composer = _first_visible(
        page,
        [
            'footer div[contenteditable="true"][role="textbox"]',
            'div[contenteditable="true"][data-tab="10"]',
            'div[aria-label="Type a message"]',
            'div[aria-label="Bir mesaj yazın"]',
        ],
        timeout_ms=6_000,
    )
    if composer is None:
        logger.error("Message composer not found.")
        return False

    composer.click()
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        page.keyboard.type(line)
        if idx < len(lines) - 1:
            page.keyboard.press("Shift+Enter")
    page.keyboard.press("Enter")
    time.sleep(1.2)
    return True


def interactive_login(config: NotifyConfig, timeout_seconds: int = 180) -> bool:
    """Open WhatsApp Web in a visible browser window so the user can scan the QR code once."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        context = _launch_context(pw, config, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(WHATSAPP_URL, wait_until="domcontentloaded")
            print("WhatsApp Web açıldı. QR kodu telefonundan okut (oturum kaydedilecek)...")
            ok = _wait_for_whatsapp_ready(page, timeout_ms=timeout_seconds * 1000)
            if ok:
                # Keep briefly open to ensure IndexedDB/localStorage flushes to profile
                time.sleep(2.0)
                print("✅ WhatsApp Web girişi başarılı ve profil kaydedildi!")
            else:
                print("❌ Zaman aşımı: WhatsApp Web girişi tamamlanmadı.")
            return ok
        finally:
            context.close()


def send_events_batch(events: list[AgentEvent], config: NotifyConfig) -> int:
    """Open WhatsApp Web once and deliver all queued AgentEvent notifications."""
    if not events:
        return 0

    from playwright.sync_api import sync_playwright

    delivered = 0
    with sync_playwright() as pw:
        context = _launch_context(pw, config, headless=config.headless)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(WHATSAPP_URL, wait_until="domcontentloaded", timeout=60_000)
            if not _wait_for_whatsapp_ready(page, timeout_ms=45_000):
                raise RuntimeError(
                    "WhatsApp Web session is not logged in. Run `agent-wa-notify login` first."
                )

            _open_group_chat(page, config.group_name)

            for ev in events:
                title = ev.format_event_title(config.language)
                desc = ev.format_event_description(config.language)
                start_dt = compute_event_start_time(
                    delay_minutes=config.event_delay_minutes,
                    smart_buffer=config.smart_minute_buffer,
                )

                sent = False
                if config.use_whatsapp_event:
                    try:
                        sent = _create_whatsapp_event(page, title, desc, start_dt)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Event creation failed (%s), checking fallback.", exc)
                        sent = False

                if not sent and config.fallback_to_message:
                    fallback_text = ev.format_fallback_message(config.language)
                    sent = _send_fallback_message(page, fallback_text)

                if sent:
                    delivered += 1
                    logger.info("Delivered notification: %s", title)
                else:
                    logger.error("Failed to deliver notification: %s", title)

            time.sleep(1.5)
        finally:
            context.close()
    return delivered
