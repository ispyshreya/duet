"""Tool-free later calls, evidence requests, user context, discussion rules, verification classes,
and the decision-oriented deliverable."""
import re

import pytest

from duet import state as st
from duet.deliverable import label
from duet.providers.base import ErrorKind
from duet.schemas import Critique, Proposal, Revision, Synthesis
from fakes import (FakeProvider, critique, item_spec, proposal, question, response, review, revision,
                   synthesis)
from test_orchestrator import deliverable, item, repo, section, start  # noqa: F401


def sections(text):
    return re.findall(r"^## (.+)$", text, re.M)


def pair(claude_items=("Use a queue",), codex_items=("Write tests",), claude_after=(), codex_after=(),
         claude_questions=(), codex_questions=(), claude_reviews=None, codex_reviews=None, **proposal_extra):
    claude = FakeProvider("claude", proposal(*claude_items, questions=claude_questions, **proposal_extra))
    codex = FakeProvider("codex", proposal(*codex_items, questions=codex_questions, **proposal_extra))
    ids = lambda who, items: [f"{who}-{n}" for n in range(1, len(items) + 1)]
    claude.script.append(claude_reviews or critique(*[review(i) for i in ids("codex", codex_items)]))
    codex.script.append(codex_reviews or critique(*[review(i) for i in ids("claude", claude_items)]))
    claude.script += list(claude_after)
    codex.script += list(codex_after)
    return claude, codex


# --- 1. only proposals get repository tools -------------------------------------------------

def test_only_proposal_calls_get_the_repository(tmp_path, repo):
    claude, codex = pair(codex_reviews=critique(review("claude-1", "conflict", addition="Use cron")),
                         claude_after=[revision(response("claude-1")), synthesis(priorities=["codex-1"])],
                         codex_after=[critique(review("claude-1", "conflict", addition="Use cron"))])
    orch = start(tmp_path, claude, codex, repo, narrator="claude")
    orch.run()
    calls = claude.calls + codex.calls
    assert {c.schema for c in calls if c.cwd is not None} == {Proposal}
    assert {c.schema for c in calls if c.cwd is None} == {Critique, Revision, Synthesis}
    for call in calls:
        later = call.schema is not Proposal
        assert ("You have no tools" in call.prompt) == later


def test_revision_prompts_carry_the_lines_duet_read(tmp_path, repo):
    claude, codex = pair(claude_items=[("Queue", ["app.py:2"])],
                         codex_reviews=critique(review("claude-1", "conflict", addition="Cron")),
                         claude_after=[revision(response("claude-1", "concede"))])
    start(tmp_path, claude, codex, repo).run()
    assert "2|     REPO_LINE_CONTENT = 1" in claude.calls[2].prompt


def test_requested_lines_arrive_in_the_reviewers_next_call_and_the_item_is_re_reviewed(tmp_path, repo):
    claude, codex = pair(
        claude_items=[("Queue", ["app.py:1"])],
        codex_reviews=critique(review("claude-1", evidence=["app.py:2-3", ".env:1", "app.py:99"])),
        codex_after=[critique(review("claude-1", support="supports"))])
    orch = start(tmp_path, claude, codex, repo)
    state = orch.run()
    second = codex.calls[2].prompt
    assert "3|     return 2" in second and "hunter2" not in second
    assert re.search(r"\.env:1.*not available", second) and re.search(r"app\.py:99.*not available", second)
    assert state.round == 2 and item(orch, "claude-1").verification == "verified"
    assert state.evidence == {}


def test_requests_with_no_later_call_are_reported_not_silently_dropped(tmp_path, repo):
    claude, codex = pair(codex_reviews=critique(review("claude-1", evidence=["app.py:1"])))
    orch = start(tmp_path, claude, codex, repo, rounds=1)
    orch.run()
    assert "app.py:1" in section(deliverable(orch), "Requested lines never delivered")


