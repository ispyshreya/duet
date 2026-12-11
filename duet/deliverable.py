"""The final markdown, rendered from the decision log.

No model call is needed, so finalizing always works. When a synthesis exists it fills the top
sections; labels, disagreements and the appendix always come from the log.
"""
from __future__ import annotations

from itertools import zip_longest

from duet.state import Item, SessionState, token_totals

MAX_PRIORITIES = 5
MAX_DECISIONS = 5
_TIMING = {"first": 0, "next": 1, "later": 2, "ongoing": 3}
_FAILURES = {
    "citation_precision": "citation precision: the claim may be true, but the cited lines do not show it",
    "claim_problem": "claim problem: the claim is contradicted or unsound",
}


def one_line(text: str) -> str:
    return " ".join(text.split())


def clean(text: str) -> str:
    """Model text on one line, unable to open an HTML comment that would hide what follows."""
    return one_line(text).replace("<", "&lt;")


def shorten(text: str, limit: int) -> str:
    """Cut at a word boundary and say so."""
    text = one_line(text)
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0] if " " in text[:limit + 1] else text[:limit]
    return cut.rstrip(" ,;:.-") + "…"


def headline(text: str, limit: int = 200) -> str:
    first = one_line(text).split(". ")[0]
    return clean(shorten(first, limit))


def na(value, fmt: str = "{}") -> str:
    return "n/a" if value is None else fmt.format(value)


# --- what an item is ------------------------------------------------------------------------

def label(item: Item) -> str:
    if item.verified_by == "user":
        return "verified fact"
    if item.basis in ("assumption", "judgment"):
        return item.basis
    return "verified fact" if item.verification == "verified" else "unverified"


def _live(item: Item) -> bool:
    return not item.withdrawn and not item.merged_into


def eligible(item: Item) -> bool:
    """May be recommended: accepted by both and not failed a quote check, or confirmed by the person."""
    if item.kind != "decision" or not _live(item):
        return False
    return item.verified_by == "user" or (
        item.reviewed and item.agreement == "agreed" and not item.support_failure)


def is_open(item: Item) -> bool:
    """Waiting on the person: a question, a choice that is theirs, or an unresolved disagreement."""
    if not _live(item) or item.not_needed or item.verified_by == "user":
        return False
    return item.kind == "question" or (item.reviewed and item.agreement in ("needs_user", "disputed"))


def status_of(item: Item) -> str:
    if item.kind == "question":
        status = "open question"
    elif eligible(item):
        status = "eligible"
    elif item.reviewed and item.agreement == "disputed":
        status = "open: disputed"
    elif item.support_failure:
        status = "unsupported"
    elif not item.reviewed:
        status = "not cross-reviewed"
    else:
        status = "open: needs the person's decision"
    if item.kind == "decision":
        status += f"; claim type: {label(item)}"
    return f"{status}; confirmed by the person" if item.verified_by == "user" else status


def _order(item: Item) -> tuple[str, int]:
    return item.author, int(item.id.rsplit("-", 1)[1])


def _impact(item: Item) -> float:
    rated = [v for v in (item.impact, item.reviewer_impact) if v is not None]
    return sum(rated) / len(rated) if rated else 3.0


def _ranked(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda i: (-_impact(i), _TIMING[i.timing], _order(i)))


def _evidence(item: Item) -> str:
    notes = [f"proposed by {item.author}"]
    if item.verification == "verified":
        notes.append(f"verified by {'you' if item.verified_by == 'user' else item.verified_by}")
    if item.citation_check == "invalid":
        notes.append("citation invalid")
    if item.citations:
        notes.append("cites " + ", ".join(clean(c) for c in item.citations))
    return f"_[{item.id} · {label(item)}; {'; '.join(notes)}]_"


def _tags(ids: list[str], items: dict[str, Item]) -> str:
    return "[" + ", ".join(f"{i} · {label(items[i])}" for i in ids if i in items) + "]"


# --- sections -------------------------------------------------------------------------------

