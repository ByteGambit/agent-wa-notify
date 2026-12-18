"""Configuration management for agent-wa-notify."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def get_app_dir() -> Path:
    """Return the persistent config/session directory (~/.agent-wa-notify)."""
    override = os.environ.get("AGENT_WA_NOTIFY_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".agent-wa-notify"


def get_config_path() -> Path:
    return get_app_dir() / "config.json"


def get_profile_dir() -> Path:
    return get_app_dir() / "wa-profile"


def get_queue_dir() -> Path:
    return get_app_dir() / "queue"


def get_log_path() -> Path:
    return get_app_dir() / "notifier.log"


@dataclass
class NotifyConfig:
    """User configuration stored in ~/.agent-wa-notify/config.json."""

    enabled: bool = True
    group_name: str = "Agent Notifications"
    event_delay_minutes: int = 1
    smart_minute_buffer: bool = True
    use_whatsapp_event: bool = True
    fallback_to_message: bool = True
    headless: bool = False
    browser_channel: str = "auto"  # "auto" | "chrome" | "msedge" | "chromium"
    notify_on_complete: bool = True
    notify_on_error_or_limit: bool = True
    notify_on_attention: bool = True
    notify_on_cancel: bool = False
    cooldown_seconds: int = 10
    language: str = "tr"  # "tr" | "en"
    enabled_agents: list[str] = field(
        default_factory=lambda: ["antigravity", "claude-code", "codex", "opencode"]
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NotifyConfig":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(path: Path | None = None) -> NotifyConfig:
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return NotifyConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return NotifyConfig.from_dict(raw)
    except (OSError, json.JSONDecodeError):
        pass
    return NotifyConfig()


def save_config(config: NotifyConfig, path: Path | None = None) -> Path:
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(config.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return cfg_path