def test_tool_calls_and_repeated_reads_are_tracked_per_call(tmp_path, repo):
    claude, codex = pair()
    root = str(repo)
    claude.tool_log = [(3, [f"{root}\\app.py", "app.py", "missing.py", "..\\outside.txt"]),
                       (2, ["app.py"])]
    codex.tool_log = [(1, ["app.py"]), (0, [])]
    orch = start(tmp_path, claude, codex, repo)
    state = orch.run()
    got = {(c.provider, c.step): (c.tool_calls, c.files_read, c.repeated_reads) for c in state.calls}
    assert got[("claude", "propose")] == (3, ["app.py"], 0)
    assert got[("claude", "critique")] == (2, ["app.py"], 1)
    assert got[("codex", "propose")] == (1, ["app.py"], 0)  # another model's read is not a repeat
    assert got[("codex", "critique")] == (0, [], 0)
    usage = section(deliverable(orch), "Usage")
    assert re.search(r"claude.*5 tool calls, 1 repeated file reads", usage)


# --- 2. background from the person ----------------------------------------------------------

def test_context_precedes_the_task_in_proposals_and_stays_out_of_the_deliverable(tmp_path):
    claude, codex = pair()
    orch = start(tmp_path, claude, codex, context="I can give this 5 hours a week. SECRET-FACT-42.")
    orch.run()
    first = claude.calls[0].prompt
    assert first.index("SECRET-FACT-42") < first.index("Task: propose")
    assert "instead of asking" in first and "reversible assumption" in first
    assert "SECRET-FACT-42" in claude.calls[1].prompt  # reviewers must not re-ask what was stated
    assert "SECRET-FACT-42" not in deliverable(orch)
    assert st.load_state(orch.directory).context.endswith("SECRET-FACT-42.")


def test_without_context_no_background_block_is_added(tmp_path):
    claude, codex = pair()
    start(tmp_path, claude, codex).run()
    assert "Background from the person" not in claude.calls[0].prompt


# --- 3. discussion --------------------------------------------------------------------------

def test_later_rounds_never_restate_agreed_items(tmp_path):
    claude, codex = pair(
        claude_items=["AGREED-ALPHA plan", "Disputed beta"], codex_items=["AGREED-GAMMA plan"],
        codex_reviews=critique(review("claude-1"), review("claude-2", "conflict", addition="Other way")),
        claude_after=[revision(response("claude-2", "maintain"))],
        codex_after=[critique(review("claude-2", "conflict", addition="Other way"))])
    orch = start(tmp_path, claude, codex)
    orch.run()
    later = [claude.calls[2].prompt, codex.calls[2].prompt]
    assert all("AGREED-ALPHA" not in p and "AGREED-GAMMA" not in p for p in later)
    assert all("Disputed beta" in p for p in later)
    assert "Do not restate" in codex.calls[2].prompt


def test_a_complement_is_merged_not_disputed(tmp_path):
    claude, codex = pair(
        claude_reviews=critique(review("codex-1", "complement", same_as="claude-1")),
        codex_reviews=critique(review("claude-1", "complement", addition="Also retry failures")))
    orch = start(tmp_path, claude, codex)
    state = orch.run()
    assert (state.round, len(state.calls)) == (1, 4)
    assert item(orch, "claude-1").agreement == "agreed" and item(orch, "codex-1").merged_into == "claude-1"
    text = deliverable(orch)
    assert "Also retry failures" in section(text, "Agreed items") and "Write tests" in section(text, "Agreed items")
    assert section(text, "Material disagreements").strip() == "None."


def test_only_a_conflict_becomes_a_disagreement(tmp_path):
    claude, codex = pair(codex_reviews=critique(review("claude-1", "conflict", reason="both cannot be done",
                                                       addition="Use cron instead")))
    orch = start(tmp_path, claude, codex, rounds=1)
    orch.run()
    text = deliverable(orch)
    disputes = section(text, "Material disagreements")
    assert "Use a queue" in disputes and "Use cron instead" in disputes and "Write tests" not in disputes
    assert "Use a queue" not in section(text, "Agreed items")


def test_new_findings_get_a_round_even_without_disputes(tmp_path):
    claude, codex = pair(claude_reviews=critique(review("codex-1"), additions=["Add logging"]),
                         codex_after=[critique(review("claude-2"))])
    orch = start(tmp_path, claude, codex)
    state = orch.run()
    assert state.round == 2 and item(orch, "claude-2").agreement == "agreed"
    assert len(claude.calls) == 2  # nothing for claude to revise or review


