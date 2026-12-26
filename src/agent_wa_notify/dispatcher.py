"""Non-blocking hook dispatcher, debounce, queue, and background worker."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .config import NotifyConfig, get_app_dir, get_log_path, get_queue_dir, load_config
from .events import AgentEvent, parse_agent_payload
from .whatsapp import send_events_batch

logger = logging.getLogger("agent_wa_notify.dispatcher")


def _configure_logging() -> None:
    log_path = get_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def _debounce_state_path() -> Path:
    return get_app_dir() / "debounce.json"


def is_debounced(event: AgentEvent, config: NotifyConfig, now_ts: float | None = None) -> bool:
    """Return True if a matching notification was already sent within cooldown_seconds.

    Rate-limit ('limit') and error ('error') alerts use at most a 15-second
    debounce so urgent quota hits are never swallowed by a long completion cooldown.
    """
    cooldown = max(0, int(config.cooldown_seconds))
    if event.kind in {"limit", "error", "handoff", "permission", "question"}:
        cooldown = min(cooldown, 15)
    if cooldown == 0:
        return False

    now = now_ts if now_ts is not None else time.time()
    path = _debounce_state_path()
    state: dict[str, float] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state = {k: float(v) for k, v in raw.items()}
        except (OSError, ValueError, TypeError):
            state = {}

    key = f"{event.agent}:{event.kind}:{event.project}"
    last = state.get(key)
    if last is not None and (now - last) < cooldown:
        return True

    state[key] = now
    # Prune stale keys older than 1 hour
    state = {k: v for k, v in state.items() if (now - v) < 3600}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    return False


def enqueue_event(event: AgentEvent) -> Path:
    qdir = get_queue_dir()
    qdir.mkdir(parents=True, exist_ok=True)
    fname = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.json"
    fpath = qdir / fname
    fpath.write_text(json.dumps(asdict(event), ensure_ascii=False), encoding="utf-8")
    return fpath


def spawn_detached_worker() -> None:
    """Spawn the background worker silently (pythonw.exe on Windows -> ZERO console window)."""
    py = sys.executable
    if os.name == "nt":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if pyw.exists():
            py = str(pyw)
    cmd = [py, "-m", "agent_wa_notify.cli", "worker"]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def is_app_running() -> bool:
    """Return True only if tray, GUI, or watch daemon is genuinely alive right now."""
    app_dir = get_app_dir()
    for lock_name in ("tray.lock", "gui.lock", "watch.lock"):
        lock_path = app_dir / lock_name
        if not lock_path.exists():
            continue
        try:
            raw_pid = lock_path.read_text(encoding="ascii", errors="ignore").strip()
            if raw_pid.isdigit() and _is_pid_alive(int(raw_pid)):
                return True
        except OSError:
            continue
    return False


def dispatch_event(event: AgentEvent, *, spawn_worker: bool = True) -> bool:
    """Apply enabled/running/filter/debounce checks, enqueue an AgentEvent, and spawn worker."""
    config = load_config()
    if not config.enabled:
        return False
    if config.require_app_running and not is_app_running():
        return False
    if not event.should_notify(config):
        return False
    if is_debounced(event, config):
        return False

    enqueue_event(event)
    if spawn_worker:
        spawn_detached_worker()
    return True


def handle_hook_invocation(
    agent: str,
    raw_payload: str,
    event_hint: str = "",
    *,
    spawn_worker: bool = True,
) -> bool:
    """Fast entrypoint invoked by agent hooks. Always stays non-blocking and fail-safe."""
    config = load_config()
    if not config.enabled:
        return False
    if config.require_app_running and not is_app_running():
        return False
    payload: dict[str, Any] = {}
    if raw_payload.strip():
        try:
            parsed = json.loads(raw_payload)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {"message": raw_payload.strip()}

    event = parse_agent_payload(agent, payload, event_hint=event_hint)
    if event is None:
        return False
    return dispatch_event(event, spawn_worker=spawn_worker)


def _is_pid_alive(pid: int) -> bool:
    """Cross-platform check whether a process ID is currently running."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259  # STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _acquire_worker_lock(lock_path: Path, stale_seconds: int = 180) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.exists():
        try:
            age = time.time() - lock_path.stat().st_mtime
            raw_pid = lock_path.read_text(encoding="ascii", errors="ignore").strip()
            pid_dead = raw_pid.isdigit() and not _is_pid_alive(int(raw_pid))
            if age > stale_seconds or pid_dead:
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        return True
    except FileExistsError:
        return False


def run_worker_once(config: NotifyConfig | None = None) -> int:
    """Drain queued events under an exclusive file lock."""
    _configure_logging()
    cfg = config or load_config()
    lock_path = get_app_dir() / "worker.lock"

    if not _acquire_worker_lock(lock_path):
        logger.info("Another worker is already active; queued item will be picked up by it.")
        return 0

    total_delivered = 0
    try:
        qdir = get_queue_dir()
        while True:
            files = sorted(qdir.glob("*.json")) if qdir.exists() else []
            if not files:
                break

            batch_events: list[AgentEvent] = []
            batch_files: list[Path] = []
            for f in files:
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    batch_events.append(AgentEvent(**data))
                    batch_files.append(f)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Dropping corrupted queue item %s: %s", f.name, exc)
                    f.unlink(missing_ok=True)

            if not batch_events:
                break

            # Re-check enabled flag and live app status right before launching browser
            latest_cfg = load_config() if config is None else cfg
            if not latest_cfg.enabled or (latest_cfg.require_app_running and not is_app_running()):
                logger.info("App closed or notifications disabled; dropping %d queued event(s).", len(batch_events))
                for f in batch_files:
                    f.unlink(missing_ok=True)
                break

            # Deduplicate identical (agent, kind, project) events queued concurrently
            deduped_events: list[AgentEvent] = []
            seen_keys: set[tuple[str, str, str]] = set()
            for ev in batch_events:
                k = (ev.agent, ev.kind, ev.project)
                if k not in seen_keys:
                    seen_keys.add(k)
                    deduped_events.append(ev)

            try:
                for ev in deduped_events:
                    logger.info(
                        "Dispatching event: agent=%s kind=%s reason=%s project=%s",
                        ev.agent,
                        ev.kind,
                        ev.raw_reason,
                        ev.project,
                    )
                delivered = send_events_batch(deduped_events, latest_cfg)
                total_delivered += delivered
            except Exception as exc:  # noqa: BLE001
                logger.exception("WhatsApp batch delivery failed: %s", exc)
                # Drop processed files to avoid infinite retry loops; error is logged.
            finally:
                for f in batch_files:
                    f.unlink(missing_ok=True)
    finally:
        lock_path.unlink(missing_ok=True)

    return total_delivered
