"""Unified 5-hour & 7-day weekly quota tracking and low-quota stop guard.

Supports official quota feeds from:
- Codex:       `token_count.rate_limits.primary` (5h) & `secondary` (7d)
- Claude Code: `statusLine` JSON `rate_limits.five_hour` & `seven_day`
- Antigravity: `agy usage --json` / `statusLine` JSON
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import NotifyConfig, get_app_dir


@dataclass
class QuotaSnapshot:
    agent: str
    weekly_remaining_percent: float | None = None
    primary_remaining_percent: float | None = None
    weekly_resets_at: int | None = None
    primary_resets_at: int | None = None
    limit_id: str = "default"
    updated_at: float = 0.0

    def is_weekly_low(self, threshold_percent: int, now_ts: float | None = None) -> bool:
        if self.weekly_remaining_percent is None:
            return False
        now = now_ts if now_ts is not None else time.time()
        # If the weekly reset timestamp is already in the past, quota has reset!
        if self.weekly_resets_at and now >= self.weekly_resets_at:
            return False
        # Ignore stale snapshots older than 24 hours if no reset timestamp was given
        if not self.weekly_resets_at and self.updated_at and (now - self.updated_at) > 86400:
            return False
        return self.weekly_remaining_percent <= max(1, int(threshold_percent))

    def cycle_key(self) -> str:
        return f"{self.agent}:{self.limit_id}:{self.weekly_resets_at or 'default'}"


def get_quota_state_path() -> Path:
    return get_app_dir() / "quota_state.json"


def load_all_quotas() -> dict[str, QuotaSnapshot]:
    path = get_quota_state_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        out: dict[str, QuotaSnapshot] = {}
        for agent, item in raw.items():
            if isinstance(item, dict):
                valid = {f.name for f in QuotaSnapshot.__dataclass_fields__.values()}
                out[agent] = QuotaSnapshot(**{k: v for k, v in item.items() if k in valid})
        return out
    except (OSError, json.JSONDecodeError, TypeError):
        return {}


def save_quota_snapshot(snap: QuotaSnapshot) -> Path:
    path = get_quota_state_path()
    all_q = load_all_quotas()
    if not snap.updated_at:
        snap.updated_at = time.time()
    all_q[snap.agent] = snap
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {k: asdict(v) for k, v in all_q.items()}
    path.write_text(json.dumps(serialized, indent=2), encoding="utf-8")
    return path


def get_agent_quota(agent: str) -> QuotaSnapshot | None:
    return load_all_quotas().get(agent)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> int | None:
    f = _to_float(val)
    return int(f) if f is not None else None


def parse_claude_statusline_quota(payload: dict[str, Any]) -> QuotaSnapshot | None:
    """Parse Claude Code's official statusLine stdin JSON (`rate_limits.five_hour` & `seven_day`)."""
    rl = payload.get("rate_limits")
    if not isinstance(rl, dict):
        return None

    seven = rl.get("seven_day") or rl.get("weekly")
    five = rl.get("five_hour") or rl.get("session")

    weekly_rem: float | None = None
    weekly_reset: int | None = None
    if isinstance(seven, dict):
        if seven.get("remaining_percentage") is not None:
            weekly_rem = _to_float(seven.get("remaining_percentage"))
        elif seven.get("used_percentage") is not None:
            used = _to_float(seven.get("used_percentage"))
            if used is not None:
                weekly_rem = max(0.0, 100.0 - used)
        elif seven.get("used_percent") is not None:
            used = _to_float(seven.get("used_percent"))
            if used is not None:
                weekly_rem = max(0.0, 100.0 - used)
        weekly_reset = _to_int(seven.get("resets_at"))

    primary_rem: float | None = None
    primary_reset: int | None = None
    if isinstance(five, dict):
        if five.get("remaining_percentage") is not None:
            primary_rem = _to_float(five.get("remaining_percentage"))
        elif five.get("used_percentage") is not None:
            used = _to_float(five.get("used_percentage"))
            if used is not None:
                primary_rem = max(0.0, 100.0 - used)
        primary_reset = _to_int(five.get("resets_at"))

    if weekly_rem is None and primary_rem is None:
        return None

    return QuotaSnapshot(
        agent="claude-code",
        weekly_remaining_percent=weekly_rem,
        primary_remaining_percent=primary_rem,
        weekly_resets_at=weekly_reset,
        primary_resets_at=primary_reset,
        limit_id="claude",
        updated_at=time.time(),
    )