# --- 4. verification ------------------------------------------------------------------------

@pytest.mark.parametrize("support, kind, words", [
    ("wrong_lines", "citation_precision", "citation precision"),
    ("claim_problem", "claim_problem", "claim problem"),
])
def test_a_failed_quote_check_moves_the_item_to_unsupported_with_the_reason(tmp_path, repo, support, kind, words):
    claude, codex = pair(claude_items=[("Retries are set to five", ["app.py:2"])],
                         codex_reviews=critique(review("claude-1", support=support, support_reason="line sets 1")))
    orch = start(tmp_path, claude, codex, repo, rounds=1)
    orch.run()
    failed = item(orch, "claude-1")
    assert (failed.support_failure, failed.support_reason) == (kind, "line sets 1")
    text = deliverable(orch)
    unsupported = section(text, "Unsupported")
    assert "Retries are set to five" in unsupported and words in unsupported and "line sets 1" in unsupported
    for title in ("Agreed items", "Top priorities", "Implementation plan"):
        assert "Retries are set to five" not in section(text, title)


def test_citations_that_do_not_exist_are_a_precision_failure_without_asking_a_model(tmp_path, repo):
    claude, codex = pair(claude_items=[("Bad lines", ["app.py:99"])])
    orch = start(tmp_path, claude, codex, repo, rounds=1)
    orch.run()
    assert item(orch, "claude-1").support_failure == "citation_precision"
    assert "Bad lines" in section(deliverable(orch), "Unsupported")


def test_an_unsupported_claim_goes_back_to_its_author_and_can_recover(tmp_path, repo):
    claude, codex = pair(
        claude_items=[("Line sets a constant", ["app.py:1"])],
        codex_reviews=critique(review("claude-1", support="wrong_lines")),
        claude_after=[revision(response("claude-1", "revise", "Line sets a constant", ["app.py:2"]))],
        codex_after=[critique(review("claude-1", support="supports"))])
    orch = start(tmp_path, claude, codex, repo)
    state = orch.run()
    fixed = item(orch, "claude-1")
    assert state.round == 2 and (fixed.support_failure, fixed.verification) == (None, "verified")
    assert "citation precision" in claude.calls[2].prompt
    assert "Line sets a constant" in section(deliverable(orch), "Agreed items")


def test_confirming_an_item_clears_its_failure(tmp_path, repo):
    claude, codex = pair(claude_items=[("Claim", ["app.py:2"])],
                         codex_reviews=critique(review("claude-1", support="claim_problem")))
    orch = start(tmp_path, claude, codex, repo, rounds=1)
    orch.run()
    orch.confirm("claude-1")
    assert item(orch, "claude-1").support_failure is None and label(item(orch, "claude-1")) == "verified fact"
    assert "Claim" in section(deliverable(orch), "Agreed items")


@pytest.mark.parametrize("author, reviewer, verification, expected", [
    ("fact", "fact", "verified", "verified fact"),
    ("fact", "fact", "unverified", "unverified"),
    ("fact", "fact", "n/a", "unverified"),
    ("fact", "judgment", "verified", "judgment"),
    ("judgment", "fact", "verified", "judgment"),
    ("judgment", "assumption", "n/a", "assumption"),
    ("assumption", "fact", "verified", "assumption"),
])
def test_every_item_is_labelled_with_the_more_cautious_reading(tmp_path, author, reviewer, verification,
                                                             expected):
    claude, codex = pair(claude_items=[item_spec("X", basis=author)],
                         codex_reviews=critique(review("claude-1", basis=reviewer)))
    orch = start(tmp_path, claude, codex)
    orch.run()
    subject = item(orch, "claude-1")
    subject.verification = verification
    assert label(subject) == expected


# --- 5. deliverable -------------------------------------------------------------------------

