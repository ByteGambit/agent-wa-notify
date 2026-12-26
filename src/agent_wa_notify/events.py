"""Normalized agent lifecycle event parsing and message formatting."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import NotifyConfig

LIMIT_PATTERNS = re.compile(
    r"(rate[\s_-]?limit|quota|too many requests|\b429\b|resource[\s_-]?exhausted|"
    r"usage[\s_-]?limit|usage[\s_-]?cap|hit[\s\w]{0,16}limit|5[\s-]?hour[\s_-]?limit|"
    r"weekly[\s_-]?limit|daily[\s_-]?limit|token[\s_-]?budget|max[\s_-]?invocations|"
    r"capacity|overloaded|exhausted|insufficient[\s_-]?quota|credit[\s_-]?balance|"
    r"out of credits|billing|limit[\s_-]?exceeded|limit[\s_-]?reached|"
    r"resets[\s_-]?(at|in)|kota|limit[\s_-]?doldu|sınır[\s_-]?aşıldı)",
    re.IGNORECASE,
)

LIMIT_REASON_TOKENS = ("LIMIT", "QUOTA", "EXHAUST", "OVERLOAD", "BUDGET", "CAPACITY", "RATE", "429")

AGENT_DISPLAY_NAMES = {
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "opencode": "OpenCode",
}


@dataclass
class AgentEvent:
    """Normalized notification event produced by any supported coding agent."""

    agent: str  # "antigravity" | "claude-code" | "codex" | "opencode"
    kind: str  # "completed" | "limit" | "error" | "attention" | "canceled"
    project: str
    summary: str = ""
    raw_reason: str = ""
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def should_notify(self, config: NotifyConfig) -> bool:
        if self.agent not in config.enabled_agents:
            return False
        if self.kind == "canceled":
            return config.notify_on_cancel
        if self.kind == "completed":
            return config.notify_on_complete
        if self.kind == "limit":
            return config.notify_on_limit
        if self.kind == "error":
            return config.notify_on_error
        if self.kind == "permission":
            return config.notify_on_permission
        if self.kind == "question":
            return config.notify_on_question
        if self.kind == "attention":
            return config.notify_on_permission or config.notify_on_question or config.notify_on_attention
        if self.kind == "handoff":
            return config.notify_on_low_weekly
        return True

    def format_event_title(self, language: str = "tr") -> str:
        agent_label = AGENT_DISPLAY_NAMES.get(self.agent, self.agent)
        if language == "en":
            labels = {
                "completed": f"✅ [{agent_label}] Task Done",
                "limit": f"🚫 [{agent_label}] Rate Limit / Quota Hit",
                "error": f"⚠️ [{agent_label}] Error Stopped",
                "permission": f"🔐 [{agent_label}] Permission Needed",
                "question": f"❓ [{agent_label}] Asked a Question",
                "attention": f"🔔 [{agent_label}] Needs Attention",
                "handoff": f"🔁 [{agent_label}] Weekly Quota Low — Handoff Ready",
                "canceled": f"⏹️ [{agent_label}] Canceled",
            }
        else:
            labels = {
                "completed": f"✅ [{agent_label}] Task Bitti",
                "limit": f"🚫 [{agent_label}] Limit / Kota Hit Yedi",
                "error": f"⚠️ [{agent_label}] Hata Aldı",
                "permission": f"🔐 [{agent_label}] İzin / Onay İstiyor",
                "question": f"❓ [{agent_label}] Soru Sordu — Yanıt Bekliyor",
                "attention": f"🔔 [{agent_label}] Onay / Dikkat Bekliyor",
                "handoff": f"🔁 [{agent_label}] Haftalık Kota Azaldı — Handoff Hazır",
                "canceled": f"⏹️ [{agent_label}] İptal Edildi",
            }
        base = labels.get(self.kind, f"📣 [{agent_label}] Bildirim")
        if self.project:
            title = f"{base} — {self.project}"
        else:
            title = base
        # WhatsApp Event title length limit is ~100 chars
        return title[:95]

    def format_event_description(self, language: str = "tr") -> str:
        lines: list[str] = []
        if language == "en":
            if self.project:
                lines.append(f"Project: {self.project}")
            if self.raw_reason:
                lines.append(f"Status: {self.raw_reason}")
            if self.summary:
                lines.append(f"Details: {self.summary[:400]}")
        else:
            if self.project:
                lines.append(f"Proje: {self.project}")
            if self.raw_reason:
                lines.append(f"Durum: {self.raw_reason}")
            if self.summary:
                lines.append(f"Detay: {self.summary[:400]}")
        return "\n".join(lines).strip()

    def format_fallback_message(self, language: str = "tr") -> str:
        title = self.format_event_title(language)
        desc = self.format_event_description(language)
        return f"{title}\n{desc}".strip() if desc else title


def _project_from_paths(cwd: str | None, workspace_paths: list[str] | None = None) -> str:
    candidates: list[str] = []
    if workspace_paths:
        candidates.extend([p for p in workspace_paths if isinstance(p, str) and p.strip()])
    if cwd and isinstance(cwd, str) and cwd.strip():
        candidates.append(cwd)
    for item in candidates:
        name = Path(item).name
        if name:
            return name
    return ""


def _clean_text(text: Any, max_len: int = 240) -> str:
    if isinstance(text, dict):
        text = text.get("message") or text.get("detail") or text.get("error") or ""
    if not isinstance(text, str):
        return ""
    compact = " ".join(text.split())
    if len(compact) > max_len:
        return compact[: max_len - 1] + "…"
    return compact


def _read_transcript_error_hint(transcript_path: Any) -> str:
    """Peek at the tail of Antigravity's transcript.jsonl for rate-limit/quota errors."""
    if not isinstance(transcript_path, str) or not transcript_path.strip():
        return ""
    path = Path(transcript_path)
    if not path.exists():
        return ""
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 8192))
            tail = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return ""
    # Only inspect the last 3 transcript lines so old errors in the session aren't re-triggered
    for line in reversed(tail.splitlines()[-3:]):
        if LIMIT_PATTERNS.search(line):
            return _clean_text(line, 180)
    return ""


