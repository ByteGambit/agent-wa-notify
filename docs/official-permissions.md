# Official Permission & Autonomy Configuration Guide

Instead of using fragile UI auto-clickers or bypassing security prompts, each
coding agent provides **official, documented permission settings** so you can
reduce repetitive prompts safely on your own terms.

> **Security Tip:** Keep broad auto-approval restricted to trusted workspaces
> or isolated devcontainers/VMs, and keep destructive commands (like `rm -rf`,
> `git push --force`, or credential access) gated.

---

## 1. Google Antigravity

Configure directly inside the Antigravity UI:
1. Open your project root folder as the **Active Workspace** so file edits and
   project commands run cleanly inside the workspace sandbox.
2. When a safe command prefix (for example `uvx`, `pytest`, `dotnet`, `git`)
   prompts for approval, select **Always Allow** once to cache that prefix.
3. Adjust your terminal/tool execution policy in Antigravity **Settings**
   according to your comfort level.

---

## 2. Claude Code (`~/.claude/settings.json`)

Use Claude Code's documented `permissions.allow` allowlist (and `deny` guardrails)
in `~/.claude/settings.json` or project-local `.claude/settings.json`:

```json
{
  "permissions": {
    "allow": [
      "Bash(git status:*)",
      "Bash(git diff:*)",
      "Bash(pytest:*)",
      "Bash(python:*)",
      "Bash(uv:*)",
      "Bash(dotnet:*)",
      "Bash(npm test:*)"
    ],
    "deny": [
      "Bash(rm -rf:*)",
      "Read(./.env)"
    ]
  }
}
```

You can also use Claude Code's documented `--permission-mode acceptEdits` flag
when you want file edits auto-accepted while keeping shell commands reviewed.

---

## 3. OpenAI Codex CLI (`~/.codex/config.toml`)

Place root-level policy keys **above** any `[table]` headers in `~/.codex/config.toml`:

```toml
# Recommended balanced workspace autonomy:
approval_policy = "on-request"
sandbox_mode = "workspace-write"
```

Or launch an isolated session with Codex's documented flag:

```bash
codex --full-auto
```

---

## 4. OpenCode (`~/.config/opencode/opencode.json`)

Configure granular tool rules with OpenCode's documented `permission` matrix:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "permission": {
    "edit": "allow",
    "bash": {
      "*": "ask",
      "git status*": "allow",
      "git diff*": "allow",
      "pytest*": "allow",
      "uv *": "allow",
      "rm -rf*": "deny"
    }
  }
}
```
