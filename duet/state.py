"""Session state: a compact decision log, persisted atomically. Never holds repo file contents."""
from __future__ import annotations

import os
import tempfile
import time
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from duet.schemas import Basis, Synthesis, Timing

STATE_FILE = "state.json"
TRANSCRIPT_FILE = "transcript.md"
Step = Literal["propose", "critique", "revise", "review", "done"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Objection(_Model):
    by: str
    reason: str
    alternative: str | None = None


class Refinement(_Model):
    by: str
    text: str


class Item(_Model):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)  # fields dropped later must not strand old sessions

    id: str
    text: str
    # The specified fields.
    agreement: Literal["agreed", "disputed", "needs_user"] = "disputed"
    citation_check: Literal["valid", "invalid", "none"] = "none"
    verification: Literal["verified", "unverified", "n/a"] = "n/a"
    citations: list[str] = Field(default_factory=list)
    source_model: str | None = None
    # Bookkeeping. `agreement` only means something once `reviewed` is true.
    author: str
    kind: Literal["decision", "question"] = "decision"
    reviewed: bool = False
    withdrawn: bool = False
    objections: list[Objection] = Field(default_factory=list)  # material, mutually exclusive positions
    refinements: list[Refinement] = Field(default_factory=list)  # complementary detail
    rebuttal: str | None = None
    same_as: str | None = None
    merged_into: str | None = None
    verified_by: str | None = None
    round_added: int = 1
    # What kind of claim it is, and how much it matters.
    basis: Basis = "judgment"
    impact: int | None = None
    reviewer_impact: int | None = None
    impact_reason: str | None = None
    timing: Timing = "next"
    # A failed quote check: the cited lines are wrong, or the claim itself is.
    support_failure: Literal["citation_precision", "claim_problem"] | None = None
    support_reason: str | None = None
    # Questions only.
    changes_plan: str | None = None
    not_needed: bool = False


class CallRecord(_Model):
    provider: str  # claude or codex
    agent: str | None = None  # the agent's name; None in sessions saved before agents existed
    effort: str | None = None  # as configured; None means the CLI's default
    step: str
    round: int
    is_repair: bool = False
    error_kind: str | None = None
    error_message: str | None = None
    wall_s: float
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    cost_is_estimate: bool = False
    model: str | None = None
    tool_calls: int | None = None
    files_read: list[str] = Field(default_factory=list)  # repository files, names only
    repeated_reads: int | None = None  # of those, already read by an earlier call of the same provider


    @property
    def who(self) -> str:
        return self.agent or self.provider


class Note(_Model):
    """Free prose from an agent. For the person only: never put into another agent's prompt."""
    agent: str
    step: str
    round: int
    text: str


class SessionError(_Model):
    provider: str
    kind: str
    message: str


class SessionState(_Model):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)  # older sessions stay loadable

    id: str
    topic: str
    repo: str | None = None
    context: str | None = None  # background supplied by the person
    created: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    status: Literal["active", "finalized", "error"] = "active"
    step: Step = "propose"
    round: int = 1
    done_providers: list[str] = Field(default_factory=list)  # finished their call in the current step
    pending_review: list[str] = Field(default_factory=list)
    items: list[Item] = Field(default_factory=list)
    summaries: dict[str, str] = Field(default_factory=dict)
    interpretations: dict[str, str] = Field(default_factory=dict)
    request_kinds: dict[str, str] = Field(default_factory=dict)
    evidence: dict[str, list[str]] = Field(default_factory=dict)  # requested lines awaiting a provider's next call
    calls: list[CallRecord] = Field(default_factory=list)
    elapsed_s: float = 0.0
    stop_reason: str | None = None
    last_error: SessionError | None = None
    synthesis: Synthesis | None = None  # optional; the structured log stays authoritative
    synthesis_by: str | None = None
    synthesis_note: str | None = None  # why a requested synthesis is missing
    mode: str = "symmetric"
    agents: dict[str, dict[str, str | None]] = Field(default_factory=dict)  # name -> provider, model, effort, role
    max_rounds: int | None = None
    proposal_version: str | None = None  # what the current critique/review/revision answers must reference
    quiet: dict[str, bool] = Field(default_factory=dict)  # agent -> no_new_objections in the current step
    early_stop: bool = False
    tokens_saved_estimate: int | None = None
    notes: list[Note] = Field(default_factory=list)


def token_totals(calls: list[CallRecord]) -> dict[str, tuple[int | None, bool]]:
    """Per kind: (total of the reported values or None, whether some calls did not report it).

    "input" is uncached input; cached input is counted separately.
    """
    values = {
        "input": [None if c.input_tokens is None else c.input_tokens - (c.cached_input_tokens or 0) for c in calls],
        "cached_input": [c.cached_input_tokens for c in calls],
        "output": [c.output_tokens for c in calls],
    }
    totals = {}
    for kind, reported in values.items():
        known = [v for v in reported if v is not None]
        totals[kind] = (sum(known) if known else None, bool(known) and len(known) < len(reported))
    return totals


def atomic_write(path: Path, text: str) -> None:
    """Temp file in the same directory, then os.replace."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(20):
            try:
                os.replace(name, path)
                return
            except PermissionError:  # Windows: a reader has the target open
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(name)


def save_state(directory: Path, state: SessionState) -> None:
    atomic_write(directory / STATE_FILE, state.model_dump_json(indent=1))


def load_state(directory: Path) -> SessionState:
    return SessionState.model_validate_json((directory / STATE_FILE).read_text(encoding="utf-8"))


def append_transcript(directory: Path, entry: str) -> None:
    path = directory / TRANSCRIPT_FILE
    previous = path.read_text(encoding="utf-8") if path.exists() else ""
    atomic_write(path, f"{previous}{entry.rstrip()}\n\n")
