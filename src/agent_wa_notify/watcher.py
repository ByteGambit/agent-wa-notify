"""Background session-log watcher for real-time rate-limit / quota hit detection.

Why this exists:
- Codex CLI / Desktop does NOT invoke the `notify` hook when a turn aborts with
  `codex_error_info: "usage_limit_exceeded"` — it only writes the error into
  `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`.
- Similarly, Claude Code and Antigravity can hit 429 / quota errors that only
  appear in their local session JSONL logs.

This watcher polls recently modified session logs every few seconds, tracks
byte offsets from EOF (so historical logs never re-trigger), and only inspects
structured error records (never regular chat text) to avoid false positives.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .config import NotifyConfig, get_app_dir, load_config
from .dispatcher import dispatch_event
from .events import LIMIT_PATTERNS, AgentEvent
from .handoff import trigger_weekly_handoff_if_needed
from .quota import QuotaSnapshot, poll_antigravity_cli_usage, save_quota_snapshot

logger = logging.getLogger("agent_wa_notify.watcher")

CODEX_LIMIT_ERROR_CODES = {
    "usage_limit_exceeded",
    "rate_limit_exceeded",
    "insufficient_quota",
    "quota_exceeded",
    "model_capacity_exhausted",
}


def _extract_error_text(err: Any) -> tuple[str, str]:
    """Return (message, error_code) from a string or dict error field."""
    if isinstance(err, dict):
        msg = str(err.get("message") or err.get("detail") or err.get("error") or "").strip()
        code = str(
            err.get("codex_error_info")
            or err.get("code")
            or err.get("type")
            or ""
        ).strip()
        return msg, code
    if isinstance(err, str):
        return err.strip(), ""
    return "", ""


def _read_codex_project_from_header(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            first_line = fh.readline()
        if not first_line:
            return ""
        obj = json.loads(first_line)
        payload = obj.get("payload") if isinstance(obj, dict) else None
        if isinstance(payload, dict):
            cwd = payload.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                return Path(cwd).name
    except (OSError, json.JSONDecodeError):
        pass
    return ""


def parse_codex_rollout_line(line: str, project: str = "") -> AgentEvent | None:
    """Parse a single Codex rollout JSONL line for rate-limit, approval, question, or error events."""
    line = line.strip()
    if not line:
        return None
    low = line.lower()
    if not any(
        k in low
        for k in (
            '"error"',
            "approval",
            "request_user_input",
            "ask_user_question",
            "elicitation",
            "turn_aborted",
        )
    ):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    top_type = obj.get("type")
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        return None

    # Detect Codex asking the user a question via request_user_input tool call
    if top_type == "response_item" and payload.get("type") == "function_call":
        fn_name = str(payload.get("name") or "").lower()
        if fn_name in {"request_user_input", "ask_user_question"}:
            raw_args = str(payload.get("arguments") or "")
            summary = "Codex senden yanıt bekliyor."
            try:
                args_obj = json.loads(raw_args)
                qs = args_obj.get("questions") if isinstance(args_obj, dict) else None
                if isinstance(qs, list) and qs and isinstance(qs[0], dict):
                    qtxt = str(qs[0].get("question") or "").strip()
                    if qtxt:
                        summary = qtxt[:240]
            except json.JSONDecodeError:
                pass
            return AgentEvent(
                agent="codex",
                kind="question",
                project=project,
                summary=summary,
                raw_reason=fn_name,
            )
        return None

    if top_type != "event_msg":
        return None

    ev_type = str(payload.get("type") or "").lower()
    if ev_type in {
        "exec_approval_request",
        "apply_patch_approval_request",
        "request_approval",
        "elicitation_request",
        "permission_request",
    }:
        reason_txt = str(
            payload.get("reason")
            or payload.get("message")
            or payload.get("command")
            or "Codex izin / onay bekliyor."
        ).strip()
        return AgentEvent(
            agent="codex",
            kind="permission",
            project=project,
            summary=reason_txt[:260],
            raw_reason=ev_type,
        )
    if ev_type in {"request_user_input", "user_input_request"}:
        qtxt = str(payload.get("question") or payload.get("message") or "Codex soru sordu.").strip()
        return AgentEvent(
            agent="codex",
            kind="question",
            project=project,
            summary=qtxt[:260],
            raw_reason=ev_type,
        )

    err_msg, err_code = _extract_error_text(payload.get("error"))
    if not err_msg and not err_code:
        if ev_type in {"error", "stream_error", "turn_aborted"}:
            err_msg = str(payload.get("message") or payload.get("reason") or "").strip()
            err_code = str(payload.get("codex_error_info") or ev_type).strip()
        else:
            return None

    is_limit = (
        err_code.lower() in CODEX_LIMIT_ERROR_CODES
        or bool(LIMIT_PATTERNS.search(err_msg))
        or bool(LIMIT_PATTERNS.search(err_code))
    )
    if is_limit:
        return AgentEvent(
            agent="codex",
            kind="limit",
            project=project,
            summary=err_msg[:300],
            raw_reason=err_code or "usage_limit_exceeded",
        )
    if ev_type == "task_complete" and err_msg:
        return AgentEvent(
            agent="codex",
            kind="error",
            project=project,
            summary=err_msg[:300],
            raw_reason=err_code or "codex_task_error",
        )
    return None


def parse_claude_session_line(line: str, project: str = "") -> AgentEvent | None:
    """Parse a Claude Code session JSONL line for structured API rate-limit errors."""
    line = line.strip()
    if not line:
        return None
    if "isApiErrorMessage" not in line and '"error"' not in line and "rate_limit" not in line.lower():
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    is_err_record = bool(
        obj.get("isApiErrorMessage")
        or obj.get("type") == "error"
        or obj.get("error")
    )
    if not is_err_record:
        return None

    err_msg, err_code = _extract_error_text(obj.get("error"))
    if not err_msg:
        msg_obj = obj.get("message")
        if isinstance(msg_obj, dict):
            content = msg_obj.get("content")
            if isinstance(content, list):
                parts = [str(c.get("text", "")) for c in content if isinstance(c, dict)]
                err_msg = " ".join(p for p in parts if p).strip()
            elif isinstance(content, str):
                err_msg = content.strip()
        elif isinstance(msg_obj, str):
            err_msg = msg_obj.strip()

    if not err_msg and not err_code:
        return None

    if LIMIT_PATTERNS.search(err_msg) or LIMIT_PATTERNS.search(err_code):
        cwd = obj.get("cwd")
        proj = Path(cwd).name if isinstance(cwd, str) and cwd.strip() else project
        return AgentEvent(
            agent="claude-code",
            kind="limit",
            project=proj,
            summary=err_msg[:300],
            raw_reason=err_code or "claude_rate_limit",
        )
    return None


def parse_codex_weekly_quota_line(line: str) -> dict[str, Any] | None:
    """Extract weekly & 5-hour quota info from a Codex `token_count` JSONL line."""
    line = line.strip()
    if not line or '"token_count"' not in line or '"rate_limits"' not in line:
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or obj.get("type") != "event_msg":
        return None
    payload = obj.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "token_count":
        return None
    rl = payload.get("rate_limits")
    if not isinstance(rl, dict):
        return None

    secondary = rl.get("secondary")
    if not isinstance(secondary, dict) or secondary.get("used_percent") is None:
        return None

    try:
        weekly_used = float(secondary["used_percent"])
    except (TypeError, ValueError):
        return None
    weekly_remaining = max(0.0, 100.0 - weekly_used)
    weekly_resets_at = secondary.get("resets_at")

    primary = rl.get("primary")
    primary_remaining: float | None = None
    if isinstance(primary, dict) and primary.get("used_percent") is not None:
        try:
            primary_remaining = max(0.0, 100.0 - float(primary["used_percent"]))
        except (TypeError, ValueError):
            primary_remaining = None

    return {
        "limit_id": str(rl.get("limit_id") or "codex"),
        "weekly_used_percent": weekly_used,
        "weekly_remaining_percent": weekly_remaining,
        "weekly_resets_at": int(weekly_resets_at) if isinstance(weekly_resets_at, (int, float)) else None,
        "primary_remaining_percent": primary_remaining,
    }


def parse_opencode_log_line(line: str) -> AgentEvent | None:
    """Parse an OpenCode log line (`opencode.log`) for rate-limit / free-usage-limit errors."""
    line = line.strip()
    if not line or "level=ERROR" not in line:
        return None
    if not LIMIT_PATTERNS.search(line):
        return None
    # Extract the cause message cleanly if present
    summary = line
    idx = line.find('cause="')
    if idx != -1:
        rest = line[idx + 7 :]
        end = rest.find('"')
        summary = (rest[:end] if end != -1 else rest).replace("\\n", " ")
    return AgentEvent(
        agent="opencode",
        kind="limit",
        project="",
        summary=summary[:260],
        raw_reason="opencode_log_limit",
    )


def _handoff_state_path() -> Path:
    return get_app_dir() / "handoff_state.json"


def _already_handed_off_cycle(cycle_key: str) -> bool:
    path = _handoff_state_path()
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(data, dict) and bool(data.get(cycle_key))
    except (OSError, json.JSONDecodeError):
        return False


def _mark_handed_off_cycle(cycle_key: str) -> None:
    path = _handoff_state_path()
    data: dict[str, Any] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            data = {}
    data[cycle_key] = time.time()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def parse_antigravity_transcript_line(line: str, project: str = "") -> AgentEvent | None:
    """Parse an Antigravity transcript JSONL line for structured quota/rate-limit errors."""
    line = line.strip()
    if not line:
        return None
    if "RESOURCE_EXHAUSTED" not in line and '"error"' not in line and '"errorMessage"' not in line:
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    err_candidate = obj.get("error") or obj.get("errorMessage")
    if not err_candidate and str(obj.get("status") or "").upper() != "ERROR":
        return None
    err_msg, err_code = _extract_error_text(err_candidate or obj.get("message") or "")
    combined = f"{err_code} {err_msg}".strip()
    if combined and LIMIT_PATTERNS.search(combined):
        return AgentEvent(
            agent="antigravity",
            kind="limit",
            project=project,
            summary=err_msg[:300] or err_code,
            raw_reason=err_code or "antigravity_quota_hit",
        )
    return None


class SessionLimitWatcher:
    """Polls local agent session JSONL files for real-time rate-limit / quota hits."""

    def __init__(
        self,
        *,
        home: Path | None = None,
        on_event: Callable[[AgentEvent], Any] | None = None,
        poll_interval: float = 3.0,
    ) -> None:
        self.home = home or Path.home()
        self.on_event = on_event or (lambda ev: dispatch_event(ev, spawn_worker=True))
        self.poll_interval = poll_interval
        self._offsets: dict[Path, int] = {}
        self._projects: dict[Path, str] = {}
        self._initialized = False
        self._last_agy_poll = 0.0

    def _discover_files(self) -> list[tuple[str, Path]]:
        files: list[tuple[str, Path]] = []
        now = datetime.now()
        recent_cutoff = time.time() - 600  # last 10 minutes

        # 1. Codex rollout JSONL files (today & yesterday folders)
        codex_root = self.home / ".codex" / "sessions"
        if codex_root.exists():
            for delta_days in (0, 1):
                day = now - timedelta(days=delta_days)
                day_dir = codex_root / f"{day.year:04d}" / f"{day.month:02d}" / f"{day.day:02d}"
                if day_dir.exists():
                    for f in day_dir.glob("rollout-*.jsonl"):
                        files.append(("codex", f))

        # 2. Claude Code recent session JSONL files
        claude_root = self.home / ".claude" / "projects"
        if claude_root.exists():
            for f in claude_root.glob("*/*.jsonl"):
                try:
                    if f.stat().st_mtime >= recent_cutoff:
                        files.append(("claude-code", f))
                except OSError:
                    pass

        # 3. Antigravity recent transcript JSONL files
        ag_root = self.home / ".gemini" / "antigravity" / "brain"
        if ag_root.exists():
            for f in ag_root.glob("*/.system_generated/logs/transcript.jsonl"):
                try:
                    if f.stat().st_mtime >= recent_cutoff:
                        files.append(("antigravity", f))
                except OSError:
                    pass

        # 4. OpenCode server/desktop log (catches Free usage limit / API 429 errors)
        oc_log = self.home / ".local" / "share" / "opencode" / "log" / "opencode.log"
        if oc_log.exists():
            files.append(("opencode", oc_log))

        return files

    def poll_once(self) -> list[AgentEvent]:
        """Scan for newly appended lines. First call seeks to EOF without emitting."""
        emitted: list[AgentEvent] = []
        discovered = self._discover_files()

        if not self._initialized:
            for agent, path in discovered:
                try:
                    self._offsets[path] = path.stat().st_size
                    if agent == "codex":
                        self._projects[path] = _read_codex_project_from_header(path)
                except OSError:
                    pass
            self._initialized = True
            return emitted

        cfg = load_config()
        if not cfg.enabled or (
            not cfg.notify_on_limit
            and not cfg.notify_on_error
            and not cfg.notify_on_low_weekly
            and not cfg.notify_on_permission
            and not cfg.notify_on_question
        ):
            # Advance offsets while disabled so turning ON later doesn't replay old hits
            for _, path in discovered:
                try:
                    self._offsets[path] = path.stat().st_size
                except OSError:
                    pass
            return emitted

        for agent, path in discovered:
            try:
                size = path.stat().st_size
            except OSError:
                continue

            if path not in self._offsets:
                # Brand-new session file created after watcher started -> read from byte 0!
                self._offsets[path] = 0
                if agent == "codex":
                    self._projects[path] = _read_codex_project_from_header(path)

            offset = self._offsets[path]
            if size < offset:
                offset = 0
            if size == offset:
                continue

            try:
                with path.open("rb") as fh:
                    fh.seek(offset)
                    chunk = fh.read(size - offset)
                self._offsets[path] = offset + len(chunk)
            except OSError:
                continue

            if agent == "codex" and not self._projects.get(path):
                self._projects[path] = _read_codex_project_from_header(path)
            proj = self._projects.get(path, "")

            text = chunk.decode("utf-8", errors="ignore")
            for line in text.splitlines():
                ev: AgentEvent | None = None
                if agent == "codex":
                    quota = parse_codex_weekly_quota_line(line)
                    if quota is not None:
                        snap = QuotaSnapshot(
                            agent="codex",
                            weekly_remaining_percent=quota["weekly_remaining_percent"],
                            primary_remaining_percent=quota["primary_remaining_percent"],
                            weekly_resets_at=quota["weekly_resets_at"],
                            limit_id=quota["limit_id"],
                            updated_at=time.time(),
                        )
                        save_quota_snapshot(snap)
                        _, handoff_ev = trigger_weekly_handoff_if_needed(
                            snap, cfg, rollout_path=path, home=self.home
                        )
                        if handoff_ev is not None:
                            ev = handoff_ev
                    if ev is None:
                        ev = parse_codex_rollout_line(line, project=proj)
                elif agent == "claude-code":
                    ev = parse_claude_session_line(line, project=proj)
                elif agent == "antigravity":
                    ev = parse_antigravity_transcript_line(line, project=proj)
                elif agent == "opencode":
                    ev = parse_opencode_log_line(line)

                if ev is not None:
                    emitted.append(ev)
                    try:
                        self.on_event(ev)
                    except Exception:  # noqa: BLE001
                        logger.exception("Watcher failed dispatching event: %s", ev)

        # Periodically poll Antigravity CLI (`agy usage --json`) if installed
        now_mono = time.monotonic()
        if cfg.notify_on_low_weekly and (now_mono - self._last_agy_poll) >= 60.0:
            self._last_agy_poll = now_mono
            agy_snap = poll_antigravity_cli_usage()
            if agy_snap is not None:
                _, agy_ev = trigger_weekly_handoff_if_needed(agy_snap, cfg, home=self.home)
                if agy_ev is not None:
                    emitted.append(agy_ev)
                    try:
                        self.on_event(agy_ev)
                    except Exception:  # noqa: BLE001
                        logger.exception("Watcher failed dispatching Antigravity handoff")

        return emitted

    def run_forever(self, stop_event: threading.Event) -> None:
        self.poll_once()
        while not stop_event.wait(self.poll_interval):
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001
                logger.exception("SessionLimitWatcher poll failed")
