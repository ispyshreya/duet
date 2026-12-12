"""One worker per session, enforced by a lock file.

Acquisition is atomic (O_CREAT | O_EXCL). A holder is trusted only after its identity is verified: the pid
must exist, its creation time must match the one recorded in the lock, and its command line must be a duet
worker for this session. A pid that was recycled by another program therefore never counts as a worker.
A stale lock is taken over under a short-lived mutex, so two contenders cannot both remove a stale lock and
then one of them delete the other's fresh one.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import psutil

LOCK = "worker.lock"
TAKEOVER = "worker.lock.takeover"
WORKER_MODULE = "duet_web.worker"
_CREATE_TIME_TOLERANCE_S = 1.0
_GRACE_S = 5.0  # a lock file that is empty or unreadable this soon after creation is still being written
_TAKEOVER_STALE_S = 30.0


@dataclass(frozen=True)
class Holder:
    pid: int
    create_time: float
    token: str
    session: str


def _unlink(path: Path) -> None:
    """Remove a file, riding out Windows' "in use" error while another process is reading it."""
    for attempt in range(40):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.025)


def own_identity() -> tuple[int, float]:
    pid = os.getpid()
    return pid, psutil.Process(pid).create_time()


def read_holder(directory: Path) -> Holder | None:
    try:
        raw = json.loads((directory / LOCK).read_text(encoding="utf-8"))
        return Holder(int(raw["pid"]), float(raw["create_time"]), str(raw["token"]), str(raw["session"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_worker(holder: Holder, session_id: str) -> bool:
    """True only for a running process that is verifiably this session's worker."""
    try:
        proc = psutil.Process(holder.pid)
        if abs(proc.create_time() - holder.create_time) > _CREATE_TIME_TOLERANCE_S:
            return False
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except psutil.Error:
        return False
    try:
        cmdline = proc.cmdline()
    except psutil.AccessDenied:
        return holder.session == session_id  # cannot read it; the creation time already matched
    except psutil.Error:
        return False
    return WORKER_MODULE in cmdline and session_id in cmdline and holder.session == session_id


def status(directory: Path, session_id: str) -> tuple[str, Holder | None]:
    """("none" | "live" | "stale", holder). A lock still being written counts as live."""
    path = directory / LOCK
    if not path.exists():
        return "none", None
    holder = read_holder(directory)
    if holder is None:
        with suppress(OSError):
            if time.time() - path.stat().st_mtime < _GRACE_S:
                return "live", None
        return "stale", None
    return ("live" if is_worker(holder, session_id) else "stale"), holder


def _mutex(directory: Path) -> bool:
    path = directory / TAKEOVER
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            with suppress(OSError):  # a crashed contender must not block takeovers for ever
                if time.time() - path.stat().st_mtime > _TAKEOVER_STALE_S:
                    path.unlink()
                    continue
            return False
        except OSError:
            return False
    return False


def _unmutex(directory: Path) -> None:
    with suppress(OSError):
        (directory / TAKEOVER).unlink()


def _create(directory: Path, session_id: str, token: str) -> bool:
    pid, created = own_identity()
    payload = json.dumps({"pid": pid, "create_time": created, "token": token, "session": session_id})
    try:
        fd = os.open(directory / LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(payload)
    return True


def acquire(directory: Path, session_id: str) -> str | None:
    """Take the lock for the current process. Returns the lock's token, or None if a live worker holds it."""
    token = secrets.token_hex(8)
    if _create(directory, session_id, token):
        return token
    for _ in range(50):  # contention is short: a takeover takes milliseconds
        if _mutex(directory):
            try:
                state, _ = status(directory, session_id)
                if state == "live":
                    return None
                _unlink(directory / LOCK)
                if _create(directory, session_id, token):
                    return token
            finally:
                _unmutex(directory)
        else:
            state, _ = status(directory, session_id)
            if state == "live":
                return None
            if _create(directory, session_id, token):
                return token
            time.sleep(0.05)
    return None


def release(directory: Path, token: str) -> None:
    """Remove the lock only if it is still ours."""
    holder = read_holder(directory)
    if holder is not None and holder.token == token:
        with suppress(OSError):
            _unlink(directory / LOCK)


def clear_stale(directory: Path, session_id: str) -> bool:
    """Remove a lock whose holder is gone. True if one was removed. Never touches a live worker's lock."""
    if not _mutex(directory):
        return False
    try:
        state, _ = status(directory, session_id)
        if state != "stale":
            return False
        _unlink(directory / LOCK)
        return True
    finally:
        _unmutex(directory)
