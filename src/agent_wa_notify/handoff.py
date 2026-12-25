"""Cross-AI task handoff package generator for low weekly quota (<= 5% remaining).

Collects active project context (recent Codex rollout goals, last assistant
progress, edited files, git status/diff summary) into a ready-to-paste Markdown
handoff prompt, saves it to disk, and optionally copies it to the OS clipboard
so the user can stop the current AI task and continue seamlessly on another AI.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import NotifyConfig, get_app_dir
from .quota import QuotaSnapshot, pick_alternate_target_ai


@dataclass
class HandoffResult:
    project_name: str
    project_dir: str
    source_agent: str
    target_agent: str
    weekly_remaining_percent: float | None
    primary_remaining_percent: float | None
    prompt_text: str
    saved_paths: list[Path] = field(default_factory=list)
    copied_to_clipboard: bool = False


def get_handoffs_dir() -> Path:
    return get_app_dir() / "handoffs"


def _run_git(cwd: Path, args: list[str]) -> str:
    if not cwd.exists():
        return ""
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "capture_output": True,
        "text": True,
        "timeout": 5,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        res = subprocess.run(["git", *args], **kwargs)
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def copy_text_to_clipboard(text: str) -> bool:
    """Copy UTF-8 text to the OS clipboard cleanly without flashing a console."""
    try:
        if sys.platform == "win32":
            # PowerShell Set-Clipboard handles Turkish/Unicode cleanly (unlike clip.exe)
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; Set-Clipboard -Value ([Console]::In.ReadToEnd())",
                ],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                timeout=6,
            )
            return res.returncode == 0
        if sys.platform == "darwin":
            res = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
            return res.returncode == 0
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                res = subprocess.run(cmd, input=text.encode("utf-8"), timeout=5)
                if res.returncode == 0:
                    return True
    except Exception:  # noqa: BLE001
        pass
    return False


def extract_codex_session_context(rollout_path: Path) -> dict[str, Any]:
    """Extract cwd, user goals, recent assistant messages, and edited files from a Codex rollout."""
    info: dict[str, Any] = {
        "cwd": "",
        "user_messages": [],
        "assistant_messages": [],
        "edited_files": [],
    }
    if not rollout_path.exists():
        return info

    try:
        lines = rollout_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return info

    edited: list[str] = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue

        top_type = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue

        if top_type == "session_meta" and not info["cwd"]:
            cwd = payload.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                info["cwd"] = cwd.strip()

        elif top_type == "event_msg":
            ev_type = payload.get("type")
            if ev_type == "item_completed":
                item = payload.get("item")
                if isinstance(item, dict):
                    item_type = item.get("type")
                    if item_type == "FileChange" and isinstance(item.get("changes"), dict):
                        for fpath in item["changes"].keys():
                            if fpath not in edited:
                                edited.append(str(fpath))
                    elif item_type == "UserMessage" and isinstance(item.get("content"), list):
                        parts = [str(c.get("text", "")).strip() for c in item["content"] if isinstance(c, dict)]
                        txt = " ".join(p for p in parts if p)
                        if txt and not txt.startswith("The following is the Codex agent history"):
                            info["user_messages"].append(txt[:400])
            elif ev_type == "task_complete":
                msg = payload.get("last_agent_message")
                if isinstance(msg, str) and msg.strip():
                    info["assistant_messages"].append(msg.strip()[:600])

        elif top_type == "response_item":
            role = payload.get("role")
            content = payload.get("content")
            if role == "assistant" and isinstance(content, list):
                parts = [str(c.get("text", "")).strip() for c in content if isinstance(c, dict) and c.get("text")]
                txt = " ".join(parts).strip()
                if txt:
                    info["assistant_messages"].append(txt[:600])

    info["user_messages"] = info["user_messages"][-3:]
    info["assistant_messages"] = info["assistant_messages"][-2:]
    info["edited_files"] = edited[-20:]
    return info


def find_latest_codex_rollout(home: Path | None = None) -> Path | None:
    base = home or Path.home()
    root = base / ".codex" / "sessions"
    if not root.exists():
        return None
    rollouts = list(root.glob("**/rollout-*.jsonl"))
    if not rollouts:
        return None
    rollouts.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return rollouts[0]


def extract_generic_jsonl_context(path: Path) -> dict[str, Any]:
    """Extract recent user/assistant messages and cwd from Claude Code or Antigravity JSONL logs."""
    info: dict[str, Any] = {"cwd": "", "user_messages": [], "assistant_messages": [], "edited_files": []}
    if not path.exists():
        return info
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]
    except OSError:
        return info

    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if not info["cwd"] and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
            info["cwd"] = obj["cwd"].strip()
        role = str(obj.get("role") or obj.get("type") or "").lower()
        msg_obj = obj.get("message")
        text = ""
        if isinstance(msg_obj, dict):
            role = str(msg_obj.get("role") or role).lower()
            content = msg_obj.get("content")
            if isinstance(content, str):
                text = content.strip()
            elif isinstance(content, list):
                text = " ".join(str(c.get("text", "")).strip() for c in content if isinstance(c, dict)).strip()
        elif isinstance(msg_obj, str):
            text = msg_obj.strip()
        elif isinstance(obj.get("content"), str):
            text = obj["content"].strip()

        if not text:
            continue
        if "user" in role:
            info["user_messages"].append(text[:400])
        elif "assistant" in role or "model" in role:
            info["assistant_messages"].append(text[:600])

    info["user_messages"] = info["user_messages"][-3:]
    info["assistant_messages"] = info["assistant_messages"][-2:]
    return info


def build_handoff_package(
    config: NotifyConfig,
    *,
    source_agent: str = "codex",
    rollout_path: Path | None = None,
    project_dir: Path | None = None,
    last_user_input: str = "",
    weekly_remaining_percent: float | None = None,
    primary_remaining_percent: float | None = None,
    weekly_resets_at: int | None = None,
    home: Path | None = None,
) -> HandoffResult:
    """Create a complete ready-to-paste handoff prompt, save it, and copy to clipboard."""
    ctx: dict[str, Any] = {"cwd": "", "user_messages": [], "assistant_messages": [], "edited_files": []}
    if rollout_path is None and source_agent == "codex":
        rollout_path = find_latest_codex_rollout(home)
    if rollout_path is not None and rollout_path.exists():
        if source_agent == "codex":
            ctx = extract_codex_session_context(rollout_path)
        else:
            ctx = extract_generic_jsonl_context(rollout_path)
    if last_user_input and last_user_input not in ctx["user_messages"]:
        ctx["user_messages"].append(last_user_input[:400])

    resolved_dir = project_dir or (Path(ctx["cwd"]) if ctx["cwd"] else Path.cwd())
    proj_name = resolved_dir.name or "Project"
    branch = _run_git(resolved_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    git_status = _run_git(resolved_dir, ["status", "--short"])
    git_diff_stat = _run_git(resolved_dir, ["diff", "--stat"])
    recent_commits = _run_git(resolved_dir, ["log", "-n", "5", "--oneline"])

    reset_str = ""
    if weekly_resets_at:
        try:
            reset_str = datetime.fromtimestamp(int(weekly_resets_at)).strftime("%Y-%m-%d %H:%M")
        except (OSError, ValueError):
            reset_str = str(weekly_resets_at)

    target = pick_alternate_target_ai(source_agent, config.handoff_target_ai or "Antigravity")
    is_en = config.language == "en"
    rem_str = f"{weekly_remaining_percent:.0f}%" if weekly_remaining_percent is not None else f"<={config.weekly_handoff_threshold_percent}%"

    lines: list[str] = []
    if is_en:
        lines.append(f"# AI Task Handoff — {proj_name}")
        lines.append("")
        lines.append(
            f"This task was running on **{source_agent}** and is being paused because weekly quota "
            f"dropped to **{rem_str} remaining**. Please take over on **{target}** and continue from here."
        )
    else:
        lines.append(f"# AI Görev Devri (Handoff) — {proj_name}")
        lines.append("")
        lines.append(
            f"Bu görev **{source_agent}** üzerinde çalışıyordu; haftalık kota **{rem_str}** seviyesine "
            f"düştüğü için durduruldu. Lütfen **{target}** üzerinde mevcut durumdan devam edip görevi tamamla."
        )

    lines.append("")
    lines.append(f"- **Proje Klasörü / Path:** `{resolved_dir}`")
    if branch:
        lines.append(f"- **Git Branch:** `{branch}`")
    if weekly_remaining_percent is not None:
        lines.append(f"- **Haftalık Kalan Kota:** `{weekly_remaining_percent:.1f}%`" + (f" (Sıfırlanma: {reset_str})" if reset_str else ""))
    if primary_remaining_percent is not None:
        lines.append(f"- **5 Saatlik Kalan Kota:** `{primary_remaining_percent:.1f}%`")

    if ctx["user_messages"]:
        lines.append("")
        lines.append("## 1. Görev Hedefi / Son Kullanıcı İstekleri")
        for msg in ctx["user_messages"]:
            lines.append(f"- {msg}")

    if ctx["assistant_messages"]:
        lines.append("")
        lines.append("## 2. Kaldığı Yer / Son İlerleme")
        for msg in ctx["assistant_messages"]:
            lines.append(f"> {msg}")

    if ctx["edited_files"] or git_status:
        lines.append("")
        lines.append("## 3. Değişen Dosyalar & Git Durumu")
        if git_status:
            lines.append("```text")
            lines.append(git_status[:1500])
            lines.append("```")
        elif ctx["edited_files"]:
            for fp in ctx["edited_files"]:
                lines.append(f"- `{fp}`")

    if git_diff_stat:
        lines.append("")
        lines.append("### Diff Özeti")
        lines.append("```text")
        lines.append(git_diff_stat[:1200])
        lines.append("```")

    if recent_commits:
        lines.append("")
        lines.append("### Son Commit'ler")
        lines.append("```text")
        lines.append(recent_commits)
        lines.append("```")

    lines.append("")
    lines.append("## 4. Devam Talimatı")
    if is_en:
        lines.append(
            "Inspect the modified files and git diff above, verify what is already done, "
            "and complete the remaining steps without redoing finished work."
        )
    else:
        lines.append(
            "Yukarıdaki değişen dosyaları ve git diff'i kontrol et, bitmiş işleri tekrar yapmadan "
            "kalan adımları tamamla ve test edip doğrula."
        )

    prompt_text = "\n".join(lines).strip() + "\n"

    saved_paths: list[Path] = []
    hdir = get_handoffs_dir()
    hdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_proj = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in proj_name)
    archive_file = hdir / f"HANDOFF_{safe_proj}_{ts}.md"
    archive_file.write_text(prompt_text, encoding="utf-8")
    saved_paths.append(archive_file)

    latest_file = hdir / "LATEST_HANDOFF.md"
    latest_file.write_text(prompt_text, encoding="utf-8")

    if config.handoff_write_project_file and resolved_dir.exists() and resolved_dir.is_dir():
        try:
            proj_handoff = resolved_dir / "AI_HANDOFF.md"
            proj_handoff.write_text(prompt_text, encoding="utf-8")
            saved_paths.append(proj_handoff)
        except OSError:
            pass

    copied = False
    if config.handoff_copy_to_clipboard:
        copied = copy_text_to_clipboard(prompt_text)

    return HandoffResult(
        project_name=proj_name,
        project_dir=str(resolved_dir),
        source_agent=source_agent,
        target_agent=target,
        weekly_remaining_percent=weekly_remaining_percent,
        primary_remaining_percent=primary_remaining_percent,
        prompt_text=prompt_text,
        saved_paths=saved_paths,
        copied_to_clipboard=copied,
    )


def _handoff_state_path() -> Path:
    return get_app_dir() / "handoff_state.json"


def has_handed_off_cycle(cycle_key: str) -> bool:
    path = _handoff_state_path()
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(data, dict) and bool(data.get(cycle_key))
    except (OSError, json.JSONDecodeError):
        return False


def mark_handed_off_cycle(cycle_key: str) -> None:
    import time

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


def trigger_weekly_handoff_if_needed(
    snap: QuotaSnapshot,
    config: NotifyConfig,
    *,
    rollout_path: Path | None = None,
    project_dir: Path | None = None,
    last_user_input: str = "",
    home: Path | None = None,
) -> tuple[HandoffResult | None, Any | None]:
    """Build handoff package & AgentEvent once per weekly reset cycle when <= threshold%."""
    from .events import AgentEvent

    if not config.notify_on_low_weekly:
        return None, None
    if not snap.is_weekly_low(config.weekly_handoff_threshold_percent):
        return None, None

    cycle = snap.cycle_key()
    if has_handed_off_cycle(cycle):
        return None, None

    mark_handed_off_cycle(cycle)
    result = build_handoff_package(
        config,
        source_agent=snap.agent,
        rollout_path=rollout_path,
        project_dir=project_dir,
        last_user_input=last_user_input,
        weekly_remaining_percent=snap.weekly_remaining_percent,
        primary_remaining_percent=snap.primary_remaining_percent,
        weekly_resets_at=snap.weekly_resets_at,
        home=home,
    )
    rem = snap.weekly_remaining_percent or 0.0
    clip_note = "Pano kopyalandı (Ctrl+V)!" if result.copied_to_clipboard else ""
    file_note = str(result.saved_paths[-1]) if result.saved_paths else ""
    summary = (
        f"Haftalık kota %{rem:.0f} kaldı! Görev durdurulup {result.target_agent} ile devam için hazırlandı. "
        f"{clip_note} Dosya: {file_note}"
    ).strip()
    ev = AgentEvent(
        agent=snap.agent,
        kind="handoff",
        project=result.project_name,
        summary=summary[:350],
        raw_reason=f"weekly_remaining_{rem:.0f}pct",
    )
    return result, ev
