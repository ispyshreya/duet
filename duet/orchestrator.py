"""The planning flow: proposals -> mutual critique -> further rounds on open points -> deliverable.

Only proposals explore the repository. Later calls work from the decision log and lines duet reads
from disk. The flow advances one step at a time and saves after every call, so it can be paused
between steps, resumed from disk, or finalized from whatever state exists.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from duet import acl, deliverable, prompts, schemas
from duet import state as st
from duet.citations import CitationCheck, check_citations
from duet.config import Config
from duet.providers.base import ErrorKind, Metrics, Provider, Result, failure

DELIVERABLE_FILE = "deliverable.md"
_SENSITIVE_HOME_DIRS = (".claude", ".codex", ".ssh", ".aws", ".azure", ".gnupg")
_MAX_ADDITIONS = 5
_CAUTION = {"fact": 0, "judgment": 1, "assumption": 2}


@dataclass
class _Plan:
    provider: str
    schema: type[BaseModel]
    prompt: str
    targets: dict = field(default_factory=dict)  # item id -> the lines duet showed for it (reviews only)
    check: Callable[[BaseModel], str | None] | None = None  # extra rule; a problem counts as malformed
    label: str | None = None  # step name to record, when it is not the session's current step
    use_repo: bool = False
    delivered: list[str] = field(default_factory=list)  # requested lines included in this prompt


@dataclass
class _Ticket:
    refused: str | None = None  # budget limit that blocks the call
    timeout: float = 0.0
    capped_by_budget: bool = False


@dataclass
class _Outcome:
    plan: _Plan
    result: Result
    budget: str | None = None


def check_repo(repo: Path | str | None, sessions: Path) -> str | None:
    if repo is None:
        return None
    root = Path(repo).expanduser().resolve()
    home = Path.home().resolve()
    if not root.is_dir():
        raise ValueError(f"repository is not a directory: {root}")
    if home.is_relative_to(root) or any(root.is_relative_to(home / d) for d in _SENSITIVE_HOME_DIRS):
        raise ValueError(f"refusing a repository that contains credentials: {root}")
    if sessions.resolve().is_relative_to(root):
        raise ValueError("the sessions folder is inside the repository; duet never writes into a target repo")
    return str(root)


class Orchestrator:
    def __init__(self, config: Config, providers: dict[str, Provider], directory: Path, state: st.SessionState,
                 clock=time.monotonic):
        self.names = list(config.agents)  # the agents, in configured order
        if set(providers) != set(self.names):
            raise ValueError(f"providers must be exactly the configured agents {self.names}")
        self.config = config
        self.providers = providers
        self.directory = directory
        self.state = state
        self._clock = clock
        self._lock = threading.RLock()
        self._reserved = 0
        self._step_started: float | None = None
        self._elapsed_before = 0.0
        self._preflighted = False

    @classmethod
    def create(cls, config: Config, providers: dict[str, Provider], topic: str, repo: Path | str | None = None,
               context: str | None = None, clock=time.monotonic) -> Orchestrator:
        repo = check_repo(repo, config.session.dir)
        session_id = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        directory = config.session.dir / session_id
        state = st.SessionState(
            id=session_id, topic=topic, repo=repo, context=(context or "").strip() or None,
            mode=config.session.mode, max_rounds=config.session.max_rounds,
            agents={name: {"provider": a.provider, "model": a.model, "effort": a.effort, "role": a.role}
                    for name, a in config.agents.items()})
        orchestrator = cls(config, providers, directory, state, clock)
        directory.mkdir(parents=True)
        st.save_state(directory, state)
        return orchestrator

    @classmethod
    def load(cls, config: Config, providers: dict[str, Provider], session_id: str,
             clock=time.monotonic) -> Orchestrator:
        directory = config.session.dir / session_id
        return cls(config, providers, directory, st.load_state(directory), clock)

    def limits(self) -> list[str]:
        """The configured usage limits, all enforced after the call that reaches them."""
        budget = self.config.budget
        found = [f"{name} {value}" for name, value in (("max_cost_usd", budget.max_cost_usd),
                                                       ("max_total_tokens", budget.max_total_tokens))
                 if value is not None]
        for provider in dict.fromkeys(a.provider for a in self.config.agents.values()):
            found += [f"{provider} {name} {value}"
                      for name, value in getattr(budget, provider).model_dump().items() if value is not None]
        return found

    # --- public controls ----------------------------------------------------------------------

    def run(self) -> st.SessionState:
        while self.state.status != "finalized":
            if self.step().status == "error":
                break
        return self.state

    def step(self) -> st.SessionState:
        """Execute one step. A session in error state retries only the calls that did not succeed."""
        if self.state.status == "finalized":
            return self.state
        self.state.status, self.state.last_error = "active", None
        self._step_started, self._elapsed_before = self._clock(), self.state.elapsed_s
        try:
            if self._preflight():
                self._execute(self._plan())
        finally:
            self._tick()
            self._step_started = None
            st.save_state(self.directory, self.state)
        return self.state

    def finalize(self, reason: str = "requested") -> Path:
        if self.state.status == "finalized":
            return self._write_deliverable()
        if self.config.synthesis.enabled:
            self._synthesize(reason)  # optional; the deterministic deliverable follows either way
        with self._lock:
            self._tick()
            self.state.status, self.state.stop_reason, self.state.last_error = "finalized", reason, None
            st.save_state(self.directory, self.state)
            st.append_transcript(self.directory, f"## finalized: {reason}")
            return self._write_deliverable()

    def confirm(self, item_id: str) -> None:
        """The user vouches for an item."""
        with self._lock:
            item = self._item(item_id)
            item.verification, item.verified_by = "verified", "user"
            item.support_failure = item.support_reason = None
            st.save_state(self.directory, self.state)
            st.append_transcript(self.directory, f"## you confirmed {item_id}")
            if self.state.status == "finalized":
                self._write_deliverable()

    # --- budget -------------------------------------------------------------------------------

    def _tick(self) -> None:
        if self._step_started is not None:
            self.state.elapsed_s = self._elapsed_before + self._clock() - self._step_started

    def _reserve(self, agent: str) -> _Ticket:
        """Claim one model call, or say which budget forbids it.

        Call and elapsed-time budgets apply before a call. Cost and token budgets are post-call:
        they only see finished calls, so the call that reaches a limit is allowed to complete.
        """
        budget = self.config.budget
        with self._lock:
            calls = self.state.calls  # read under the lock: workers replace this list as calls finish
            self._tick()
            remaining = budget.max_elapsed_seconds - self.state.elapsed_s
            if len(calls) + self._reserved >= budget.max_model_calls:
                return _Ticket("max_model_calls")
            if remaining <= 0:
                return _Ticket("max_elapsed_seconds")
            # Cost and tokens can only count what the CLIs reported.
            if budget.max_cost_usd is not None and sum(c.cost_usd or 0 for c in calls) >= budget.max_cost_usd:
                return _Ticket("max_cost_usd (post-call limit)")
            tokens = sum((c.input_tokens or 0) + (c.output_tokens or 0) for c in calls)
            if budget.max_total_tokens is not None and tokens >= budget.max_total_tokens:
                return _Ticket("max_total_tokens (post-call limit)")
            provider = self.config.agents[agent].provider  # token limits belong to the account, not the agent
            totals = st.token_totals([c for c in calls if c.provider == provider])
            for kind, (used, _) in totals.items():
                limit = getattr(getattr(budget, provider), f"max_{kind}_tokens")
                if limit is not None and used is not None and used >= limit:
                    return _Ticket(f"{provider} max_{kind}_tokens (post-call limit)")
            self._reserved += 1
            limit = self.config.timeouts.call_seconds
            return _Ticket(timeout=min(limit, remaining), capped_by_budget=remaining < limit)

    # --- planning a step ----------------------------------------------------------------------

    def _preflight(self) -> bool:
        if self._preflighted:
            return True
        if refusal := acl.require(self.config, self.state.repo):
            self._fail("codex", ErrorKind.CONFIG, refusal)
            return False
        for name in self.names:
            error = self.providers[name].preflight(self.config.timeouts.preflight_seconds)
            if error:
                self._fail(name, error.kind, error.message)
                return False
        self._preflighted = True
        return True

    def _item(self, item_id: str) -> st.Item:
        for item in self.state.items:
            if item.id == item_id:
                return item
        raise KeyError(item_id)

    def _order(self, item: st.Item) -> tuple[int, int]:
        return self.names.index(item.author), int(item.id.rsplit("-", 1)[1])

    def _role(self, role: str) -> str:
        return next(n for n, a in self.config.agents.items() if a.role == role)

    def active_agents(self) -> list[str]:
        """Who is expected to make a call in the current step (an agent with nothing to review may be skipped)."""
        return [n for n in self._active(self.state.step) if n not in self.state.done_providers]

    def _active(self, step: str) -> list[str]:
        """Who makes a call in this step. Symmetric: both. Propose-critique: the proposer proposes and
        revises, the critic only reviews."""
        if self.config.session.mode == "symmetric":
            return self.names
        return [self._role("critic" if step in ("critique", "review") else "proposer")]

    def _version(self) -> str:
        """The label answers must cite: the round, plus a hash of the fields a decision rests on."""
        material = [(i.id, i.text, i.citations, i.agreement, i.reviewed, bool(i.support_failure))
                    for i in sorted(self._live(), key=self._order)]
        digest = hashlib.sha256(json.dumps(material, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
        return f"v{self.state.round}-{digest}"

    def _live(self, kind: str = "decision") -> list[st.Item]:
        return [i for i in self.state.items if i.kind == kind and not i.withdrawn and not i.merged_into]

    def _to_review(self, reviewer: str) -> list[st.Item]:
        return [i for i in self._live()
                if i.author != reviewer and (not i.reviewed or i.id in self.state.pending_review)]

    def _to_revise(self) -> list[st.Item]:
        """Open points for the author: a material conflict, or a failed quote check."""
        return [i for i in self._live() if i.reviewed and
                ((i.agreement == "disputed" and i.objections) or i.support_failure)]

    def _check(self, citations: Iterable[str]) -> CitationCheck:
        return check_citations(list(citations), self.state.repo, self.config.citations.max_quote_lines)

    def _fetch(self, requests: list[str]) -> str:
        """Read requested lines from disk, with the same confinement as citations."""
        blocks = []
        for request in requests:
            found = self._check([request])
            blocks.append(found.quotes or f"[{deliverable.one_line(request)[:200]}] not available: it does not "
                                          "exist in the repository, is outside it, or is a protected file")
        return "\n".join(blocks)

    def _plan(self) -> list[_Plan]:
        state, plans = self.state, []
        has_repo = state.repo is not None
        first_round = state.step == "critique" and state.round == 1
        if state.step != "propose":
            state.proposal_version = state.proposal_version or self._version()
        version = state.proposal_version or ""
        for name in self._active(state.step):
            if name in state.done_providers:
                continue
            other = next(p for p in self.names if p != name)
            wanted = list(state.evidence.get(name, []))
            if state.step == "propose":
                prompt = prompts.proposal(state.topic, has_repo, self.config.session.max_items, state.context)
                plans.append(_Plan(name, schemas.Proposal, prompt, use_repo=True))
            elif state.step in ("critique", "review"):
                items = self._to_review(name)
                questions = [q for q in self._live("question") if q.author == other] if first_round else []
                if not items and not questions:
                    continue
                shown, read = [], {}
                for item in items:
                    checked = self._check(item.citations)
                    item.citation_check = checked.status
                    if checked.status == "invalid" and item.verification == "verified" and item.verified_by != "user":
                        item.verification, item.verified_by = "unverified", None
                    shown.append((item, checked.quotes))
                    read[item.id] = checked
                own = [i for i in self._live() if i.author == name]
                own_questions = [q for q in self._live("question") if q.author == name]
                prompt = prompts.critique(state.topic, has_repo, other, shown, own, questions, own_questions,
                                          first_round, state.context, self._fetch(wanted), version,
                                          self._may_add(name))
                plans.append(_Plan(name, schemas.Critique, prompt, read,
                                   check=self._critique_rules(version, set(read)), delivered=wanted))
            elif state.step == "revise":
                if items := [i for i in self._to_revise() if i.author == name]:
                    shown = [(i, self._check(i.citations).quotes) for i in items]
                    prompt = prompts.revision(state.topic, has_repo, shown, state.context, self._fetch(wanted),
                                              version)
                    plans.append(_Plan(name, schemas.Revision, prompt, dict.fromkeys(i.id for i in items),
                                       check=self._revision_rules(version, {i.id for i in items}),
                                       delivered=wanted))
        return plans

    def _may_add(self, agent: str) -> bool:
        return self.config.agents[agent].role != "critic"

    @staticmethod
    def _unknown_ids(cited: Iterable[str], valid: set[str]) -> str | None:
        """An explicit complaint, sent back through the bounded repair, when an answer cites a decision
        that was not put in front of it: a typo, an invented id, or the agent's own item."""
        bad = list(dict.fromkeys(i for i in cited if i not in valid))
        if not bad:
            return None
        allowed = ", ".join(sorted(valid)) or "none"
        return f"unknown decision id(s) {', '.join(map(repr, bad))}; the decisions you may cite are: {allowed}"

    @classmethod
    def _critique_rules(cls, version: str, valid: set[str]) -> Callable[[BaseModel], str | None]:
        def rules(answer: schemas.Critique) -> str | None:
            problems = []
            if answer.proposal_version != version:
                problems.append(f"proposal_version must be {version!r}, not {answer.proposal_version!r}")
            if unknown := cls._unknown_ids((e.item_id for e in (*answer.accept, *answer.object, *answer.replace)),
                                           valid):
                problems.append(unknown)
            if (words := len(answer.note.split())) > prompts.NOTE_WORDS:
                problems.append(f"note has {words} words; at most {prompts.NOTE_WORDS}")
            if answer.no_new_objections:
                entries = [*answer.accept, *answer.object, *answer.replace]
                raised = (answer.object or answer.replace or answer.new or answer.user_questions
                          or answer.evidence_requests or any(e.evidence_requests for e in entries)
                          or any(e.quote_support in ("wrong_lines", "claim_problem") for e in entries))
                if raised:
                    problems.append("no_new_objections is true, but the reply raises an objection, replacement, "
                                    "new item, question, evidence request or failed quote check")
            return "; ".join(problems) or None
        return rules

    @classmethod
    def _revision_rules(cls, version: str, valid: set[str]) -> Callable[[BaseModel], str | None]:
        def rules(answer: schemas.Revision) -> str | None:
            if answer.proposal_version != version:
                return f"proposal_version must be {version!r}, not {answer.proposal_version!r}"
            return cls._unknown_ids((r.item_id for r in answer.responses), valid)
        return rules

    # --- executing a step ---------------------------------------------------------------------

    def _execute(self, plans: list[_Plan]) -> None:
        refused, admitted = None, []
        for plan in plans:  # reserve in a fixed order before anything starts
            ticket = self._reserve(plan.provider)
            if ticket.refused:
                refused = refused or ticket.refused
            else:
                admitted.append((plan, ticket))
        outcomes: list[_Outcome] = []
        if admitted:
            with ThreadPoolExecutor(max_workers=len(admitted)) as pool:
                futures = [pool.submit(self._call, plan, ticket) for plan, ticket in admitted]
                for future in as_completed(futures):
                    outcome = future.result()
                    outcomes.append(outcome)
                    if outcome.result.error is None:
                        with self._lock:
                            self._apply(outcome)
                            self.state.done_providers = [*self.state.done_providers, outcome.plan.provider]
                            self._tick()
                            st.save_state(self.directory, self.state)
        self._conclude(outcomes, refused)

    def _call(self, plan: _Plan, ticket: _Ticket) -> _Outcome:
        """Runs in a worker thread: one call, plus one repair if the output was malformed."""
        prompt, is_repair = plan.prompt, False
        while True:
            cwd = Path(self.state.repo) if self.state.repo and plan.use_repo else None
            try:
                result = self.providers[plan.provider].run(prompt, plan.schema, cwd, ticket.timeout)
            except Exception as exc:  # an adapter bug must not lose the other provider's result
                result = failure(ErrorKind.OTHER, f"adapter failed: {exc!r}", Metrics(wall_s=0.0))
            if plan.check and result.error is None and (problem := plan.check(result.parsed)):
                result = failure(ErrorKind.MALFORMED, problem, result.metrics, result.text)
            self._record(plan, result, is_repair)
            kind = result.error.kind if result.error else None
            if kind == ErrorKind.MALFORMED and not is_repair:
                ticket = self._reserve(plan.provider)
                if ticket.refused:
                    return _Outcome(plan, result, ticket.refused)
                prompt, is_repair = prompts.repair(plan.prompt, result.error.message, result.text), True
                continue
            out_of_time = kind == ErrorKind.TIMEOUT and ticket.capped_by_budget
            return _Outcome(plan, result, "max_elapsed_seconds" if out_of_time else None)

    def _repo_files(self, paths: Iterable[str]) -> list[str]:
        """The repository files among the paths a CLI reported touching. Names only."""
        if self.state.repo is None:
            return []
        root = Path(self.state.repo).resolve()
        found = set()
        for raw in paths:
            if raw.startswith(("\\\\", "//")):
                continue
            try:
                path = (root / raw).resolve()
                if path.is_relative_to(root) and path.is_file():
                    found.add(path.relative_to(root).as_posix())
            except (OSError, ValueError):
                continue
        return sorted(found)

    def _record(self, plan: _Plan, result: Result, is_repair: bool) -> None:
        m, error = result.metrics, result.error
        files = self._repo_files(m.read_paths)
        entry = [f"## round {self.state.round} · {plan.label or self.state.step} · {plan.provider}"
                 f"{' (repair)' if is_repair else ''}",
                 f"{m.wall_s:.1f}s · tokens in {deliverable.na(m.input_tokens)} / out "
                 f"{deliverable.na(m.output_tokens)} · cost {deliverable.na(m.cost_usd, '${:.4f}')} · tool calls "
                 f"{deliverable.na(m.tool_calls)} · model {deliverable.na(m.model)}"]
        if error:
            entry.append(f"error ({error.kind.value}): {deliverable.one_line(error.message)}")
        else:  # the model's structured answer only; prompts (with repo quotes) are never logged
            entry.append(f"```json\n{result.parsed.model_dump_json(indent=1)}\n```")
        with self._lock:
            earlier = {f for c in self.state.calls if c.who == plan.provider for f in c.files_read}
            agent = self.config.agents[plan.provider]
            record = st.CallRecord(
                provider=agent.provider, agent=plan.provider, effort=agent.effort, step=plan.label or self.state.step, round=self.state.round,
                is_repair=is_repair,
                error_kind=error.kind.value if error else None, error_message=error.message if error else None,
                wall_s=m.wall_s, input_tokens=m.input_tokens, cached_input_tokens=m.cached_input_tokens,
                output_tokens=m.output_tokens, reasoning_tokens=m.reasoning_tokens, cost_usd=m.cost_usd,
                cost_is_estimate=m.cost_is_estimate, model=m.model, tool_calls=m.tool_calls, files_read=files,
                repeated_reads=None if m.tool_calls is None else len(earlier & set(files)))
            self.state.calls = [*self.state.calls, record]
            self._reserved -= 1
            self._tick()
            st.save_state(self.directory, self.state)
            st.append_transcript(self.directory, "\n".join(entry))

    def _conclude(self, outcomes: list[_Outcome], refused: str | None) -> None:
        outcomes.sort(key=lambda o: self.names.index(o.plan.provider))
        limited = [o.plan.provider for o in outcomes
                   if o.result.error and o.result.error.kind == ErrorKind.USAGE_LIMIT]
        budget = refused or next((o.budget for o in outcomes if o.budget), None)
        failed = [o for o in outcomes if o.result.error]
        if limited:
            self.finalize(f"usage limit reached: {', '.join(limited)}")
        elif budget:
            self.finalize(f"budget: {budget}")
        elif failed:
            error = failed[0].result.error
            self._fail(failed[0].plan.provider, error.kind, error.message)
        else:
            self._advance()

    def _fail(self, provider: str, kind: ErrorKind, message: str) -> None:
        self.state.status = "error"
        self.state.last_error = st.SessionError(provider=provider, kind=kind.value, message=message)
        st.append_transcript(self.directory,
                             f"## stopped: {provider} {kind.value}: {deliverable.one_line(message)}")

    def _next(self) -> tuple[str, int] | None:
        """The step that would follow, or None when the plan is complete."""
        state = self.state
        unreviewed = any(self._to_review(n) for n in self.names)
        more_rounds = state.round < self.config.session.max_rounds
        if state.step == "revise" and unreviewed:
            return "review", state.round
        if more_rounds and self._to_revise():
            return "revise", state.round + 1
        if more_rounds and unreviewed:
            return "review", state.round + 1
        return None

    def _all_quiet(self) -> bool:
        """Every agent that was asked to critique in this step reported no new objections. An agent with
        nothing left to review makes no call and has nothing to raise."""
        votes = self.state.quiet
        return bool(votes) and all(votes.values())

    def _estimate_saved(self, following: tuple[str, int]) -> int | None:
        """Tokens the skipped steps would probably have used: the average of this session's later calls."""
        later = [(c.input_tokens or 0) - (c.cached_input_tokens or 0) + (c.output_tokens or 0)
                 for c in self.state.calls if c.step != "propose" and c.input_tokens is not None]
        if not later:
            return None
        if following[0] == "revise":
            skipped = 2 * len({i.author for i in self._to_revise()})  # their answers, then the other side's review
        else:
            skipped = sum(1 for n in self._active("review") if self._to_review(n))
        return round(sum(later) / len(later) * skipped)

    def _advance(self) -> None:
        """A further round happens only for open conflicts, failed quote checks, new findings or
        items a reviewer asked to see more lines for. Agreed items are never reopened. If every critic
        reports nothing new, the session stops early; disputes stay disputes."""
        state = self.state
        quiet = False
        state.done_providers = []
        state.proposal_version = None
        if state.step == "propose":
            state.step = "critique"
            return
        if state.step in ("critique", "review"):
            self._merge()
            quiet = self._all_quiet()
        state.quiet = {}
        following = self._next()
        if following is None:
            state.step = "done"
            self.finalize("completed")
        elif quiet:
            state.early_stop, state.tokens_saved_estimate = True, self._estimate_saved(following)
            state.step = "done"
            self.finalize("early stop: every critic reported no new objections")
        else:
            state.step, state.round = following[0], following[1]

    # --- applying answers to the decision log -------------------------------------------------

    def _set_citations(self, item: st.Item, citations: list[str]) -> None:
        item.citations = list(citations)
        checked = self._check(item.citations)
        item.citation_check = checked.status
        item.verification = "unverified" if item.citations else "n/a"
        item.verified_by = item.support_failure = item.support_reason = None
        if item.citations and not checked.quotes:  # no model needed: there is nothing at those lines
            item.support_failure = "citation_precision"
            item.support_reason = "none of the cited lines could be read from the repository"

    def _new_item(self, author: str, model: str | None, text: str, **fields) -> st.Item:
        number = 1 + sum(i.author == author for i in self.state.items)
        item = st.Item(id=f"{author}-{number}", author=author, source_model=model, text=text,
                       round_added=self.state.round, **fields)
        self.state.items = [*self.state.items, item]
        return item

    def _add_proposed(self, author: str, model: str | None, proposed: schemas.ProposedItem) -> None:
        item = self._new_item(author, model, proposed.text, basis=proposed.basis, impact=proposed.impact,
                              impact_reason=proposed.impact_reason, timing=proposed.timing)
        self._set_citations(item, proposed.citations)

    def _request(self, provider: str, requests: list[str]) -> None:
        if not requests or self.state.repo is None:
            return
        queued = list(dict.fromkeys([*self.state.evidence.get(provider, []), *requests]))
        self.state.evidence = {**self.state.evidence, provider: queued[:prompts.MAX_REQUESTS]}

    def _apply(self, outcome: _Outcome) -> None:
        name, answer = outcome.plan.provider, outcome.result.parsed
        model = outcome.result.metrics.model
        if outcome.plan.delivered:
            left = [r for r in self.state.evidence.get(name, []) if r not in outcome.plan.delivered]
            others = {k: v for k, v in self.state.evidence.items() if k != name}
            self.state.evidence = {**others, **({name: left} if left else {})}
        if isinstance(answer, schemas.Proposal):
            self.state.summaries = {**self.state.summaries, name: answer.summary}
            self.state.interpretations = {**self.state.interpretations, name: answer.interpretation}
            self.state.request_kinds = {**self.state.request_kinds, name: answer.request_kind}
            for proposed in answer.items:
                self._add_proposed(name, model, proposed)
            for asked in answer.questions:
                self._new_item(name, model, asked.question, kind="question", agreement="needs_user",
                               reviewed=True, changes_plan=asked.changes_plan)
        elif isinstance(answer, schemas.Critique):
            for review in answer.reviews():
                if review.item_id in outcome.plan.targets:  # ignore unknown ids and self-review
                    self._apply_review(name, review, outcome.plan.targets[review.item_id])
            self._request(name, answer.evidence_requests)
            if answer.note.strip():
                self.state.notes = [*self.state.notes, st.Note(agent=name, step=self.state.step,
                                                               round=self.state.round, text=answer.note.strip())]
            self.state.quiet = {**self.state.quiet, name: answer.no_new_objections}
            if self.state.step == "critique" and self.state.round == 1:
                self._apply_question_reviews(name, answer.question_reviews)
                if self._may_add(name):
                    for added in answer.new[:_MAX_ADDITIONS]:
                        self._add_proposed(name, model, added)
                    for asked in answer.user_questions[:_MAX_ADDITIONS]:
                        self._new_item(name, model, asked.question, kind="question", agreement="needs_user",
                                       reviewed=True, changes_plan=asked.changes_plan)
        elif isinstance(answer, schemas.Revision):
            for response in answer.responses:
                if response.item_id in outcome.plan.targets:
                    self._apply_response(response)

    def _apply_question_reviews(self, reviewer: str, reviews: list[schemas.QuestionReview]) -> None:
        questions = {q.id: q for q in self._live("question")}
        for review in reviews:
            subject = questions.get(review.question_id)
            if subject is None or subject.author == reviewer:
                continue
            if review.verdict == "not_needed":
                subject.not_needed = True
            elif review.verdict == "duplicate":
                twin = questions.get(review.same_as or "")
                if twin is not None and twin.author == reviewer:
                    subject.same_as = twin.id

    def _apply_review(self, reviewer: str, review: schemas.Review, shown: CitationCheck) -> None:
        item = self._item(review.item_id)
        # Read the lines again: a verdict only counts for exactly what duet showed and still finds on disk.
        now = self._check(item.citations)
        judged = bool(shown.quotes) and now.quotes == shown.quotes and now.status == shown.status
        item.citation_check = now.status
        if now.status == "invalid" and item.verification == "verified" and item.verified_by != "user":
            item.verification, item.verified_by = "unverified", None
        item.reviewed = True
        self.state.pending_review = [i for i in self.state.pending_review if i != item.id]
        item.reviewer_impact = review.impact
        item.basis = max(item.basis, review.basis, key=_CAUTION.__getitem__)
        if review.stance in ("agree", "complement"):
            item.agreement = "agreed"
            if review.stance == "complement" and review.addition:
                item.refinements = [*item.refinements, st.Refinement(by=reviewer, text=review.addition)]
        else:
            item.agreement = "disputed" if review.stance == "conflict" else "needs_user"
            item.objections = [*item.objections, st.Objection(
                by=reviewer, reason=review.reason,
                alternative=review.addition if review.stance == "conflict" else None)]
        # Verification needs both: duet found the lines, and the other model says they support the claim.
        if item.verified_by != "user":
            if review.quote_support == "supports" and judged:
                item.support_failure = item.support_reason = None
                if now.status == "valid" and now.complete:
                    item.verification, item.verified_by = "verified", reviewer
            elif review.quote_support in ("wrong_lines", "claim_problem") and judged:
                item.verification, item.verified_by = "unverified", None
                item.support_failure = ("citation_precision" if review.quote_support == "wrong_lines"
                                        else "claim_problem")
                item.support_reason = review.support_reason or review.reason
            elif item.citations and not now.quotes:
                item.support_failure = "citation_precision"
                item.support_reason = "none of the cited lines could be read from the repository"
        own = {i.id for i in self.state.items if i.author == reviewer and i.kind == "decision"}
        if review.stance in ("agree", "complement") and review.same_as in own:
            item.same_as = review.same_as
        if review.evidence_requests and self.state.repo is not None:
            self._request(reviewer, review.evidence_requests)
            self.state.pending_review = [*self.state.pending_review, item.id]  # look again with those lines

    def _apply_response(self, response: schemas.Response) -> None:
        item = self._item(response.item_id)
        item.rebuttal = response.reason
        self._request(item.author, response.evidence_requests)
        if response.action == "concede":
            item.withdrawn = True
            return
        if response.action == "revise" and response.text:
            item.text = response.text
            self._set_citations(item, response.citations)
            item.same_as, item.refinements = None, []
            item.reviewed, item.agreement = False, "disputed"
        self.state.pending_review = [*self.state.pending_review, item.id]

    def _merge(self) -> None:
        """Collapse two entries that say the same or complementary things.

        Decisions merge only when each was accepted by the other side and neither failed a quote
        check. Questions merge when either model marked them as duplicates.
        """
        for item in sorted([*self._live(), *self._live("question")], key=self._order):
            if not item.same_as or item.merged_into:
                continue
            twin = self._item(item.same_as)
            pair = (item, twin)
            if twin.kind != item.kind or any(i.withdrawn or i.merged_into for i in pair):
                continue
            if item.kind == "decision" and not all(
                    i.reviewed and i.agreement == "agreed" and not i.support_failure for i in pair):
                continue
            keep, drop = sorted(pair, key=self._order)
            drop.merged_into = keep.id

    # --- optional synthesis -------------------------------------------------------------------

    def _synthesize(self, reason: str) -> None:
        """One extra call that writes the decision document. Any problem leaves a note, never an error."""
        name = self.config.synthesis.agent or self.names[0]
        entries = [i for i in [*self._live(), *self._live("question")] if not i.not_needed]
        skip = None
        if not entries:
            skip = "there is nothing to summarise"
        elif reason.startswith("usage limit reached") and name in reason:
            skip = f"{name} reached its usage limit"
        elif self.config.agents[name].provider == "codex":
            skip = acl.require(self.config, self.state.repo)
        if skip is None and not self._preflighted:
            error = self.providers[name].preflight(self.config.timeouts.preflight_seconds)
            skip = error.message if error else None
        if skip:
            self.state.synthesis_note = skip
            return

        timing = self._step_started is None  # finalize() called between steps
        if timing:
            self._step_started, self._elapsed_before = self._clock(), self.state.elapsed_s
        try:
            ticket = self._reserve(name)
            if ticket.refused:
                self.state.synthesis_note = f"budget {ticket.refused} does not allow another call"
                return
            eligible = {i.id for i in entries if deliverable.eligible(i)}
            still_open = {i.id for i in entries if deliverable.is_open(i)}
            required = [i.id for i in entries if i.verified_by == "user"]

            def rules(answer: schemas.Synthesis) -> str | None:
                problems = []
                wanted = min(3, len(eligible))
                if not wanted <= len(answer.priorities) <= 5:
                    problems.append(f"give between {wanted} and five priorities")
                for entry in [*answer.priorities, *answer.plan]:
                    if not entry.item_ids or set(entry.item_ids) - eligible:
                        bad = sorted(set(entry.item_ids) - eligible) or "an entry without ids"
                        problems.append(f"priorities and plan steps may only use eligible ids, not {bad}")
                if len(answer.decisions) > 5:
                    problems.append("ask at most five decisions")
                for decision in answer.decisions:
                    if not decision.item_ids or set(decision.item_ids) - still_open:
                        problems.append(f"decisions may only use open ids, not {sorted(decision.item_ids)}")
                used = {i for entry in [*answer.priorities, *answer.plan] for i in entry.item_ids}
                if missing := [i for i in required if i not in used]:
                    problems.append(f"include the confirmed entries {', '.join(missing)}")
                return "; ".join(dict.fromkeys(problems)) or None

            listed = [(i, deliverable.status_of(i)) for i in entries]
            prompt = prompts.synthesis(self.state.topic, listed, required, self.state.context)
            outcome = self._call(_Plan(name, schemas.Synthesis, prompt, check=rules, label="synthesis"), ticket)
            if error := outcome.result.error:
                self.state.synthesis_note = f"{name} {error.kind.value}: {error.message}"
            else:
                self.state.synthesis, self.state.synthesis_by = outcome.result.parsed, name
        finally:
            if timing:
                self._tick()
                self._step_started = None

    def _write_deliverable(self) -> Path:
        path = self.directory / DELIVERABLE_FILE
        st.atomic_write(path, deliverable.render(self.state, self.config.session.implementation_prompt,
                                                 self.limits()))
        return path
