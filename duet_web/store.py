"""Read-only views of session folders, and the classification of a session's run state from files alone."""
from __future__ import annotations

import re
import time
from pathlib import Path

from duet import deliverable
from duet import state as st
from duet.config import Config
from duet.orchestrator import DELIVERABLE_FILE

from duet_web import files, locking

SESSION_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")

# not_started: no worker has ever run. running / pausing / finalizing: a verified worker is alive.
# paused: stopped after a step at the user's request. stopped: killed immediately. interrupted: the worker
# died without saying why. error: a provider call failed (resume retries it). finalized: done.
RUN_STATES = ("not_started", "running", "pausing", "finalizing", "paused", "stopped", "interrupted", "error",
              "finalized")


class NotFound(Exception):
    pass


def session_dir(sessions: Path, session_id: str) -> Path:
    """The folder of a session, or NotFound. The id is matched against a strict pattern and the result must
    stay inside the sessions folder, so no path an attacker invents can reach another folder."""
    if not SESSION_ID.match(session_id):
        raise NotFound(session_id)
    directory = (sessions / session_id).resolve()
    if directory.parent != sessions.resolve() or not (directory / st.STATE_FILE).is_file():
        raise NotFound(session_id)
    return directory


def read_state(directory: Path) -> st.SessionState:
    last: Exception | None = None
    for attempt in range(5):
        try:
            return st.load_state(directory)
        except PermissionError as exc:  # being replaced at this moment on Windows
            last = exc
            time.sleep(0.03 * (attempt + 1))
    raise last  # type: ignore[misc]


def list_ids(sessions: Path) -> list[str]:
    if not sessions.is_dir():
        return []
    return sorted((p.name for p in sessions.iterdir()
                   if p.is_dir() and SESSION_ID.match(p.name) and (p / st.STATE_FILE).is_file()), reverse=True)


def run_state(directory: Path, state: st.SessionState) -> str:
    if state.status == "finalized":
        return "finalized"
    lock, _ = locking.status(directory, directory.name)
    if lock == "live":
        worker = files.read_json(directory / files.WORKER) or {}
        command = files.control_command(directory)
        if command == "finalize" or worker.get("phase") == "finalizing":
            return "finalizing"
        return "pausing" if command == "pause" else "running"
    worker = files.read_json(directory / files.WORKER)
    if state.status == "error":
        return "error"
    if worker is None:
        return "not_started"
    return {"paused": "paused", "stopped": "stopped", "error": "error"}.get(worker.get("exit_reason"), "interrupted")


def controllable(directory: Path) -> bool:
    """Only sessions created through the web interface carry the configuration a worker needs."""
    return (directory / files.CONFIG).is_file()


def effective_config(directory: Path) -> Config | None:
    raw = files.read_json(directory / files.CONFIG)
    if raw is None:
        return None
    config = Config.model_validate(raw)
    config.session.dir = directory.parent
    return config


def unresolved(state: st.SessionState) -> list[str]:
    return [i.id for i in state.items if deliverable.is_open(i)]


def summary(directory: Path, state: st.SessionState | None = None) -> dict:
    state = state or read_state(directory)
    return {
        "id": state.id, "topic": state.topic, "created": state.created, "status": state.status,
        "run_state": run_state(directory, state), "step": state.step, "round": state.round,
        "max_rounds": state.max_rounds, "mode": state.mode, "stop_reason": state.stop_reason,
        "agents": [{"name": n, **a} for n, a in state.agents.items()],
        "calls": len(state.calls), "elapsed_s": round(state.elapsed_s, 1),
        "unresolved": len(unresolved(state)), "has_deliverable": (directory / DELIVERABLE_FILE).is_file(),
        "controllable": controllable(directory),
    }


def detail(directory: Path) -> dict:
    state = read_state(directory)
    config = effective_config(directory)
    limits = budget = usage = None
    if config is not None:
        from duet.orchestrator import Orchestrator  # the engine formats its own limits
        limits = Orchestrator(config, {n: None for n in config.agents}, directory, state).limits()
        usage = deliverable.usage_lines(state, limits)
        budget = config.budget.model_dump(mode="json")
    worker = files.read_json(directory / files.WORKER) or {}
    data = state.model_dump(mode="json", exclude={"context"})
    for dumped, item in zip(data["items"], state.items):  # the engine's own wording for each item's standing
        dumped["status"], dumped["open"] = deliverable.status_of(item), deliverable.is_open(item)
    return {
        **summary(directory, state),
        "repo": state.repo, "has_context": bool(state.context), "context_chars": len(state.context or ""),
        "early_stop": state.early_stop, "tokens_saved_estimate": state.tokens_saved_estimate,
        "last_error": data["last_error"], "items": data["items"], "summaries": state.summaries,
        "interpretations": state.interpretations, "notes": data["notes"], "call_records": data["calls"],
        "synthesis": data["synthesis"], "unresolved_ids": unresolved(state),
        "limits": limits, "budget": budget, "usage": usage,
        "worker": {k: worker.get(k) for k in ("phase", "step", "round", "waiting_on", "exit_reason", "error",
                                               "updated") if k in worker},
    }


def deliverable_text(directory: Path) -> str:
    try:
        return (directory / DELIVERABLE_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise NotFound("deliverable") from None


def transcript_text(directory: Path) -> str:
    try:
        return (directory / st.TRANSCRIPT_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def fingerprint(directory: Path) -> tuple:
    """Cheap change detector for the SSE stream: modification times and sizes of the files that matter."""
    parts = []
    for name in (st.STATE_FILE, files.WORKER, files.CONTROL, locking.LOCK, DELIVERABLE_FILE):
        try:
            stat = (directory / name).stat()
            parts.append((name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            parts.append((name, None, None))
    return tuple(parts)
