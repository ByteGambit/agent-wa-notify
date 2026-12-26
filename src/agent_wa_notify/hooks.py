"""Official lifecycle hook installers and uninstallers for coding agents.

Supports:
- Antigravity: ~/.gemini/config/hooks.json (Stop hook)
- Claude Code: ~/.claude/settings.json (Stop & Notification hooks)
- OpenAI Codex CLI: ~/.codex/config.toml (root `notify` command)
- OpenCode: ~/.config/opencode/plugins/agent-wa-notify.js (session.idle, session.error, permission.updated)

All installers only configure official, documented notification/lifecycle hooks.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

HOOK_MARKER = "agent-wa-notify"
HOOK_MARKERS = ("agent-wa-notify", "agent_wa_notify")
ANTIGRAVITY_HOOK_KEY = "agent-wa-notify"


def contains_hook_marker(text: str) -> bool:
    return any(m in text for m in HOOK_MARKERS)


def resolve_cli_argv(agent: str, event_hint: str = "", *, subcommand: str = "hook") -> list[str]:
    """Return an absolute command argv that runs silently (no console flash on Windows)."""
    if os.name == "nt":
        # Prefer GUI-subsystem shim (`agent-wa-notify-hook.exe`) so hooks NEVER flash a terminal window
        candidates = ["agent-wa-notify-hook.exe", "agent-wa-notify.exe"]
    else:
        candidates = ["agent-wa-notify"]

    exe = None
    for name in candidates:
        found = shutil.which(name)
        if found:
            exe = found
            break
        local_bin = Path.home() / ".local" / "bin" / name
        if local_bin.exists():
            exe = str(local_bin)
            break

    if exe:
        cmd = [exe, subcommand, "--agent", agent]
    else:
        py = sys.executable
        if os.name == "nt":
            pyw = Path(sys.executable).with_name("pythonw.exe")
            if pyw.exists():
                py = str(pyw)
        cmd = [py, "-m", "agent_wa_notify.cli", subcommand, "--agent", agent]
    if event_hint:
        cmd.extend(["--event", event_hint])
    return cmd


def _quote_cmd(argv: list[str], *, is_windows: bool | None = None) -> str:
    win = (os.name == "nt") if is_windows is None else is_windows
    if not win:
        return " ".join(shlex.quote(part) for part in argv)
    quoted: list[str] = []
    for part in argv:
        if any(c in part for c in (" ", "\t", '"')):
            quoted.append('"' + part.replace('"', '\\"') + '"')
        else:
            quoted.append(part)
    return " ".join(quoted)


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def _write_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Antigravity (~/.gemini/config/hooks.json)
# ---------------------------------------------------------------------------

def get_antigravity_hooks_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    return base / ".gemini" / "config" / "hooks.json"


def install_antigravity_hook(home: Path | None = None) -> Path:
    path = get_antigravity_hooks_path(home)
    data = _read_json_dict(path)
    stop_cmd = _quote_cmd(resolve_cli_argv("antigravity"))
    guard_cmd = _quote_cmd(resolve_cli_argv("antigravity", subcommand="guard"))
    data[ANTIGRAVITY_HOOK_KEY] = {
        "enabled": True,
        "PreInvocation": [
            {
                "type": "command",
                "command": guard_cmd,
                "timeout": 5,
            }
        ],
        "PreToolUse": [
            {
                "matcher": "ask_question",
                "hooks": [
                    {
                        "type": "command",
                        "command": stop_cmd,
                        "timeout": 5,
                    }
                ],
            }
        ],
        "Stop": [
            {
                "type": "command",
                "command": stop_cmd,
                "timeout": 10,
            }
        ],
    }
    _write_json_dict(path, data)
    return path


def uninstall_antigravity_hook(home: Path | None = None) -> bool:
    path = get_antigravity_hooks_path(home)
    if not path.exists():
        return False
    data = _read_json_dict(path)
    if ANTIGRAVITY_HOOK_KEY not in data:
        return False
    del data[ANTIGRAVITY_HOOK_KEY]
    _write_json_dict(path, data)
    return True


# ---------------------------------------------------------------------------
# 2. Claude Code (~/.claude/settings.json)
# ---------------------------------------------------------------------------

def get_claude_settings_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    return base / ".claude" / "settings.json"


def _entry_has_marker(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    for h in entry.get("hooks", []):
        if isinstance(h, dict) and contains_hook_marker(str(h.get("command", ""))):
            return True
    return False


def install_claude_code_hook(home: Path | None = None) -> Path:
    path = get_claude_settings_path(home)
    data = _read_json_dict(path)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks

    stop_list = [e for e in hooks.get("Stop", []) if not _entry_has_marker(e)]
    stop_list.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": _quote_cmd(resolve_cli_argv("claude-code", "Stop")),
                    "timeout": 10,
                }
            ]
        }
    )
    hooks["Stop"] = stop_list

    notif_list = [e for e in hooks.get("Notification", []) if not _entry_has_marker(e)]
    notif_list.append(
        {
            "matcher": "",
            "hooks": [
                {
                    "type": "command",
                    "command": _quote_cmd(resolve_cli_argv("claude-code", "Notification")),
                    "timeout": 10,
                }
            ],
        }
    )
    hooks["Notification"] = notif_list

    pre_list = [e for e in hooks.get("PreToolUse", []) if not _entry_has_marker(e)]
    pre_list.append(
        {
            "matcher": "",
            "hooks": [
                {
                    "type": "command",
                    "command": _quote_cmd(resolve_cli_argv("claude-code", subcommand="guard")),
                    "timeout": 5,
                }
            ],
        }
    )
    hooks["PreToolUse"] = pre_list

    # Install official statusLine quota reader if none (or ours) is configured
    existing_sl = data.get("statusLine")
    sl_cmd = _quote_cmd(resolve_cli_argv("claude-code", subcommand="statusline"))
    if not existing_sl or (
        isinstance(existing_sl, dict) and contains_hook_marker(str(existing_sl.get("command", "")))
    ):
        data["statusLine"] = {
            "type": "command",
            "command": sl_cmd,
            "padding": 0,
        }

    _write_json_dict(path, data)
    return path


def uninstall_claude_code_hook(home: Path | None = None) -> bool:
    path = get_claude_settings_path(home)
    if not path.exists():
        return False
    data = _read_json_dict(path)
    hooks = data.get("hooks")
    changed = False
    if isinstance(hooks, dict):
        for key in ("Stop", "Notification", "PreToolUse"):
            items = hooks.get(key)
            if isinstance(items, list):
                filtered = [e for e in items if not _entry_has_marker(e)]
                if len(filtered) != len(items):
                    changed = True
                    if filtered:
                        hooks[key] = filtered
                    else:
                        del hooks[key]
    sl = data.get("statusLine")
    if isinstance(sl, dict) and contains_hook_marker(str(sl.get("command", ""))):
        del data["statusLine"]
        changed = True
    if changed:
        _write_json_dict(path, data)
    return changed


# ---------------------------------------------------------------------------
# 3. OpenAI Codex CLI (~/.codex/config.toml)
# ---------------------------------------------------------------------------

def get_codex_config_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    return base / ".codex" / "config.toml"


def _toml_array(items: list[str]) -> str:
    escaped = [json.dumps(item) for item in items]
    return "[" + ", ".join(escaped) + "]"


def install_codex_hook(home: Path | None = None) -> Path:
    """Insert or update top-level `notify = [...]` before any TOML [table] header."""
    path = get_codex_config_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    argv = resolve_cli_argv("codex")
    notify_line = f"notify = {_toml_array(argv)}  # {HOOK_MARKER}"

    if not path.exists():
        path.write_text(notify_line + "\n", encoding="utf-8")
        return path

    lines = path.read_text(encoding="utf-8").splitlines()
    # Find index of first table header `[section]`
    first_table_idx = len(lines)
    for i, line in enumerate(lines):
        if re.match(r"^\s*\[", line):
            first_table_idx = i
            break

    # Replace existing top-level `notify = ...` if present above first table
    notify_idx = None
    for i in range(first_table_idx):
        if re.match(r"^\s*notify\s*=", lines[i]):
            notify_idx = i
            break

    if notify_idx is not None:
        existing_line = lines[notify_idx]
        if "--previous-notify" in existing_line and "codex-computer-use" in existing_line:
            # Preserve Codex Desktop's computer-use wrapper and update our embedded JSON argv
            prev_json = json.dumps(argv, separators=(",", ":"))
            escaped_prev = json.dumps(prev_json)
            updated = re.sub(
                r'("--previous-notify"\s*,\s*)"(?:\\.|[^"\\])*"',
                lambda m: m.group(1) + escaped_prev,
                existing_line,
            )
            if HOOK_MARKER not in updated:
                updated = updated.rstrip() + f"  # {HOOK_MARKER}"
            lines[notify_idx] = updated
        else:
            lines[notify_idx] = notify_line
    else:
        lines.insert(first_table_idx, notify_line)
        if first_table_idx < len(lines) - 1 and lines[first_table_idx + 1].strip():
            lines.insert(first_table_idx + 1, "")

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def uninstall_codex_hook(home: Path | None = None) -> bool:
    path = get_codex_config_path(home)
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    filtered = [line for line in lines if not (re.match(r"^\s*notify\s*=", line) and HOOK_MARKER in line)]
    if len(filtered) == len(lines):
        return False
    path.write_text("\n".join(filtered).rstrip() + "\n", encoding="utf-8")
    return True


# ---------------------------------------------------------------------------
# 4. OpenCode (~/.config/opencode/plugins/agent-wa-notify.js)
# ---------------------------------------------------------------------------

def get_opencode_plugin_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and home is None:
        return Path(xdg) / "opencode" / "plugins" / "agent-wa-notify.js"
    return base / ".config" / "opencode" / "plugins" / "agent-wa-notify.js"


def install_opencode_hook(home: Path | None = None) -> Path:
    path = get_opencode_plugin_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    argv = resolve_cli_argv("opencode")
    cmd_json = json.dumps(argv)

    plugin_js = f"""// Auto-generated by {HOOK_MARKER}