def parse_antigravity_payload(payload: dict[str, Any]) -> AgentEvent | None:
    """Parse Antigravity hooks.json Stop and PreToolUse (ask_question) payloads."""
    hook_event = str(payload.get("hookEventName") or "")
    project = _project_from_paths(payload.get("cwd"), payload.get("workspacePaths"))

    # PreToolUse for ask_question -> instant question notification!
    if hook_event == "PreToolUse":
        tc = payload.get("toolCall")
        if isinstance(tc, dict) and str(tc.get("name") or "").lower() == "ask_question":
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            questions = args.get("questions") if isinstance(args.get("questions"), list) else []
            first_q = ""
            if questions and isinstance(questions[0], dict):
                first_q = _clean_text(questions[0].get("question"), 200)
            return AgentEvent(
                agent="antigravity",
                kind="question",
                project=project,
                summary=first_q or "Ajan senden seçim / yanıt bekliyor.",
                raw_reason="ask_question",
            )
        return None

    # Avoid firing while background tasks or Stop-hook continuations are active
    if payload.get("fullyIdle") is False or payload.get("continuationActive") is True:
        return None

    reason = str(payload.get("terminationReason") or "").upper()
    error_text = _clean_text(payload.get("error"))
    last_input = _clean_text(payload.get("lastUserInput"), 140)

    if reason == "USER_CANCELED":
        kind = "canceled"
    elif (
        reason in {"MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED"}
        or any(tok in reason for tok in LIMIT_REASON_TOKENS)
    ):
        kind = "limit"
    elif "ERROR" in reason or "FAIL" in reason or error_text:
        transcript_hint = "" if LIMIT_PATTERNS.search(error_text) else _read_transcript_error_hint(payload.get("transcriptPath"))
        combined = f"{error_text} {transcript_hint}".strip()
        kind = "limit" if LIMIT_PATTERNS.search(combined) else "error"
        if not error_text and transcript_hint:
            error_text = transcript_hint
    elif reason == "TERMINAL_STEP_TYPE":
        # Waiting on user approval / interactive prompt — NOT task completed!
        kind = "attention"
    elif reason == "NO_TOOL_CALL":
        kind = "completed"
    else:
        # Ignore internal/intermediate stop reasons (e.g. TERMINAL_CUSTOM_HOOK, INJECTED_RESPONSE)
        return None

    summary = error_text or last_input
    return AgentEvent(
        agent="antigravity",
        kind=kind,
        project=project,
        summary=summary,
        raw_reason=reason,
    )