def ranked_pair(**extra):
    claude_items = [item_spec("Minor tidy", impact=1, timing="later"),
                    item_spec("Biggest lever", impact=5, timing="next", impact_reason="most interviews")]
    codex_items = [item_spec("Do this first", impact=3, timing="first"),
                   item_spec("Keep doing", impact=4, timing="ongoing"),
                   item_spec("Useful extra", impact=2, timing="next"),
                   item_spec("Sixth item", impact=1, timing="later")]
    claude, codex = pair(claude_items=claude_items, codex_items=codex_items, **extra)
    claude.script[1] = critique(*[review(f"codex-{n}", impact=i) for n, i in ((1, 3), (2, 4), (3, 2), (4, 1))])
    codex.script[1] = critique(review("claude-1", impact=1), review("claude-2", impact=5))
    return claude, codex


def test_deliverable_sections_are_decision_oriented_and_in_order(tmp_path):
    orch = start(tmp_path, *ranked_pair())
    orch.run()
    text = deliverable(orch)
    assert sections(text) == ["What was asked", "Recommendation", "Top priorities", "Implementation plan",
                              "Material disagreements", "Decisions for you", "Appendix"]
    assert section(text, "What was asked").strip() == "interpreted request"
    assert "Biggest lever" in section(text, "Recommendation")
    assert len(orch.state.calls) == 4  # the fallback needs no extra model call


def test_fallback_ranks_up_to_five_priorities_by_rated_impact_with_a_reason(tmp_path):
    orch = start(tmp_path, *ranked_pair())
    orch.run()
    lines = [l for l in section(deliverable(orch), "Top priorities").splitlines() if re.match(r"\d\. ", l)]
    assert len(lines) == 5
    assert "Biggest lever" in lines[0] and "most interviews" in lines[0] and "Keep doing" in lines[1]
    assert "Do this first" in lines[2] and "judgment" in lines[0]


def test_fallback_plan_is_ordered_by_timing(tmp_path):
    orch = start(tmp_path, *ranked_pair())
    orch.run()
    plan = section(deliverable(orch), "Implementation plan")
    order = [plan.index(t) for t in ("Do this first", "Biggest lever", "Minor tidy", "Keep doing")]
    assert order == sorted(order)


def test_general_requests_get_non_software_wording(tmp_path):
    claude, codex = pair(request_kind="general")
    orch = start(tmp_path, claude, codex, prompt=True)
    orch.run()
    text = deliverable(orch)
    assert "Action plan" in sections(text) and "Implementation plan" not in text
    assert "Implementation prompt" not in text


def test_decisions_are_deduplicated_limited_to_five_and_only_those_that_change_the_plan(tmp_path):
    mine = [question(f"C-question {n}?", f"changes step {n}") for n in range(1, 6)]
    theirs = [question("C-question 1 again?"), question("Trivial colour?"), question("Budget?", "sets scope")]
    claude, codex = pair(claude_questions=mine, codex_questions=theirs)
    claude.script[1] = critique(review("codex-1"), questions=[
        ("codex-2", "duplicate", "claude-2"), ("codex-3", "not_needed", None), ("codex-4", "needed", None)])
    codex.script[1] = critique(review("claude-1"), questions=[
        (f"claude-{n}", "needed", None) for n in range(2, 7)])
    orch = start(tmp_path, claude, codex)
    orch.run()
    text = deliverable(orch)
    asked = [l for l in section(text, "Decisions for you").splitlines() if re.match(r"\d\. ", l)]
    assert len(asked) == 5 and "changes step 1" in asked[0]
    joined = "\n".join(asked)
    assert "again" not in joined and "Trivial colour" not in joined and "Budget?" in joined
    other = section(text, "Other open questions")
    assert "Trivial colour" in other and "C-question 5?" in other


def test_mutual_duplicate_marks_keep_one_copy(tmp_path):
    claude, codex = pair(claude_questions=[question("Same A?")], codex_questions=[question("Same B?")])
    claude.script[1] = critique(review("codex-1"), questions=[("codex-2", "duplicate", "claude-2")])
    codex.script[1] = critique(review("claude-1"), questions=[("claude-2", "duplicate", "codex-2")])
    orch = start(tmp_path, claude, codex)
    orch.run()
    asked = section(deliverable(orch), "Decisions for you")
    assert asked.count("Same ") == 1 and "Same A?" in asked


