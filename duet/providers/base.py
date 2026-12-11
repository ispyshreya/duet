"""The provider contract: run(prompt, schema, cwd, timeout) -> Result."""
from __future__ import annotations

import json
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ValidationError

from duet.proc import ProcResult, run_process


class ErrorKind(StrEnum):
    TIMEOUT = "timeout"
    AUTH = "auth"
    USAGE_LIMIT = "usage_limit"
    MALFORMED = "malformed"
    CONFIG = "config"
    OTHER = "other"


@dataclass
class ProviderError:
    kind: ErrorKind
    message: str


@dataclass
class Metrics:
    """None means the CLI did not report the value. Never substitute zero."""
    wall_s: float
    input_tokens: int | None = None  # total, including cached input
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    cost_is_estimate: bool = False
    model: str | None = None
    raw_usage: dict | None = None
    tool_calls: int | None = None  # commands or tools the model used
    read_paths: list[str] = field(default_factory=list)  # paths those calls named; the caller resolves them


@dataclass
class Result:
    text: str
    parsed: BaseModel | None
    metrics: Metrics
    error: ProviderError | None = None


def failure(kind: ErrorKind, message: str, metrics: Metrics, text: str = "") -> Result:
    return Result(text, None, metrics, ProviderError(kind, message[:500]))


def validated(text: str, schema: type[BaseModel], metrics: Metrics) -> Result:
    try:
        return Result(text, schema.model_validate_json(text, strict=True), metrics)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}" for e in exc.errors()[:8])
        return failure(ErrorKind.MALFORMED, problems, metrics, text)


def json_events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


@contextmanager
def working_directory(cwd: Path | str | None, scratch: Path | None = None) -> Iterator[Path]:
    """The repo if one was given, otherwise a throwaway empty directory."""
    if cwd is not None:
        yield Path(cwd)
    elif scratch is not None:
        empty = scratch / "work"
        empty.mkdir()
        yield empty
    else:
        with tempfile.TemporaryDirectory(prefix="duet-", ignore_cleanup_errors=True) as name:
            yield Path(name)


class Provider(ABC):
    name: str

    def __init__(self, executable: str, model: str | None = None, runner=run_process, effort: str | None = None):
        self.executable = executable
        self.model = model
        self.effort = effort
        self._runner = runner

    @abstractmethod
    def run(self, prompt: str, schema: type[BaseModel], cwd: Path | str | None, timeout: float) -> Result:
        """One CLI invocation. Never raises for CLI failures; see Result.error."""

    @abstractmethod
    def preflight(self, timeout: float) -> ProviderError | None:
        """Check the executable and subscription login without making a model call."""

    @staticmethod
    def _process_error(proc: ProcResult, metrics: Metrics) -> Result | None:
        if proc.launch_error:
            return failure(ErrorKind.CONFIG, f"could not start the CLI: {proc.launch_error}", metrics)
        if proc.timed_out:
            left = f"; processes still running: {proc.survivors}" if proc.survivors else ""
            return failure(ErrorKind.TIMEOUT, f"no answer after {proc.wall_s:.0f}s; process tree killed{left}",
                           metrics)
        return None