def _interpretation(state: SessionState) -> str:
    if state.synthesis:
        return clean(state.synthesis.interpretation)
    for provider in sorted(state.interpretations):
        return clean(state.interpretations[provider])
    return clean(state.topic)


def _priorities(state: SessionState, items: dict[str, Item], eligible_items: list[Item]) -> list[str]:
    if state.synthesis:
        return [f"{n}. **{clean(p.title)}** {_tags(p.item_ids, items)} — {clean(p.reason)}"
                for n, p in enumerate(state.synthesis.priorities[:MAX_PRIORITIES], 1)]
    return [f"{n}. **{headline(i.text)}** {_tags([i.id], items)} — {clean(i.impact_reason or 'no reason given')}"
            for n, i in enumerate(_ranked(eligible_items)[:MAX_PRIORITIES], 1)]


def _plan(state: SessionState, items: dict[str, Item], eligible_items: list[Item]) -> list[str]:
    if state.synthesis and state.synthesis.plan:
        return [f"{n}. {clean(s.when)}: {clean(s.action)} {_tags(s.item_ids, items)}"
                for n, s in enumerate(state.synthesis.plan, 1)]
    ordered = sorted(eligible_items, key=lambda i: (_TIMING[i.timing], -_impact(i), _order(i)))
    return [f"{n}. {i.timing.capitalize()}: {headline(i.text)} {_tags([i.id], items)}"
            for n, i in enumerate(ordered, 1)]


def _disagreements(disputed: list[Item]) -> list[str]:
    lines: list[str] = []
    for item in disputed:
        lines += [f"### {item.id}", f"- {item.author}: {clean(item.text)} {_evidence(item)}"]
        for objection in item.objections:
            lines.append(f"- {objection.by} disagrees: {clean(objection.reason)}")
            if objection.alternative:
                lines.append(f"- Alternative from {objection.by}: {clean(objection.alternative)}")
        if item.rebuttal:
            lines.append(f"- {item.author} replies: {clean(item.rebuttal)}")
        if item.support_failure:
            lines.append(f"- Quote check failed ({_FAILURES[item.support_failure]})")
    return lines


def _decision_candidates(everything: list[Item]) -> list[Item]:
    """The person's choices and the questions that change the plan, taking turns between the planners."""
    wanted = [i for i in everything if is_open(i) and (i.kind == "question" or i.agreement == "needs_user")]
    by_author = [sorted([i for i in wanted if i.author == a], key=lambda i: (i.kind == "question", _order(i)))
                 for a in sorted({i.author for i in wanted})]
    return [i for turn in zip_longest(*by_author) for i in turn if i is not None]


def _decision_line(item: Item) -> str:
    if item.kind == "question":
        return f"{clean(item.text)} — why it matters: {clean(item.changes_plan or 'not stated')} [{item.id}]"
    reason = item.objections[-1].reason if item.objections else "needs your preference"
    return f"Decide: {headline(item.text)} — why it matters: {clean(reason)} [{item.id}]"


def _agreed(items: list[Item], everything: list[Item]) -> list[str]:
    lines = []
    for item in items:
        lines.append(f"- {clean(item.text)} {_evidence(item)}")
        lines += [f"  - Added by {r.by}: {clean(r.text)}" for r in item.refinements]
        for other in everything:
            if other.merged_into == item.id:
                lines.append(f"  - Also proposed: {clean(other.text)} {_evidence(other)}")
                lines += [f"  - Added by {r.by}: {clean(r.text)}" for r in other.refinements]
    return lines


def _unsupported(items: list[Item]) -> list[str]:
    lines = []
    for item in items:
        lines.append(f"- {clean(item.text)} {_evidence(item)}")
        lines.append(f"  - {_FAILURES[item.support_failure]}. Reason: {clean(item.support_reason or 'not given')}")
    return lines


def _total(values: list) -> tuple[float | None, str]:
    known = [v for v in values if v is not None]
    return (sum(known) if known else None), (" (partial)" if known and len(known) < len(values) else "")


