"""Run a CLI with a hard timeout and kill its whole process tree (Windows-safe).

Never uses a shell. Input goes through stdin, which is always closed. Output is drained by
threads, so a leftover grandchild holding a pipe open cannot hang the caller.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import psutil

_FLAGS = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if sys.platform == "win32" else 0
_DRAIN_SECONDS = 3
_STRIP_PREFIXES = ("CLAUDE", "ANTHROPIC_", "OPENAI_", "CODEX_")
_SECRET_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)


@dataclass
class ProcResult:
    returncode: int | None
    stdout: str
    stderr: str
    wall_s: float
    timed_out: bool = False
    launch_error: str | None = None
    survivors: list[int] = field(default_factory=list)


def clean_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for a child CLI: no API credentials (forces subscription auth),
    no secret-looking variables, nothing inherited from a parent agent session."""
    source = os.environ if base is None else base
    return {k: v for k, v in source.items()
            if not k.upper().startswith(_STRIP_PREFIXES) and not _SECRET_NAME.search(k)}


def kill_tree(pid: int) -> list[int]:
    """Kill a process and all its descendants. Returns the PIDs still alive afterwards."""
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return []
    with suppress(psutil.Error):
        root.suspend()  # stop it spawning more children while we enumerate
    procs = []
    with suppress(psutil.Error):
        procs = root.children(recursive=True)
    procs.append(root)
    for p in procs:
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.kill()
    _, alive = psutil.wait_procs(procs, timeout=5)
    return [p.pid for p in alive]


class _Job:
    """Windows job object around the child: kills its descendants even after their parent has
    exited, which a parent-PID walk cannot do. A no-op elsewhere or if assignment fails."""

    def __init__(self, process: subprocess.Popen):
        self._handle = None
        if sys.platform != "win32":
            return
        from ctypes import wintypes
        self._api = api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = wintypes.HANDLE
        api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = api.CreateJobObjectW(None, None)
        if handle and api.AssignProcessToJobObject(handle, int(process._handle)):
            self._handle = handle
        elif handle:
            api.CloseHandle(handle)

    def kill(self) -> None:
        if self._handle:
            self._api.TerminateJobObject(self._handle, 1)

    def close(self) -> None:
        if self._handle:
            self._api.CloseHandle(self._handle)
            self._handle = None


def _drain(stream, buffer: bytearray) -> None:
    with suppress(OSError, ValueError):
        while chunk := stream.read1(65536):
            buffer.extend(chunk)


def _feed(stream, data: bytes) -> None:
    with suppress(OSError, ValueError):
        stream.write(data)
    with suppress(OSError, ValueError):
        stream.close()


def _start(target, *args) -> threading.Thread:
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def _wait(process: subprocess.Popen, timeout: float) -> None:
    process.wait(timeout)


def _join(threads: list[threading.Thread], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return not any(t.is_alive() for t in threads)


def run_process(argv: list[str], *, stdin_text: str = "", cwd: Path | str, timeout: float,
                env: Mapping[str, str]) -> ProcResult:
    started = time.monotonic()
    try:
        process = subprocess.Popen(argv, cwd=str(cwd), env=dict(env), shell=False, creationflags=_FLAGS,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        # Windows reports an over-long command line as "file not found" (WinError 206).
        reason = "command line too long" if getattr(exc, "winerror", None) == 206 else str(exc)
        return ProcResult(None, "", "", time.monotonic() - started, launch_error=f"{reason}: {argv[0]}")

    job = _Job(process)
    out, err = bytearray(), bytearray()
    timed_out, survivors = False, []
    try:
        readers = [_start(_drain, process.stdout, out), _start(_drain, process.stderr, err)]
        _start(_feed, process.stdin, stdin_text.encode("utf-8"))
        try:
            _wait(process, timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            survivors = kill_tree(process.pid)
            job.kill()
            with suppress(subprocess.TimeoutExpired):
                process.wait(5)
        if not _join(readers, _DRAIN_SECONDS):  # something left behind still holds a pipe
            job.kill()
            _join(readers, _DRAIN_SECONDS)
    except BaseException:
        kill_tree(process.pid)
        job.kill()
        raise
    finally:
        job.close()
    return ProcResult(process.returncode, bytes(out).decode("utf-8", "replace"),
                      bytes(err).decode("utf-8", "replace"), time.monotonic() - started,
                      timed_out=timed_out, survivors=survivors)
