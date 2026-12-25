"""Tests for WhatsApp Event timing, debounce, and hook queue dispatch."""

import json
from datetime import datetime
from pathlib import Path

from agent_wa_notify.config import NotifyConfig, save_config
from agent_wa_notify.dispatcher import handle_hook_invocation, is_debounced
from agent_wa_notify.events import AgentEvent
from agent_wa_notify.whatsapp import compute_event_start_time, format_time_24h


def test_event_time_plus_one_minute():
    t = compute_event_start_time(
        now=datetime(2026, 12, 18, 17, 30, 15),
        delay_minutes=1,
        smart_buffer=True,
    )
    assert format_time_24h(t) == "17:31"


def test_event_time_smart_buffer_near_minute_rollover():
    t = compute_event_start_time(
        now=datetime(2026, 12, 18, 17, 30, 50),
        delay_minutes=1,
        smart_buffer=True,
    )
    assert format_time_24h(t) == "17:32"

    t_no_buf = compute_event_start_time(
        now=datetime(2026, 12, 18, 17, 30, 50),
        delay_minutes=1,
        smart_buffer=False,
    )
    assert format_time_24h(t_no_buf) == "17:31"


def test_event_time_midnight_rollover():
    t = compute_event_start_time(
        now=datetime(2026, 12, 18, 23, 59, 10),
        delay_minutes=1,
        smart_buffer=True,
    )
    assert t.day == 19
    assert format_time_24h(t) == "00:00"


def test_debounce_and_queue_enqueue(tmp_path: Path, monkeypatch):
    import os

    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(tmp_path))
    cfg = NotifyConfig(group_name="My Solo Group", cooldown_seconds=30)
    save_config(cfg)

    ev = AgentEvent(agent="antigravity", kind="completed", project="Demo")
    assert is_debounced(ev, cfg, now_ts=1000.0) is False
    assert is_debounced(ev, cfg, now_ts=1010.0) is True
    assert is_debounced(ev, cfg, now_ts=1035.0) is False

    payload = json.dumps(
        {
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "cwd": "C:/Projects/NewProj",
        }
    )
    # Without tray/GUI/watch running, even with enabled=True, NOTHING should be queued!
    assert handle_hook_invocation("antigravity", payload, spawn_worker=False) is False
    assert not list((tmp_path / "queue").glob("*.json"))

    # With a dead PID in tray.lock, STILL nothing should be queued!
    (tmp_path / "tray.lock").write_text("99999999", encoding="ascii")
    assert handle_hook_invocation("antigravity", payload, spawn_worker=False) is False

    # With a live tray PID, hook dispatcher queues cleanly
    (tmp_path / "tray.lock").write_text(str(os.getpid()), encoding="ascii")
    ok = handle_hook_invocation("antigravity", payload, spawn_worker=False)
    assert ok is True
    queued = list((tmp_path / "queue").glob("*.json"))
    assert len(queued) == 1
    queued_data = json.loads(queued[0].read_text(encoding="utf-8"))
    assert queued_data["project"] == "NewProj"
    assert queued_data["kind"] == "completed"
