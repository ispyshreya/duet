"""config.toml: rounds, budgets, timeouts, models, paths."""
from __future__ import annotations

import glob
import os
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


Mode = Literal["symmetric", "propose-critique"]


class SessionConfig(_Section):
    dir: Path
    max_rounds: int = Field(2, ge=1)
    max_items: int = Field(10, ge=1)
    implementation_prompt: bool = False
    mode: Mode = "symmetric"


class ProviderTokenBudget(_Section):
    """Checked after each call. Input counts uncached tokens; cached input is separate."""
    max_input_tokens: int | None = Field(None, gt=0)
    max_cached_input_tokens: int | None = Field(None, gt=0)
    max_output_tokens: int | None = Field(None, gt=0)


class BudgetConfig(_Section):
    max_model_calls: int = Field(ge=1)
    max_elapsed_seconds: float = Field(gt=0)
    max_cost_usd: float | None = Field(None, gt=0)
    max_total_tokens: int | None = Field(None, gt=0)
    claude: ProviderTokenBudget = Field(default_factory=ProviderTokenBudget)
    codex: ProviderTokenBudget = Field(default_factory=ProviderTokenBudget)


class TimeoutConfig(_Section):
    call_seconds: float = Field(gt=0)
    preflight_seconds: float = Field(gt=0)


class ClaudeProvider(_Section):
    path: str


class CodexProvider(_Section):
    path: str
    windows_sandbox: str = "elevated"
    accept_acl_changes: bool = False  # each user opts in; see duet/acl.py


class ProvidersConfig(_Section):
    """Connection settings only: where the CLI is. Models and effort belong to the agents."""
    claude: ClaudeProvider | None = None
    codex: CodexProvider | None = None


# Verified from `claude --help` (--effort) and `codex debug models` (supported_reasoning_levels, set through
# `-c model_reasoning_effort=...`). Codex also lists "ultra", which delegates work to sub-agents; duet disables
# that feature, so it is not accepted.
EFFORTS = {"claude": ("low", "medium", "high", "xhigh", "max"),
           "codex": ("low", "medium", "high", "xhigh", "max")}
Role = Literal["peer", "proposer", "critic"]
_AGENT_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")  # item ids are "<agent>-<number>"


class AgentConfig(_Section):
    provider: Literal["claude", "codex"]
    model: str
    effort: str | None = None  # None: the CLI's own default
    role: Role = "peer"

    @model_validator(mode="after")
    def _effort_is_supported(self):
        if self.effort is not None and self.effort not in EFFORTS[self.provider]:
            raise ValueError(f"effort {self.effort!r} is not supported by {self.provider}; "
                             f"use one of {', '.join(EFFORTS[self.provider])}")
        return self


class CitationConfig(_Section):
    max_quote_lines: int = Field(40, ge=1)


class SynthesisConfig(_Section):
    enabled: bool = False
    agent: str | None = None  # None: the first agent


def _legacy(raw: dict) -> dict:
    """Older files had [claude] and [codex] with the model beside the path, and [synthesis] provider."""
    if "agents" in raw or not ({"claude", "codex"} & raw.keys()):
        return raw
    raw = dict(raw)
    providers, agents = {}, {}
    for name in ("claude", "codex"):
        if name in raw:
            section = dict(raw.pop(name))
            agents[name] = {"provider": name, "model": section.pop("model")}
            providers[name] = section
    raw["providers"], raw["agents"] = providers, agents
    if "provider" in raw.get("synthesis", {}):
        raw["synthesis"] = {**raw["synthesis"], "agent": raw["synthesis"]["provider"]}
        del raw["synthesis"]["provider"]
    return raw


class Config(_Section):
    session: SessionConfig
    budget: BudgetConfig
    timeouts: TimeoutConfig
    providers: ProvidersConfig
    agents: dict[str, AgentConfig]
    citations: CitationConfig = Field(default_factory=CitationConfig)
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)

    @model_validator(mode="before")
    @classmethod
    def _accept_the_old_layout(cls, raw):
        return _legacy(raw) if isinstance(raw, dict) else raw

    @model_validator(mode="after")
    def _agents_are_consistent(self):
        if len(self.agents) != 2:
            raise ValueError(f"exactly 2 agents are required, found {len(self.agents)}")
        for name, agent in self.agents.items():
            if not _AGENT_NAME.match(name):
                raise ValueError(f"agent name {name!r}: use lower-case letters, digits and underscores")
            if getattr(self.providers, agent.provider) is None:
                raise ValueError(f"agent {name!r} uses {agent.provider}, but [providers.{agent.provider}] is missing")
        roles = sorted(a.role for a in self.agents.values())
        if self.session.mode == "symmetric" and roles != ["peer", "peer"]:
            raise ValueError('mode "symmetric" needs both agents to have role "peer"')
        if self.session.mode == "propose-critique" and roles != ["critic", "proposer"]:
            raise ValueError('mode "propose-critique" needs one agent with role "proposer" and one "critic"')
        if self.synthesis.agent is not None and self.synthesis.agent not in self.agents:
            raise ValueError(f"synthesis agent {self.synthesis.agent!r} is not one of the agents")
        return self


def _version_key(path: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path)]


def resolve_executable(pattern: str) -> str:
    """Expand ~ and wildcards, choosing the highest version. VS Code renames the folder on update."""
    expanded = os.path.expanduser(pattern)
    if not glob.has_magic(expanded):
        return expanded
    matches = glob.glob(expanded)
    return max(matches, key=_version_key) if matches else expanded


def load_config(path: Path | str) -> Config:
    path = Path(path).resolve()
    config = Config.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    config.session.dir = (path.parent / config.session.dir.expanduser()).resolve()
    for provider in (config.providers.claude, config.providers.codex):
        if provider is not None:
            provider.path = resolve_executable(provider.path)
    return config
