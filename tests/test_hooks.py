"""Tests for non-destructive official hook installation and removal."""

import json
from pathlib import Path

from agent_wa_notify.hooks import (
    install_all_hooks,
    install_codex_hook,
    uninstall_all_hooks,
)


def test_install_and_uninstall_all_agents(tmp_path: Path):
    # Pre-seed existing user settings to verify non-destructive merging
    ag_hooks = tmp_path / ".gemini" / "config" / "hooks.json"
    ag_hooks.parent.mkdir(parents=True)
    ag_hooks.write_text(json.dumps({"existing-hook": {"enabled": True}}), encoding="utf-8")

    claude_cfg = tmp_path / ".claude" / "settings.json"
    claude_cfg.parent.mkdir(parents=True)
    claude_cfg.write_text(
        json.dumps(
            {
                "theme": "dark",
                "hooks": {
                    "Stop": [{"hooks": [{"type": "command", "command": "echo keep-me"}]}]
                },
            }
        ),
        encoding="utf-8",
    )

    codex_cfg = tmp_path / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        'approval_policy = "on-request"\n\n[tui]\nnotifications = true\n',
        encoding="utf-8",
    )

    agents = ["antigravity", "claude-code", "codex", "opencode"]
    installed = install_all_hooks(agents, home=tmp_path)
    assert set(installed.keys()) == set(agents)

    # Verify Antigravity preserved existing hook
    ag_data = json.loads(ag_hooks.read_text(encoding="utf-8"))
    assert "existing-hook" in ag_data
    assert "agent-wa-notify" in ag_data
    assert ag_data["agent-wa-notify"]["Stop"][0]["type"] == "command"

    # Verify Claude Code preserved theme & existing Stop hook and added Notification
    claude_data = json.loads(claude_cfg.read_text(encoding="utf-8"))
    assert claude_data["theme"] == "dark"
    assert len(claude_data["hooks"]["Stop"]) == 2
    assert len(claude_data["hooks"]["Notification"]) == 1

    # Verify Codex inserted `notify = [...]` ABOVE `[tui]`
    codex_text = codex_cfg.read_text(encoding="utf-8")
    assert codex_text.index("notify = [") < codex_text.index("[tui]")

    # Verify idempotency when installing Codex hook twice
    install_codex_hook(home=tmp_path)
    codex_text_2 = codex_cfg.read_text(encoding="utf-8")
    assert codex_text_2.count("notify = [") == 1

    # Verify OpenCode v2 default export plugin exists
    oc_path = installed["opencode"]
    assert oc_path.exists()
    oc_text = oc_path.read_text(encoding="utf-8")
    assert "export default" in oc_text
    assert 'id: "agent-wa-notify"' in oc_text
    assert "session.execution.succeeded" in oc_text

    # Verify clean uninstall preserves user data
    removed = uninstall_all_hooks(agents, home=tmp_path)
    assert all(removed.values())

    ag_after = json.loads(ag_hooks.read_text(encoding="utf-8"))
    assert "existing-hook" in ag_after and "agent-wa-notify" not in ag_after

    claude_after = json.loads(claude_cfg.read_text(encoding="utf-8"))
    assert len(claude_after["hooks"]["Stop"]) == 1
    assert "Notification" not in claude_after["hooks"]

    assert "notify = [" not in codex_cfg.read_text(encoding="utf-8")
    assert not oc_path.exists()