def _extract_percent_pair(obj: dict[str, Any]) -> tuple[float | None, int | None]:
    """Extract (remaining_percent, resets_at) from a generic quota bucket dict."""
    rem: float | None = None
    for rem_key in ("remaining_percentage", "remaining_percent", "remainingPercent", "remaining"):
        if obj.get(rem_key) is not None:
            rem = _to_float(obj.get(rem_key))
            if rem is not None:
                # Normalize 0..1 fractions if a field reports ratio instead of 0..100
                if 0.0 < rem <= 1.0 and "ratio" in rem_key.lower():
                    rem *= 100.0
                break
    if rem is None:
        for used_key in ("used_percentage", "used_percent", "usedPercent", "utilization"):
            if obj.get(used_key) is not None:
                used = _to_float(obj.get(used_key))
                if used is not None:
                    rem = max(0.0, 100.0 - used)
                    break
    reset = _to_int(obj.get("resets_at") or obj.get("resetsAt") or obj.get("reset_at") or obj.get("resetTime"))
    return rem, reset


def parse_antigravity_usage_json(payload: Any) -> QuotaSnapshot | None:
    """Parse `agy usage --json` or Antigravity CLI statusLine JSON into a QuotaSnapshot."""
    if not isinstance(payload, dict):
        return None

    weekly_candidates: list[tuple[float, int | None]] = []
    primary_candidates: list[tuple[float, int | None]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return

        for k, v in node.items():
            kl = k.lower()
            if isinstance(v, dict):
                if any(tok in kl for tok in ("weekly", "seven_day", "7d", "7_day", "secondary")):
                    rem, rst = _extract_percent_pair(v)
                    if rem is not None:
                        weekly_candidates.append((rem, rst))
                elif any(tok in kl for tok in ("five_hour", "5h", "5_hour", "primary", "session")):
                    rem, rst = _extract_percent_pair(v)
                    if rem is not None:
                        primary_candidates.append((rem, rst))
                else:
                    _walk(v)
            elif isinstance(v, list):
                _walk(v)

        # Also check flat bucket objects with a window/name field
        label = str(node.get("window") or node.get("period") or node.get("name") or "").lower()
        if label:
            rem, rst = _extract_percent_pair(node)
            if rem is not None:
                if any(tok in label for tok in ("week", "7d", "7 day")):
                    weekly_candidates.append((rem, rst))
                elif any(tok in label for tok in ("5h", "5 hour", "5-hour")):
                    primary_candidates.append((rem, rst))

    _walk(payload)

    if not weekly_candidates and not primary_candidates:
        return None

    # Use the lowest (most constrained) remaining percentage across model pools
    weekly_rem, weekly_reset = (
        min(weekly_candidates, key=lambda x: x[0]) if weekly_candidates else (None, None)
    )
    primary_rem, primary_reset = (
        min(primary_candidates, key=lambda x: x[0]) if primary_candidates else (None, None)
    )

    return QuotaSnapshot(
        agent="antigravity",
        weekly_remaining_percent=weekly_rem,
        primary_remaining_percent=primary_rem,
        weekly_resets_at=weekly_reset,
        primary_resets_at=primary_reset,
        limit_id="antigravity",
        updated_at=time.time(),
    )


def poll_antigravity_cli_usage() -> QuotaSnapshot | None:
    """Run official `agy usage --json` silently if Antigravity CLI is installed."""
    agy = shutil.which("agy")
    if not agy:
        return None
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 10,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        res = subprocess.run([agy, "usage", "--json"], **kwargs)
        if res.returncode != 0 or not res.stdout.strip():
            return None
        data = json.loads(res.stdout)
        snap = parse_antigravity_usage_json(data)
        if snap is not None:
            save_quota_snapshot(snap)
        return snap
    except Exception:  # noqa: BLE001
        return None


def pick_alternate_target_ai(source_agent: str, configured_target: str) -> str:
    """Ensure the suggested handoff target AI differs from the source AI that ran low."""
    src_norm = source_agent.strip().lower()
    tgt_norm = configured_target.strip().lower()
    aliases = {
        "antigravity": "Antigravity",
        "claude-code": "Claude Code",
        "claude": "Claude Code",
        "codex": "Codex",
        "opencode": "OpenCode",
    }
    src_label = aliases.get(src_norm, source_agent)
    if configured_target.strip() and tgt_norm != src_norm and tgt_norm != src_label.lower():
        return configured_target.strip()
    # Pick a sensible fallback different from source_agent
    for key, label in (("antigravity", "Antigravity"), ("claude-code", "Claude Code"), ("codex", "Codex"), ("opencode", "OpenCode")):
        if key != src_norm:
            return label
    return "Other AI"


def format_statusline_summary(snap: QuotaSnapshot, config: NotifyConfig) -> str:
    parts: list[str] = []
    if snap.primary_remaining_percent is not None:
        parts.append(f"5h:{snap.primary_remaining_percent:.0f}%")
    if snap.weekly_remaining_percent is not None:
        w = snap.weekly_remaining_percent
        if w <= config.weekly_handoff_threshold_percent:
            parts.append(f"7d:{w:.0f}%!HANDOFF")
        else:
            parts.append(f"7d:{w:.0f}%")
    return " | ".join(parts)
