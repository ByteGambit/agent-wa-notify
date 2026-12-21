"""Tests for real-time Codex / Claude / Antigravity session rate-limit watcher."""

import json
from datetime import datetime
from pathlib import Path

from agent_wa_notify.config import NotifyConfig, save_config
from agent_wa_notify.watcher import (
    SessionLimitWatcher,
    parse_antigravity_transcript_line,
    parse_claude_session_line,
    parse_codex_rollout_line,
)


def test_parse_codex_real_usage_limit_line():
    # Exact payload shape observed in live Codex rollout JSONL
    real_line = json.dumps(
        {
            "timestamp": "2026-12-21T12:19:52.658Z",
            "ordinal": 159,
            "type": "event_msg",
            "payload": {
                "type": "task_complete",
                "last_agent_message": None,
                "error": {
                    "message": (
                        "You\u2019ve hit your usage limit. Upgrade to Pro "
                        "(https://chatgpt.com/explore/pro), visit https://chatgpt.com/settings/usage "
                        "to purchase more credits or try again at 6:47 PM."
                    ),
                    "codex_error_info": "usage_limit_exceeded",
                },
            },
        }
    )
    ev = parse_codex_rollout_line(real_line, project="FlickHappens")
    assert ev is not None
    assert ev.agent == "codex"
    assert ev.kind == "limit"
    assert ev.project == "FlickHappens"
    assert ev.raw_reason == "usage_limit_exceeded"
    assert "6:47 PM" in ev.summary
    assert "Hit Yedi" in ev.format_event_title("tr")


def test_codex_normal_chat_mentioning_limit_is_ignored():
    chat_line = json.dumps(
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "You hit your usage limit test string"}],
            },
        }
    )
    assert parse_codex_rollout_line(chat_line, project="Demo") is None


def test_session_watcher_ignores_history_and_catches_new_codex_hit(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(tmp_path / "app"))
    save_config(NotifyConfig(enabled=True, notify_on_limit=True))

    now = datetime.now()
    day_dir = tmp_path / ".codex" / "sessions" / f"{now.year:04d}" / f"{now.month:02d}" / f"{now.day:02d}"
    day_dir.mkdir(parents=True)
    rollout = day_dir / "rollout-test-123.jsonl"

    meta = json.dumps({"type": "session_meta", "payload": {"cwd": "C:/Users/berke/FlickHappens"}})
    old_hit = json.dumps(
        {
            "type": "event_msg",
            "payload": {
                "type": "task_complete",
                "error": {"message": "Old limit error", "codex_error_info": "usage_limit_exceeded"},
            },
        }
    )
    rollout.write_text(meta + "\n" + old_hit + "\n", encoding="utf-8")

    captured = []
    watcher = SessionLimitWatcher(home=tmp_path, on_event=captured.append)

    # First poll seeks to EOF: old_hit MUST NOT fire
    assert watcher.poll_once() == []
    assert captured == []

    # Append a fresh live rate-limit hit
    new_hit = json.dumps(
        {
            "type": "event_msg",
            "payload": {
                "type": "task_complete",
                "error": {
                    "message": "You\u2019ve hit your usage limit. Try again at 7:00 PM.",
                    "codex_error_info": "usage_limit_exceeded",
                },
            },
        }
    )
    with rollout.open("a", encoding="utf-8") as fh:
        fh.write(new_hit + "\n")

    found = watcher.poll_once()
    assert len(found) == 1
    assert len(captured) == 1
    assert captured[0].agent == "codex"
    assert captured[0].kind == "limit"
    assert captured[0].project == "FlickHappens"


def test_claude_and_antigravity_structured_limit_lines():
    cl_line = json.dumps(
        {
            "isApiErrorMessage": True,
            "cwd": "/work/my-game",
            "message": {"content": [{"type": "text", "text": "You've hit your 5-hour limit"}]},
        }
    )
    ev_cl = parse_claude_session_line(cl_line)
    assert ev_cl is not None
    assert ev_cl.agent == "claude-code"
    assert ev_cl.kind == "limit"
    assert ev_cl.project == "my-game"

    ag_line = json.dumps(
        {
            "status": "ERROR",
            "error": {"code": "RESOURCE_EXHAUSTED", "message": "Model quota exhausted"},
        }
    )
    ev_ag = parse_antigravity_transcript_line(ag_line, project="tetris360")
    assert ev_ag is not None
    assert ev_ag.agent == "antigravity"
    assert ev_ag.kind == "limit"
