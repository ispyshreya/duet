"""The small JSON files the backend and the worker exchange through the session folder."""
from __future__ import annotations

import json
import time
from contextlib import suppress
from pathlib import Path

from duet.state import atomic_write

WORKER = "worker.json"   # written by the worker (and by the backend after it kills one)
CONTROL = "control.json"  # written by the backend: run | pause | finalize
CONFIG = "config.json"   # the effective configuration of the session, written once at creation


def read_json(path: Path) -> dict | None:
    for attempt in range(5):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else None
        except FileNotFoundError:
            return None
        except PermissionError:  # Windows: being replaced at this moment
            time.sleep(0.02 * (attempt + 1))
        except (OSError, ValueError):
            return None
    return None


def write_json(path: Path, value: dict) -> None:
    atomic_write(path, json.dumps(value, indent=1))


def update_worker(directory: Path, **fields) -> dict:
    current = read_json(directory / WORKER) or {}
    current.update(fields, updated=time.time())
    write_json(directory / WORKER, current)
    return current


def set_control(directory: Path, command: str) -> None:
    write_json(directory / CONTROL, {"command": command, "at": time.time()})


def control_command(directory: Path) -> str:
    return (read_json(directory / CONTROL) or {}).get("command", "run")


def exit_reason(directory: Path) -> str | None:
    return (read_json(directory / WORKER) or {}).get("exit_reason")


def forget(path: Path) -> None:
    with suppress(OSError):
        path.unlink()