// Official OpenCode v2 event plugin (default export with id + setup):
// notifies WhatsApp Web when a session finishes, errors, hits a limit, or needs permission.
import {{ spawn }} from "node:child_process";

const NOTIFY_ARGV = {cmd_json};
const INTERESTING_EVENTS = new Set([
  "session.idle",
  "session.execution.succeeded",
  "session.error",
  "session.execution.failed",
  "permission.updated",
  "permission.asked",
  "question.asked",
]);

function dispatch(payload) {{
  try {{
    const [cmd, ...args] = NOTIFY_ARGV;
    const child = spawn(cmd, args, {{
      stdio: ["pipe", "ignore", "ignore"],
      detached: true,
      windowsHide: true,
    }});
    child.stdin.write(JSON.stringify(payload));
    child.stdin.end();
    child.unref();
  }} catch {{
    // Never break the OpenCode session if notifications fail.
  }}
}}

function handleEvent(event, directory) {{
  if (!event || !event.type) return;
  if (!INTERESTING_EVENTS.has(event.type)) return;
  dispatch({{
    type: event.type,
    directory: directory || event.properties?.directory || process.cwd(),
    error: event.properties?.error || event.error || "",
    message: event.properties?.message || "",
  }});
}}

export default {{
  id: "{HOOK_MARKER}",
  async setup(ctx) {{
    const directory = ctx?.directory || process.cwd();
    const evBus = ctx?.event;
    if (evBus && typeof evBus.listen === "function") {{
      const unsub = evBus.listen((payload) => {{
        const ev = payload?.event || payload;
        handleEvent(ev, directory);
      }});
      return () => {{
        if (typeof unsub === "function") unsub();
      }};
    }}
    if (evBus && typeof evBus.subscribe === "function") {{
      const unsub = evBus.subscribe((payload) => {{
        const ev = payload?.event || payload;
        handleEvent(ev, directory);
      }});
      return () => {{
        if (typeof unsub === "function") unsub();
      }};
    }}
    return {{
      event: async ({{ event }}) => {{
        handleEvent(event, directory);
      }},
    }};
  }},
}};
"""
    path.write_text(plugin_js, encoding="utf-8")
    return path


def uninstall_opencode_hook(home: Path | None = None) -> bool:
    path = get_opencode_plugin_path(home)
    if not path.exists():
        return False
    path.unlink()
    return True


def install_all_hooks(agents: list[str], home: Path | None = None) -> dict[str, Path]:
    installed: dict[str, Path] = {}
    for agent in agents:
        if agent == "antigravity":
            installed[agent] = install_antigravity_hook(home)
        elif agent == "claude-code":
            installed[agent] = install_claude_code_hook(home)
        elif agent == "codex":
            installed[agent] = install_codex_hook(home)
        elif agent == "opencode":
            installed[agent] = install_opencode_hook(home)
    return installed


def uninstall_all_hooks(agents: list[str], home: Path | None = None) -> dict[str, bool]:
    removed: dict[str, bool] = {}
    for agent in agents:
        if agent == "antigravity":
            removed[agent] = uninstall_antigravity_hook(home)
        elif agent == "claude-code":
            removed[agent] = uninstall_claude_code_hook(home)
        elif agent == "codex":
            removed[agent] = uninstall_codex_hook(home)
        elif agent == "opencode":
            removed[agent] = uninstall_opencode_hook(home)
    return removed