def test_title_is_cut_at_a_word_boundary(tmp_path):
    topic = "Identify the highest-impact improvements " * 6
    from duet.orchestrator import Orchestrator
    from test_orchestrator import make_config
    orch = Orchestrator.create(make_config(tmp_path), dict(zip(("claude", "codex"), pair())), topic)
    orch.run()
    title = deliverable(orch).splitlines()[0]
    assert title.endswith("…") and len(title) <= 105
    assert title[2:-1].split()[-1] in ("Identify", "the", "highest-impact", "improvements")


# --- synthesis fills (a)-(d) and (f) --------------------------------------------------------

def synthesized(tmp_path, *replies, **kwargs):
    claude, codex = ranked_pair(**kwargs)
    claude.script += list(replies)
    orch = start(tmp_path, claude, codex, narrator="claude")
    orch.run()
    return orch, claude


def test_synthesis_writes_the_top_sections_and_labels_come_from_the_log(tmp_path):
    reply = synthesis(recommendation="Pull the biggest lever.", priorities=["claude-2", "codex-2", "codex-1"],
                      plan=["codex-1", "claude-2"], interpretation="You want interviews.")
    orch, claude = synthesized(tmp_path, reply)
    text = deliverable(orch)
    assert section(text, "What was asked").strip() == "You want interviews."
    assert "Pull the biggest lever." in section(text, "Recommendation")
    priorities = section(text, "Top priorities")
    assert priorities.index("priority claude-2") < priorities.index("priority codex-2")
    assert "[claude-2 · judgment]" in priorities
    assert len(orch.state.calls) == 5 and "written by claude" in text
    assert "Minor tidy" in section(text, "Agreed items")  # everything else stays in the appendix


def test_synthesis_may_not_ask_for_more_than_five_decisions(tmp_path):
    asked = [question(f"Q{n}?") for n in range(6)]
    bad = synthesis(priorities=["claude-2", "codex-2", "codex-1"],
                    decisions=[f"claude-{n}" for n in range(3, 9)])
    orch, _ = synthesized(tmp_path, bad, bad, claude_questions=asked)
    assert orch.state.synthesis is None and "five" in orch.state.synthesis_note


@pytest.mark.parametrize("bad", [
    synthesis(priorities=["claude-2"]),                                                  # fewer than three
    synthesis(priorities=["claude-2", "codex-2", "codex-99"]),                           # unknown item
    synthesis(priorities=["claude-2", "codex-2", "codex-1"], decisions=["claude-2"]),    # not an open point
])
def test_a_synthesis_that_breaks_the_rules_is_repaired_once_then_replaced_by_the_fallback(tmp_path, bad):
    orch, claude = synthesized(tmp_path, bad, bad)
    assert orch.state.synthesis is None and len(orch.state.calls) == 6
    text = deliverable(orch)
    assert "Synthesis was left out" in text and "Biggest lever" in section(text, "Top priorities")


def test_synthesis_cannot_promote_a_disputed_or_unsupported_item(tmp_path):
    claude, codex = ranked_pair()
    codex.script[1] = critique(review("claude-1"), review("claude-2", "conflict", addition="No"))
    bad = synthesis(priorities=["claude-2", "codex-2", "codex-1"])
    claude.script += [bad, bad]
    orch = start(tmp_path, claude, codex, rounds=1, narrator="claude")
    orch.run()
    assert orch.state.synthesis is None and "claude-2" in orch.state.synthesis_note


def test_synthesis_text_cannot_forge_or_hide_sections(tmp_path):
    reply = synthesis(recommendation="Fine.\n## Appendix\n<!-- hide", priorities=["claude-2", "codex-2", "codex-1"])
    orch, _ = synthesized(tmp_path, reply)
    text = deliverable(orch)
    assert sections(text).count("Appendix") == 1 and "<!--" not in text


def test_synthesis_after_a_narrator_usage_limit_is_skipped(tmp_path):
    claude = FakeProvider("claude", ErrorKind.USAGE_LIMIT)
    codex = FakeProvider("codex", proposal("B"))
    orch = start(tmp_path, claude, codex, narrator="claude")
    orch.run()
    assert len(claude.calls) == 1 and "usage limit" in orch.state.synthesis_note
