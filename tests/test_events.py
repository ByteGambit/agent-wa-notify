"""Tests for agent event payload parsing and formatting."""

from agent_wa_notify.config import NotifyConfig
from agent_wa_notify.events import parse_agent_payload


def test_antigravity_completed():
    ev = parse_agent_payload(
        "antigravity",
        {
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "cwd": "C:/Projects/MyUnityGame",
            "lastUserInput": "Add jump animation",
        },
    )
    assert ev is not None
    assert ev.kind == "completed"
    assert ev.project == "MyUnityGame"
    assert "Task Bitti" in ev.format_event_title("tr")
    assert "Task Done" in ev.format_event_title("en")


def test_antigravity_skips_when_not_idle():
    ev = parse_agent_payload(
        "antigravity",
        {"terminationReason": "NO_TOOL_CALL", "fullyIdle": False},
    )
    assert ev is None

    ev_cont = parse_agent_payload(
        "antigravity",
        {"terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "continuationActive": True},
    )
    assert ev_cont is None

    ev_term = parse_agent_payload(
        "antigravity",
        {"terminationReason": "TERMINAL_STEP_TYPE", "fullyIdle": True},
    )
    assert ev_term is not None
    assert ev_term.kind == "attention"

    ev_unknown = parse_agent_payload(
        "antigravity",
        {"terminationReason": "INJECTED_RESPONSE", "fullyIdle": True},
    )
    assert ev_unknown is None


def test_antigravity_limit_and_cancel():
    ev_limit = parse_agent_payload(
        "antigravity",
        {"terminationReason": "MAX_TOKEN_BUDGET_EXCEEDED", "fullyIdle": True},
    )
    assert ev_limit is not None
    assert ev_limit.kind == "limit"
    assert ev_limit.should_notify(NotifyConfig()) is True

    ev_cancel = parse_agent_payload(
        "antigravity",
        {"terminationReason": "USER_CANCELED", "fullyIdle": True},
    )
    assert ev_cancel is not None
    assert ev_cancel.kind == "canceled"
    assert ev_cancel.should_notify(NotifyConfig()) is False


def test_claude_code_stop_and_notification():
    ev_stop = parse_agent_payload(
        "claude-code",
        {"hook_event_name": "Stop", "cwd": "/work/godot-rpg", "last_assistant_message": "Done!"},
    )
    assert ev_stop is not None
    assert ev_stop.kind == "completed"
    assert ev_stop.project == "godot-rpg"

    ev_rate = parse_agent_payload(
        "claude-code",
        {
            "hook_event_name": "Notification",
            "message": "API rate limit exceeded (429)",
        },
    )
    assert ev_rate is not None
    assert ev_rate.kind == "limit"

    ev_perm = parse_agent_payload(
        "claude-code",
        {
            "hook_event_name": "Notification",
            "notification_type": "permission_prompt",
            "message": "Needs approval to run command",
        },
    )
    assert ev_perm is not None
    assert ev_perm.kind == "permission"
    assert "İzin" in ev_perm.format_event_title("tr")

    ev_ag_q = parse_agent_payload(
        "antigravity",
        {
            "hookEventName": "PreToolUse",
            "cwd": "C:/Projects/MyGame",
            "toolCall": {
                "name": "ask_question",
                "args": {"questions": [{"question": "Which Unity version?"}]},
            },
        },
    )
    assert ev_ag_q is not None
    assert ev_ag_q.kind == "question"
    assert "Which Unity version?" in ev_ag_q.summary
    assert "Soru Sordu" in ev_ag_q.format_event_title("tr")


def test_codex_and_opencode_parsers():
    ev_codex = parse_agent_payload(
        "codex",
        {
            "type": "agent-turn-complete",
            "cwd": "/repo/blender-tools",
            "last-assistant-message": "Exported mesh successfully.",
        },
    )
    assert ev_codex is not None
    assert ev_codex.kind == "completed"
    assert ev_codex.project == "blender-tools"

    ev_codex_sub = parse_agent_payload(
        "codex",
        {
            "type": "agent-turn-complete",
            "parent-thread-id": "thr_parent",
            "cwd": "/repo/blender-tools",
        },
    )
    assert ev_codex_sub is None

    ev_codex_unknown = parse_agent_payload(
        "codex",
        {"type": "turn-progress", "cwd": "/repo/blender-tools"},
    )
    assert ev_codex_unknown is None

    ev_oc = parse_agent_payload(
        "opencode",
        {
            "type": "session.error",
            "directory": "/repo/shader-lab",
            "error": {"message": "429 Too Many Requests"},
        },
    )
    assert ev_oc is not None
    assert ev_oc.kind == "limit"
    assert ev_oc.project == "shader-lab"


def test_rate_limit_hit_detection_and_separate_toggles(tmp_path):
    # Claude "You've hit your limit" phrasing
    ev_claude_hit = parse_agent_payload(
        "claude-code",
        {
            "hook_event_name": "Stop",
            "cwd": "/work/app",
            "last_assistant_message": "You've hit your 5-hour limit · resets 8pm",
        },
    )
    assert ev_claude_hit is not None
    assert ev_claude_hit.kind == "limit"
    assert ev_claude_hit.should_notify(NotifyConfig(notify_on_limit=True, notify_on_error=False)) is True
    assert ev_claude_hit.should_notify(NotifyConfig(notify_on_limit=False, notify_on_error=True)) is False

    # Antigravity transcript fallback for RESOURCE_EXHAUSTED quota hit
    tr = tmp_path / "transcript.jsonl"
    tr.write_text('{"event":"model_error","detail":"RESOURCE_EXHAUSTED: model quota reached"}\n', encoding="utf-8")
    ev_ag_hit = parse_agent_payload(
        "antigravity",
        {
            "terminationReason": "ERROR",
            "fullyIdle": True,
            "error": "",
            "transcriptPath": str(tr),
        },
    )
    assert ev_ag_hit is not None
    assert ev_ag_hit.kind == "limit"

    # Legacy config migration
    migrated = NotifyConfig.from_dict({"notify_on_error_or_limit": False})
    assert migrated.notify_on_limit is False
    assert migrated.notify_on_error is False
