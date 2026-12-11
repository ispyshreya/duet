"""Test doubles for the process boundary. Event shapes copy what the real CLIs emitted in Phase 1."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

from duet.proc import ProcResult
from duet.providers.base import ErrorKind, Metrics, ProviderError, Result
from duet.schemas import (Accept, Critique, Decision, Object, PlanStep, Priority, Proposal, ProposedItem,
                          Question, QuestionReview, Replace, Response, Review, Revision, Synthesis)


class FakeRunner:
    """Stands in for run_process: records the call and returns a canned process result."""

    def __init__(self, stdout="", stderr="", returncode=0, last_message=None, **extra):
        self.reply = dict(stdout=stdout, stderr=stderr, returncode=returncode, **extra)
        self.last_message = last_message
        self.calls = []

    def __call__(self, argv, *, stdin_text="", cwd, timeout, env):
        call = dict(argv=argv, stdin=stdin_text, cwd=Path(cwd), timeout=timeout, env=dict(env),
                    cwd_listing=sorted(p.name for p in Path(cwd).iterdir()))
        if "--output-schema" in argv:
            call["schema"] = json.loads(Path(argv[argv.index("--output-schema") + 1]).read_text(encoding="utf-8"))
        if self.last_message is not None:
            Path(argv[argv.index("-o") + 1]).write_text(self.last_message, encoding="utf-8")
        self.calls.append(call)
        return ProcResult(wall_s=1.5, **self.reply)


def lines(*events):
    return "".join(json.dumps(e) + "\n" for e in events)


def claude_init(tools=("Glob", "Grep", "Read", "StructuredOutput"), mcp=(), key_source="none", mode="dontAsk"):
    return {"type": "system", "subtype": "init", "tools": list(tools), "mcp_servers": list(mcp),
            "apiKeySource": key_source, "permissionMode": mode, "model": "claude-test-model"}


def claude_result(structured=None, **over):
    event = {"type": "result", "subtype": "success", "is_error": False, "api_error_status": None,
             "result": json.dumps(structured) if structured is not None else "plain text",
             "usage": {"input_tokens": 4, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
                       "output_tokens": 50, "output_tokens_details": {"thinking_tokens": 7}},
             "total_cost_usd": 0.0123, "modelUsage": {"claude-test-model": {"outputTokens": 50}},
             "terminal_reason": "completed"}
    if structured is not None:
        event["structured_output"] = structured
    event.update(over)
    return event


def claude_failure(message, **over):
    """A failed run as observed: subtype stays "success", is_error is true, usage is all zeros."""
    zero = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    return claude_result(is_error=True, result=message, usage=zero, total_cost_usd=0, modelUsage={},
                         terminal_reason="api_error", **over)


def codex_ok(answer, extra_items=()):
    items = [{"type": "item.completed", "item": i} for i in extra_items]
    return lines(
        {"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "Looking now."}},
        *items,
        {"type": "item.completed", "item": {"id": "item_9", "type": "agent_message", "text": answer}},
        {"type": "turn.completed", "usage": {"input_tokens": 500, "cached_input_tokens": 300,
                                             "output_tokens": 40, "reasoning_output_tokens": 10}})


def codex_failed(message):
    return lines({"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
                 {"type": "error", "message": message},
                 {"type": "turn.failed", "error": {"message": message}})


# --- provider-level fake for orchestrator tests ---------------------------------------------

def item_spec(text, citations=(), basis="judgment", impact=3, impact_reason="it matters", timing="next"):
    return ProposedItem(text=text, citations=list(citations), basis=basis, impact=impact,
                        impact_reason=impact_reason, timing=timing)


def question(text, changes_plan="changes the plan"):
    return Question(question=text, changes_plan=changes_plan)


def _items(items):
    """Each item is a ProposedItem, a text, or (text, [citations])."""
    return [i if isinstance(i, ProposedItem)
            else item_spec(i, basis="fact") if isinstance(i, str)
            else item_spec(i[0], i[1], basis="fact") for i in items]


def proposal(*items, questions=(), request_kind="software"):
    return Proposal(interpretation="interpreted request", request_kind=request_kind, summary="summary",
                    items=_items(items),
                    questions=[q if isinstance(q, Question) else question(q) for q in questions])


def review(item_id, stance="agree", reason="because", addition=None, support="not_applicable", same_as=None,
           basis="fact", impact=3, evidence=(), support_reason=None):
    return Review(item_id=item_id, stance=stance, reason=reason, addition=addition, quote_support=support,
                  support_reason=support_reason, basis=basis, impact=impact, same_as=same_as,
                  evidence_requests=list(evidence))


AUTO = "AUTO"  # the fake reads the version out of the prompt, as a well-behaved model would


def _entry(r: Review):
    common = dict(item_id=r.item_id, quote_support=r.quote_support, support_reason=r.support_reason,
                  basis=r.basis, impact=r.impact, evidence_requests=r.evidence_requests)
    if r.stance in ("agree", "complement"):
        return "accept", Accept(**common, addition=r.addition if r.stance == "complement" else None,
                                same_as=r.same_as)
    if r.stance == "conflict" and r.addition:
        return "replace", Replace(**common, text=r.addition, reason=r.reason)
    return "object", Object(**common, reason=r.reason, needs_user=r.stance == "needs_user")


def critique(*reviews, additions=(), questions=(), quiet=False, version=AUTO, note="", asks=(), evidence=()):
    """reviews: review(...) values. questions: (question_id, verdict, same_as). asks: questions for the person."""
    entries = [_entry(r) for r in reviews]
    pick = lambda kind: [e for k, e in entries if k == kind]  # noqa: E731
    return Critique(proposal_version=version, accept=pick("accept"), object=pick("object"),
                    replace=pick("replace"), new=_items(additions), evidence_requests=list(evidence),
                    user_questions=[q if isinstance(q, Question) else question(q) for q in asks],
                    question_reviews=[QuestionReview(question_id=q, verdict=v, same_as=s) for q, v, s in questions],
                    no_new_objections=quiet, note=note)


def response(item_id, action="maintain", text=None, citations=(), reason="my reason", evidence=()):
    return Response(item_id=item_id, action=action, text=text, citations=list(citations), reason=reason,
                    evidence_requests=list(evidence))


def revision(*responses, version=AUTO):
    return Revision(proposal_version=version, responses=list(responses))


def synthesis(priorities=(), plan=(), decisions=(), recommendation="rec", interpretation="synth interpretation"):
    return Synthesis(
        interpretation=interpretation, recommendation=recommendation,
        priorities=[Priority(item_ids=[i], title=f"priority {i}", reason=f"reason {i}") for i in priorities],
        plan=[PlanStep(when="week 1", action=f"step {i}", item_ids=[i]) for i in plan],
        decisions=[Decision(question=f"decide {i}?", effect="changes the plan", item_ids=[i]) for i in decisions])


class FakeProvider:
    """Answers from a script, in order. An entry may be a model, an ErrorKind, or an exception."""

    def __init__(self, name, *script, preflight_error=None, on_call=None, usage=None):
        self.usage = usage or dict(input_tokens=100, output_tokens=10)
        self.name = name
        self.script = list(script)
        self.calls = []
        self.tool_log = []  # per call: (tool calls, paths read)
        self.preflight_error = preflight_error
        self.preflights = 0
        self.on_call = on_call

    def preflight(self, timeout):
        self.preflights += 1
        return self.preflight_error

    def run(self, prompt, schema, cwd, timeout):
        self.calls.append(SimpleNamespace(prompt=prompt, schema=schema, cwd=cwd, timeout=timeout))
        if self.on_call:
            self.on_call(self)
        assert self.script, f"{self.name} was called more often than scripted ({schema.__name__})"
        reply = self.script.pop(0)
        if getattr(reply, "proposal_version", None) == AUTO:
            found = re.search(r"proposal_version: (v\d+-[0-9a-f]+)\.", prompt)
            reply = reply.model_copy(update={"proposal_version": found.group(1) if found else "missing"})
        cost = 0.01 if self.name == "claude" else None
        tools, paths = self.tool_log.pop(0) if self.tool_log else (0, [])
        metrics = Metrics(wall_s=1.0, **self.usage, cost_usd=cost, cost_is_estimate=cost is not None,
                          model=f"{self.name}-model", tool_calls=tools, read_paths=paths)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, ErrorKind):
            return Result("bad output", None, metrics, ProviderError(reply, f"{reply} happened"))
        assert isinstance(reply, schema), f"{self.name} scripted {type(reply).__name__}, asked {schema.__name__}"
        return Result(reply.model_dump_json(), reply, metrics)
