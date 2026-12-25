"""Tests for multi-agent weekly quota tracking and Antigravity / Claude Code auto-stop guards."""

import io
import json
import sys
import time
from pathlib import Path

from agent_wa_notify.cli import main as cli_main
from agent_wa_notify.config import NotifyConfig, save_config
from agent_wa_notify.quota import (
    QuotaSnapshot,
    get_agent_quota,
    parse_antigravity_usage_json,
    parse_claude_statusline_quota,
    pick_alternate_target_ai,
    save_quota_snapshot,
)


def test_claude_statusline_and_pretooluse_autostop(tmp_path: Path, monkeypatch):
    import os

    app_dir = tmp_path / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "tray.lock").write_text(str(os.getpid()), encoding="ascii")
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(app_dir))
    proj = tmp_path / "UnityRPG"
    proj.mkdir()
    save_config(
        NotifyConfig(
            enabled=True,
            notify_on_low_weekly=True,
            auto_stop_on_low_weekly=True,
            weekly_handoff_threshold_percent=5,
            handoff_target_ai="Antigravity",
            handoff_copy_to_clipboard=False,
            handoff_write_project_file=True,
        )
    )

    future_reset = int(time.time()) + 36000
    sl_payload = {
        "workspace": {"current_dir": str(proj)},
        "rate_limits": {
            "five_hour": {"used_percentage": 40.0, "resets_at": future_reset},
            "seven_day": {"used_percentage": 96.0, "resets_at": future_reset},
        },
    }
    snap = parse_claude_statusline_quota(sl_payload)
    assert snap is not None
    assert snap.weekly_remaining_percent == 4.0
    assert snap.primary_remaining_percent == 60.0

    # Feed statusLine stdin -> updates quota_state + creates AI_HANDOFF.md
    old_stdin, old_stdout, old_stderr = sys.stdin, sys.stdout, sys.stderr
    try:
        sys.stdin = io.StringIO(json.dumps(sl_payload))
        out_buf = io.StringIO()
        sys.stdout = out_buf
        rc = cli_main(["statusline", "--agent", "claude-code", "--no-spawn"])
        assert rc == 0
        assert "7d:4%!HANDOFF" in out_buf.getvalue()
        assert (proj / "AI_HANDOFF.md").exists()
        assert get_agent_quota("claude-code").weekly_remaining_percent == 4.0

        # Now Claude PreToolUse guard MUST block with exit code 2!
        sys.stdin = io.StringIO(json.dumps({"cwd": str(proj)}))
        err_buf = io.StringIO()
        sys.stdout = io.StringIO()
        sys.stderr = err_buf
        rc_guard = cli_main(["guard", "--agent", "claude-code", "--no-spawn"])
        assert rc_guard == 2
        assert "otomatik durduruldu" in err_buf.getvalue()
        assert "Antigravity" in err_buf.getvalue()
    finally:
        sys.stdin, sys.stdout, sys.stderr = old_stdin, old_stdout, old_stderr


def test_antigravity_usage_parse_and_preinvocation_terminate(tmp_path: Path, monkeypatch):
    import os

    app_dir = tmp_path / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "tray.lock").write_text(str(os.getpid()), encoding="ascii")
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(app_dir))
    proj = tmp_path / "GodotShooter"
    proj.mkdir()
    save_config(
        NotifyConfig(
            enabled=True,
            notify_on_low_weekly=True,
            auto_stop_on_low_weekly=True,
            weekly_handoff_threshold_percent=5,
            handoff_target_ai="Antigravity",  # same as source -> must auto-switch!
            handoff_copy_to_clipboard=False,
            handoff_write_project_file=True,
        )
    )
    assert pick_alternate_target_ai("antigravity", "Antigravity") == "Claude Code"

    future_reset = int(time.time()) + 72000
    agy_json = {
        "groups": [
            {
                "name": "gemini",
                "five_hour": {"remaining_percentage": 50.0, "resets_at": future_reset},
                "weekly": {"remaining_percentage": 3.5, "resets_at": future_reset},
            }
        ]
    }
    snap = parse_antigravity_usage_json(agy_json)
    assert snap is not None
    assert snap.weekly_remaining_percent == 3.5
    save_quota_snapshot(snap)

    old_stdin, old_stdout = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO(json.dumps({"cwd": str(proj), "lastUserInput": "Fix shader lighting"}))
        out_buf = io.StringIO()
        sys.stdout = out_buf
        rc = cli_main(["guard", "--agent", "antigravity", "--no-spawn"])
        assert rc == 0
        resp = json.loads(out_buf.getvalue())
        assert resp["terminationBehavior"] == "terminate"
        user_msg = resp["injectSteps"][0]["errorMessage"]["userMessage"]
        assert "Claude Code" in user_msg
        assert (proj / "AI_HANDOFF.md").exists()
        assert "Fix shader lighting" in (proj / "AI_HANDOFF.md").read_text(encoding="utf-8")
    finally:
        sys.stdin, sys.stdout = old_stdin, old_stdout


def test_guard_allows_when_quota_healthy_or_reset(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGENT_WA_NOTIFY_HOME", str(tmp_path / "app"))
    save_config(NotifyConfig(enabled=True, auto_stop_on_low_weekly=True, weekly_handoff_threshold_percent=5))
    # Healthy 40% remaining -> must allow ({})
    save_quota_snapshot(QuotaSnapshot(agent="antigravity", weekly_remaining_percent=40.0, updated_at=time.time()))

    old_stdin, old_stdout = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO("{}")
        out_buf = io.StringIO()
        sys.stdout = out_buf
        rc = cli_main(["guard", "--agent", "antigravity", "--no-spawn"])
        assert rc == 0
        assert json.loads(out_buf.getvalue()) == {}

        # Expired reset timestamp -> must allow ({})
        save_quota_snapshot(
            QuotaSnapshot(
                agent="antigravity",
                weekly_remaining_percent=2.0,
                weekly_resets_at=int(time.time()) - 60,
                updated_at=time.time(),
            )
        )
        sys.stdin = io.StringIO("{}")
        out_buf = io.StringIO()
        sys.stdout = out_buf
        rc2 = cli_main(["guard", "--agent", "antigravity", "--no-spawn"])
        assert rc2 == 0
        assert json.loads(out_buf.getvalue()) == {}
    finally:
        sys.stdin, sys.stdout = old_stdin, old_stdout