def parse_claude_code_payload(payload: dict[str, Any], event_hint: str = "") -> AgentEvent | None:
    """Parse Claude Code Stop or Notification hook payload."""
    if payload.get("stop_hook_active") is True:
        return None

    hook_event = str(payload.get("hook_event_name") or event_hint or "").strip()
    if not hook_event:
        return None

    project = _project_from_paths(payload.get("cwd"))
    message = _clean_text(
        payload.get("message")
        or payload.get("last_assistant_message")
        or payload.get("error")
        or payload.get("title")
    )
    notif_type = str(payload.get("notification_type") or "")

    if hook_event.lower() == "notification":
        if LIMIT_PATTERNS.search(message) or LIMIT_PATTERNS.search(notif_type):
            kind = "limit"
        elif "permission" in notif_type.lower() or "approval" in message.lower() or "permission" in message.lower():
            kind = "permission"
        elif "elicit" in notif_type.lower() or "question" in notif_type.lower() or "idle" in notif_type.lower():
            kind = "question"
        else:
            kind = "attention"
        raw_reason = notif_type or "Notification"
    elif hook_event.lower() == "stop":
        if LIMIT_PATTERNS.search(message):
            kind = "limit"
        elif payload.get("error"):
            kind = "error"
        else:
            kind = "completed"
        raw_reason = hook_event
    else:
        return None

    return AgentEvent(
        agent="claude-code",
        kind=kind,
        project=project,
        summary=message,
        raw_reason=raw_reason,
    )


def parse_codex_payload(payload: dict[str, Any]) -> AgentEvent | None:
    """Parse OpenAI Codex CLI notify hook payload strictly."""
    # Ignore subagent / child-thread notifications so intermediate agent turns don't spam
    if payload.get("parent-thread-id") or payload.get("parent_thread_id") or payload.get("subagent"):
        return None

    event_type = str(payload.get("type") or "").strip().lower()
    if not event_type:
        return None

    project = _project_from_paths(payload.get("cwd"))
    message = _clean_text(
        payload.get("last-assistant-message")
        or payload.get("last_assistant_message")
        or payload.get("error")
        or payload.get("message")
    )

    if "approval" in event_type or "attention" in event_type:
        kind = "attention"
    elif LIMIT_PATTERNS.search(message) or LIMIT_PATTERNS.search(event_type):
        kind = "limit"
    elif "error" in event_type or "fail" in event_type or payload.get("error"):
        kind = "error"
    elif event_type == "agent-turn-complete":
        kind = "completed"
    else:
        return None

    return AgentEvent(
        agent="codex",
        kind=kind,
        project=project,
        summary=message,
        raw_reason=event_type,
    )


def parse_opencode_payload(payload: dict[str, Any]) -> AgentEvent | None:
    """Parse OpenCode plugin event payload (session.idle, session.error, permission.updated)."""
    event_type = str(payload.get("type") or "session.idle")
    project = _project_from_paths(payload.get("directory") or payload.get("cwd"))
    err_obj = payload.get("error")
    if isinstance(err_obj, dict):
        err_text = _clean_text(err_obj.get("message") or str(err_obj))
    else:
        err_text = _clean_text(err_obj)
    summary = err_text or _clean_text(payload.get("message"))

    if event_type in {"session.error", "session.execution.failed"}:
        kind = "limit" if LIMIT_PATTERNS.search(summary) else "error"
    elif event_type.startswith("permission"):
        kind = "permission"
    elif event_type.startswith("question"):
        kind = "question"
    elif event_type in {"session.idle", "session.execution.succeeded"}:
        kind = "limit" if LIMIT_PATTERNS.search(summary) else "completed"
    else:
        return None

    return AgentEvent(
        agent="opencode",
        kind=kind,
        project=project,
        summary=summary,
        raw_reason=event_type,
    )


def parse_agent_payload(
    agent: str, payload: dict[str, Any], event_hint: str = ""
) -> AgentEvent | None:
    normalized = agent.strip().lower()
    if normalized == "antigravity":
        return parse_antigravity_payload(payload)
    if normalized in {"claude", "claude-code", "claudecode"}:
        return parse_claude_code_payload(payload, event_hint=event_hint)
    if normalized == "codex":
        return parse_codex_payload(payload)
    if normalized == "opencode":
        return parse_opencode_payload(payload)
    return AgentEvent(
        agent=normalized,
        kind="completed",
        project=_project_from_paths(payload.get("cwd")),
        summary=_clean_text(payload.get("message")),
        raw_reason=event_hint or "event",
    )