def limits_line(limits: list[str]) -> str:
    if not limits:
        return "- token and cost limits: none set (they are post-call: checked after a call, so it can overshoot)"
    return ("- token and cost limits are post-call (checked after a call, which can overshoot; further calls are "
            "then blocked): " + ", ".join(limits))


def _rounds_line(state: SessionState) -> str:
    text = (f"- mode {state.mode}; rounds run {state.round} of at most {na(state.max_rounds)}; early stop "
            f"{'fired' if state.early_stop else 'did not fire'}")
    if state.early_stop:
        text += (f" (estimated {na(state.tokens_saved_estimate)} tokens saved: an estimate from this session's "
                 "average later call)")
    return text


def usage_lines(state: SessionState, limits: list[str]) -> list[str]:
    lines = []
    for agent in sorted({c.who for c in state.calls}):
        calls = [c for c in state.calls if c.who == agent]
        configured = state.agents.get(agent, {})
        model = configured.get("model") or next((c.model for c in calls if c.model), None)
        effort = configured.get("effort") or next((c.effort for c in calls if c.effort), None) or "default"
        provider = f"{calls[0].provider}, model {na(model)}, effort {effort}"
        tokens = {kind: f"{na(value)}{' (partial)' if partial else ''}"
                  for kind, (value, partial) in token_totals(calls).items()}
        cost, partial_cost = _total([c.cost_usd for c in calls])
        estimate = " (estimate)" if any(c.cost_is_estimate for c in calls) else ""
        tools, partial_tools = _total([c.tool_calls for c in calls])
        repeated, partial_repeated = _total([c.repeated_reads for c in calls])
        lines.append(f"- {agent} ({provider}): {len(calls)} calls, {sum(c.wall_s for c in calls):.1f}s, tokens: input "
                     f"{tokens['input']} (uncached), cached input {tokens['cached_input']}, output "
                     f"{tokens['output']}, cost {na(cost, '${:.4f}')}{estimate if cost is not None else ''}"
                     f"{partial_cost}, {na(tools)} tool calls{partial_tools}, {na(repeated)} repeated file reads"
                     f"{partial_repeated}")
    lines.append(f"- engine time: {state.elapsed_s:.1f}s")
    lines.append(_rounds_line(state))
    return lines + [limits_line(limits)]


def _call_table(state: SessionState) -> list[str]:
    if not state.calls:
        return []
    rows = ["", "| Round | Step | Agent | Provider | Model | Effort | Seconds | Input | Output | Tool calls | Files read | Repeated |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    rows += [f"| {c.round} | {c.step}{' (repair)' if c.is_repair else ''} | {c.who} | {c.provider} | {na(c.model)} | "
             f"{c.effort or 'default'} | {c.wall_s:.1f} | "
             f"{na(c.input_tokens)} | {na(c.output_tokens)} | {na(c.tool_calls)} | {len(c.files_read)} | "
             f"{na(c.repeated_reads)} |" for c in state.calls]
    return rows


def _implementation_prompt(agreed: list[Item], undecided: list[Item]) -> list[str]:
    lines = ["Review before use: AI models wrote this text, possibly influenced by repository content.", "",
             "```text", "Implement the following plan.", "", "Agreed decisions:"]
    lines += [f"{n}. {clean(i.text)}" for n, i in enumerate(agreed, 1)] or ["(none)"]
    lines += ["", "Do not decide these on your own; ask me first:"]
    lines += [f"- {clean(i.text)}" for i in undecided] or ["(none)"]
    return lines + ["```"]


