"""Request bodies. Strict: unknown fields are errors, and every free-text field has a bound."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from duet.cli import MAX_CONTEXT_CHARS
from duet.config import AgentConfig, Config

_AGENT_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
# A model name becomes a command-line argument. It may not start with "-" (an option) or hold anything odd.
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]\-]{0,99}$")
MAX_TOPIC_CHARS = 4000
AGENT_NAME_PATTERN = _AGENT_NAME.pattern
MODEL_PATTERN = _MODEL.pattern


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentIn(Strict):
    name: str
    provider: Literal["claude", "codex"]
    model: str
    effort: str | None = None
    role: Literal["peer", "proposer", "critic"] = "peer"

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not _AGENT_NAME.match(value):
            raise ValueError("use lower-case letters, digits and underscores, starting with a letter")
        return value

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        if not _MODEL.match(value):
            raise ValueError("model names use letters, digits and . _ : / [ ] - and cannot start with a dash")
        return value


class BudgetIn(Strict):
    max_model_calls: int | None = Field(None, ge=1, le=200)
    max_elapsed_seconds: float | None = Field(None, gt=0, le=14400)
    max_cost_usd: float | None = Field(None, gt=0, le=1000)
    max_total_tokens: int | None = Field(None, gt=0, le=50_000_000)


class SessionIn(Strict):
    topic: str = Field(min_length=1, max_length=MAX_TOPIC_CHARS)
    repo: str | None = Field(None, max_length=1000)
    context: str | None = Field(None, max_length=MAX_CONTEXT_CHARS)
    mode: Literal["symmetric", "propose-critique"] | None = None
    max_rounds: int | None = Field(None, ge=1, le=6)
    agents: list[AgentIn] | None = Field(None, min_length=2, max_length=2)
    budget: BudgetIn | None = None

    @field_validator("topic")
    @classmethod
    def _topic(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the topic is empty")
        return value.strip()


class ConsentIn(Strict):
    acknowledged: Literal[True]  # the consent must be given explicitly; absence or false is refused


def effective_config(base: Config, request: SessionIn) -> Config:
    """The base configuration with this session's choices applied, validated by the engine's own rules."""
    raw = base.model_dump(mode="json")
    if request.mode:
        raw["session"]["mode"] = request.mode
    if request.max_rounds:
        raw["session"]["max_rounds"] = request.max_rounds
    if request.agents:
        names = [a.name for a in request.agents]
        if len(set(names)) != len(names):
            raise ValueError("the two agents need different names")
        raw["agents"] = {a.name: AgentConfig(provider=a.provider, model=a.model, effort=a.effort,
                                             role=a.role).model_dump() for a in request.agents}
        if raw["synthesis"].get("agent") not in raw["agents"]:
            raw["synthesis"]["agent"] = None
    elif request.mode == "propose-critique" and base.session.mode != "propose-critique":
        raise ValueError("choose the two agents and their roles together with the mode")
    for key, value in (request.budget.model_dump(exclude_none=True) if request.budget else {}).items():
        raw["budget"][key] = value
    if raw["providers"].get("codex"):
        raw["providers"]["codex"]["accept_acl_changes"] = False  # consent is only ever explicit
    return Config.model_validate(raw)
