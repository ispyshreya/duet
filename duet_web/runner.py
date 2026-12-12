"""Starting, pausing, stopping, resuming and finalizing workers. Orchestration itself stays in the engine."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from duet import acl
from duet import state as st
from duet.proc import kill_tree

from duet_web import files, locking, store
from duet_web.settings import PROJECT_ROOT, Settings
from duet_web.worker import EXIT_LOCK_HELD, codex_needed

_FLAGS = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if sys.platform == "win32" else 0
WORKER_LOG = "worker.log"


class Refused(Exception):
    """A request the current state does not allow (HTTP 409)."""

    def __init__(self, message: str, code: str = "conflict"):
        super().__init__(message)
        self.code = code


class ConsentRequired(Refused):
    def __init__(self, repo: str | None):
        super().__init__("Codex permission changes need your explicit consent for this repository",
                         "consent_required")
        self.repo = repo


class Runner:
    def __init__(self, settings: Settings, sessions: Path):
        self.settings = settings
        self.sessions = sessions
        self._guard = threading.Lock()  # serialises start/stop decisions inside this backend process

    # --- inspection ---------------------------------------------------------------------------

    def live_worker(self, directory: Path) -> locking.Holder | None:
        state, holder = locking.status(directory, directory.name)
        return holder if state == "live" else None

    def active_count(self) -> int:
        return sum(1 for sid in store.list_ids(self.sessions)
                   if locking.status(self.sessions / sid, sid)[0] == "live")

    # --- starting -----------------------------------------------------------------------------

    def _spawn(self, directory: Path, command: str) -> subprocess.Popen:
        argv = [sys.executable, "-m", "duet_web.worker", directory.name, "--sessions-dir", str(self.sessions),
                "--command", command]
        if self.settings.provider_factory:
            argv += ["--provider-factory", self.settings.provider_factory]
        env = {**os.environ, **self.settings.worker_env}
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT_ROOT), env.get("PYTHONPATH")]))
        log = open(directory / WORKER_LOG, "ab")
        try:
            return subprocess.Popen(argv, cwd=str(PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=log, creationflags=_FLAGS, close_fds=True)
        finally:
            log.close()

    def _check_consent(self, directory: Path, state: st.SessionState, command: str) -> None:
        config = store.effective_config(directory)
        if config is not None and codex_needed(config, command) and acl.is_pending(config, state.repo):
            raise ConsentRequired(state.repo)

    def _launch(self, session_id: str, command: str, allowed: tuple[str, ...]) -> dict:
        directory = store.session_dir(self.sessions, session_id)
        with self._guard:
            state = store.read_state(directory)
            run_state = store.run_state(directory, state)
            if run_state == "finalized":
                raise Refused("the session is finalized")
            if run_state not in allowed:
                raise Refused(f"cannot do this while the session is {run_state}")
            if not store.controllable(directory):
                raise Refused("this session was created outside the web interface and has no stored configuration",
                              "not_controllable")
            self._check_consent(directory, state, command)
            if self.active_count() >= self.settings.max_active_sessions:
                raise Refused(f"the limit of {self.settings.max_active_sessions} active session(s) is reached",
                              "too_many_active")
            files.set_control(directory, command)
            files.update_worker(directory, exit_reason=None, error=None)
            process = self._spawn(directory, command)
            self._await_worker(directory, process)
        return store.summary(directory)

    def _await_worker(self, directory: Path, process: subprocess.Popen) -> None:
        deadline = time.monotonic() + self.settings.worker_start_timeout_s
        while time.monotonic() < deadline:
            if self.live_worker(directory) is not None:
                return
            code = process.poll()
            if code is not None:
                if self.live_worker(directory) is not None:
                    return
                if code == EXIT_LOCK_HELD:
                    raise Refused("another worker already holds this session")
                reason = (files.read_json(directory / files.WORKER) or {}).get("error") or f"exit code {code}"
                if code == 0:
                    return  # a very short run that already finished
                raise Refused(f"the worker did not start: {reason}", "worker_failed")
            time.sleep(0.05)
        raise Refused("the worker did not start in time", "worker_failed")

    def start(self, session_id: str) -> dict:
        return self._launch(session_id, "run", ("not_started",))

    def resume(self, session_id: str) -> dict:
        return self._launch(session_id, "run", ("paused", "stopped", "interrupted", "error"))

    # --- controls -----------------------------------------------------------------------------

    @staticmethod
    def _not_finalized(directory: Path) -> None:
        """A worker may still be writing the deliverable a moment after the state says finalized: leave it."""
        if store.read_state(directory).status == "finalized":
            raise Refused("the session is finalized")

    def pause(self, session_id: str) -> dict:
        """Halt after the current step. Calls in flight finish. Resumable."""
        directory = store.session_dir(self.sessions, session_id)
        with self._guard:
            self._not_finalized(directory)
            if self.live_worker(directory) is None:
                raise Refused("no worker is running for this session")
            if files.control_command(directory) == "finalize":
                raise Refused("the session is already being finalized")
            files.set_control(directory, "pause")
        return store.summary(directory)

    def stop(self, session_id: str) -> dict:
        """Immediate: kill the worker and every process it started. Never finalizes. Resumable."""
        directory = store.session_dir(self.sessions, session_id)
        with self._guard:
            self._not_finalized(directory)
            holder = self.live_worker(directory)
            if holder is None:
                raise Refused("no worker is running for this session")
            survivors = kill_tree(holder.pid)
            deadline = time.monotonic() + 5
            while self.live_worker(directory) is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            if self.live_worker(directory) is not None:
                raise Refused(f"the worker could not be stopped (processes still alive: {survivors})",
                              "stop_failed")
            locking.clear_stale(directory, directory.name)
            files.update_worker(directory, phase="exited", exit_reason="stopped", waiting_on=[])
            files.set_control(directory, "pause")
            st.append_transcript(directory, "## stopped immediately by you; calls in flight were abandoned")
        return store.summary(directory)

    def finalize(self, session_id: str) -> dict:
        """Consolidate from the current state after the current step, then write the deliverable."""
        directory = store.session_dir(self.sessions, session_id)
        self._not_finalized(directory)
        if self.live_worker(directory) is not None:
            with self._guard:
                files.set_control(directory, "finalize")
            return store.summary(directory)
        return self._launch(session_id, "finalize", ("not_started", "paused", "stopped", "interrupted", "error"))

    # --- recovery -----------------------------------------------------------------------------

    def recover(self) -> list[str]:
        """At backend start: clear locks whose worker is gone and record that those sessions were interrupted.
        Never touches a live worker."""
        recovered = []
        for sid in store.list_ids(self.sessions):
            directory = self.sessions / sid
            if not (directory / locking.LOCK).exists():
                continue
            if locking.status(directory, sid)[0] == "stale" and locking.clear_stale(directory, sid):
                if files.exit_reason(directory) is None:
                    files.update_worker(directory, phase="exited", exit_reason="interrupted", waiting_on=[])
                recovered.append(sid)
        return recovered

    def pause_all(self) -> None:
        """At backend shutdown: ask live workers to stop after their current step. Nothing is killed."""
        for sid in store.list_ids(self.sessions):
            directory = self.sessions / sid
            if self.live_worker(directory) is not None:
                files.set_control(directory, "pause")


def worker_processes() -> list[psutil.Process]:  # for tests and diagnostics
    found = []
    for proc in psutil.process_iter(["cmdline"]):
        if locking.WORKER_MODULE in (proc.info["cmdline"] or []):
            found.append(proc)
    return found