def render(state: SessionState, implementation_prompt: bool = False, limits: list[str] | None = None) -> str:
    everything = sorted(state.items, key=_order)
    items = {i.id: i for i in everything}
    decisions = [i for i in everything if i.kind == "decision" and _live(i)]
    agreed = [i for i in decisions if eligible(i)]
    disputed = [i for i in decisions if i.reviewed and i.agreement == "disputed" and i.verified_by != "user"]
    unsupported = [i for i in decisions if i.support_failure]
    unreviewed = [i for i in decisions if not i.reviewed and not i.support_failure and i not in agreed]
    withdrawn = [i for i in everything if i.withdrawn]
    candidates = _decision_candidates(everything)
    kinds = set(state.request_kinds.values())
    software = kinds == {"software"}

    if state.synthesis:
        asked = [f"{n}. {clean(d.question)} — why it matters: {clean(d.effect)} [{', '.join(d.item_ids)}]"
                 for n, d in enumerate(state.synthesis.decisions[:MAX_DECISIONS], 1)]
        shown = {i for d in state.synthesis.decisions for i in d.item_ids}
        recommendation = clean(state.synthesis.recommendation)
        source = (f"_The interpretation, recommendation, priorities, plan and decisions were written by "
                  f"{state.synthesis_by} from the decision log; the rest is generated from the log._")
    else:
        asked = [f"{n}. {_decision_line(i)}" for n, i in enumerate(candidates[:MAX_DECISIONS], 1)]
        shown = {i.id for i in candidates[:MAX_DECISIONS]}
        recommendation = (f"Start with the top priority: {headline(_ranked(agreed)[0].text)}." if agreed
                          else "Nothing is both agreed and supported yet.")
        recommendation += (f" Open below: {len(disputed)} material disagreement(s) and {len(asked)} "
                           "decision(s) for you.")
        source = "_Generated from the decision log without a synthesis call._"
        if state.synthesis_note:
            source += f" Synthesis was left out: {clean(state.synthesis_note)}."

    out = [f"# {shorten(state.topic, 100)}", "",
           f"Session {state.id} · {state.status} ({state.stop_reason or 'in progress'}) · round {state.round}"
           f" · repository: {state.repo or 'none'}", "", source]

    def section(title: str, lines: list[str], level: str = "##") -> None:
        out.extend(["", f"{level} {title}", *(lines or ["None."])])

    section("What was asked", [_interpretation(state)])
    section("Recommendation", [recommendation])
    section("Top priorities", _priorities(state, items, agreed))
    section("Implementation plan" if software else "Action plan", _plan(state, items, agreed))
    section("Material disagreements", _disagreements(disputed))
    section("Decisions for you", asked)

    out.extend(["", "## Appendix"])
    section("Agreed items", _agreed(agreed, everything), "###")
    section("Unsupported", _unsupported(unsupported), "###")
    section("Not cross-reviewed", [f"- {clean(i.text)} {_evidence(i)}" for i in unreviewed], "###")
    others = [i for i in everything if i.id not in shown and not i.withdrawn
              and (i.kind == "question" or (is_open(i) and i.agreement == "needs_user"))]
    section("Other open questions", [
        f"- {clean(i.text)} [{i.id}]"
        + (f" (same as {i.merged_into})" if i.merged_into else "")
        + (" (judged not to change the plan)" if i.not_needed else "") for i in others], "###")
    if withdrawn:
        section("Withdrawn", [f"- {clean(i.text)} _[{i.id}]_ — {clean(i.rebuttal or '')}" for i in withdrawn], "###")
    if state.evidence:
        section("Requested lines never delivered", [
            f"- {provider}: {', '.join(clean(r) for r in requests)}"
            for provider, requests in sorted(state.evidence.items())], "###")
    if state.notes:
        section("Agent notes (for you only; never shown to the other agent)", [
            f"- {n.agent}, round {n.round} {n.step}: {clean(n.text)}" for n in state.notes], "###")
    if state.summaries:
        section("Planner summaries", [f"- {p}: {clean(s)}" for p, s in sorted(state.summaries.items())], "###")
    section("Request", [clean(state.topic)], "###")
    section("Usage", usage_lines(state, limits or []) + _call_table(state), "###")
    if implementation_prompt and software:
        undecided = {i.id: i for i in [*disputed, *candidates, *unreviewed, *unsupported]}
        section("Implementation prompt for Claude Code",
                _implementation_prompt(agreed, list(undecided.values())), "###")
    return "\n".join(out) + "\n"
