"""Per-agent configuration, the versioned critique protocol, early stop and the two modes."""
import re
import tomllib

import pytest
from pydantic import ValidationError

from duet.config import AgentConfig, Config, load_config
from duet.orchestrator import Orchestrator
from duet.providers.base import ErrorKind
from duet.providers.claude_cli import ClaudeCLI
from duet.providers.codex_cli import CodexCLI
from duet.schemas import Critique, Proposal, Revision
from duet.state import CallRecord, load_state
from fakes import (FakeProvider, FakeRunner, claude_init, claude_result, codex_ok, critique, lines, proposal,
                   response, review, revision)
from test_orchestrator import deliverable, item, make_config, section, start  # noqa: F401
from test_cli import EXAMPLE

BASE = EXAMPLE.read_text(encoding="utf-8")


def config_text(tmp_path, agents: str, session_extra: str = "", synthesis: str = ""):
    """The shipped example with its [agents.*] sections swapped for `agents`."""
    head = BASE[:BASE.index("[agents.claude]")]
    tail = BASE[BASE.index("[synthesis]"):]
    if synthesis:
        tail = tail.replace("[synthesis]\n", f"[synthesis]\n{synthesis}\n", 1)
    text = (head + agents + "\n" + tail).replace('mode = "symmetric"', f'mode = "symmetric"\n{session_extra}')
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


TWO_CLAUDES = '''[agents.left]
provider = "claude"
model = "sonnet"
effort = "high"

[agents.right]
provider = "claude"
model = "haiku"
effort = "low"
'''


# --- step 2: agents in the config -------------------------------------------------------------

def test_example_config_has_two_agents_and_connection_only_providers():
    config = load_config(EXAMPLE)
    assert list(config.agents) == ["claude", "codex"]
    assert {a.provider for a in config.agents.values()} == {"claude", "codex"}
    raw = tomllib.loads(BASE)
    assert set(raw["providers"]["claude"]) == {"path"}
    assert "model" not in raw["providers"]["codex"] and "effort" not in raw["providers"]["codex"]


def test_two_agents_may_share_a_provider(tmp_path):
    config = load_config(config_text(tmp_path, TWO_CLAUDES))
    assert [(n, a.provider, a.model, a.effort) for n, a in config.agents.items()] == [
        ("left", "claude", "sonnet", "high"), ("right", "claude", "haiku", "low")]


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_an_unsupported_effort_fails_validation(provider):
    with pytest.raises(ValidationError, match="not supported"):
        AgentConfig(provider=provider, model="m", effort="ludicrous")
    with pytest.raises(ValidationError, match="not supported"):
        AgentConfig(provider=provider, model="m", effort="ultra")  # delegates to sub-agents, which duet disables
    assert AgentConfig(provider=provider, model="m", effort="high").effort == "high"
    assert AgentConfig(provider=provider, model="m").effort is None


@pytest.mark.parametrize("agents, message", [
    ('[agents.only]\nprovider = "claude"\nmodel = "m"\n', "exactly 2 agents"),
    (TWO_CLAUDES + '\n[agents.third]\nprovider = "claude"\nmodel = "m"\n', "exactly 2 agents"),
    ('[agents.Bad-Name]\nprovider = "claude"\nmodel = "m"\n[agents.ok]\nprovider = "claude"\nmodel = "m"\n',
     "agent name"),
    ('[agents.a]\nprovider = "claude"\nmodel = "m"\nrole = "proposer"\n[agents.b]\nprovider = "claude"\n'
     'model = "m"\n', 'both agents to have role "peer"'),
    ('[agents.a]\nprovider = "claude"\nmodel = "m"\neffort = "warp"\n[agents.b]\nprovider = "claude"\nmodel = "m"\n',
     "not supported"),
])
def test_invalid_agent_sets_are_rejected(tmp_path, agents, message):
    with pytest.raises(ValueError, match=message):
        load_config(config_text(tmp_path, agents))


def test_an_agent_needs_its_providers_connection_settings(tmp_path):
    path = config_text(tmp_path, TWO_CLAUDES)
    path.write_text(path.read_text(encoding="utf-8").replace("[providers.claude]", "[providers.other]"),
                    encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)
    config_only_codex = config_text(
        tmp_path, '[agents.a]\nprovider = "codex"\nmodel = "m"\n[agents.b]\nprovider = "codex"\nmodel = "m"\n')
    assert load_config(config_only_codex).agents["a"].provider == "codex"


def test_the_synthesis_agent_must_exist(tmp_path):
    with pytest.raises(ValueError, match="synthesis agent"):
        load_config(config_text(tmp_path, TWO_CLAUDES, synthesis='agent = "nobody"'))


OLD_LAYOUT = '''[session]
dir = "sessions"
max_rounds = 2

[budget]
max_model_calls = 12
max_elapsed_seconds = 900

[timeouts]
call_seconds = 300
preflight_seconds = 30

[claude]
path = "~/claude.exe"
model = "sonnet"

[codex]
path = "~/codex.exe"
model = "gpt-6.2-sol"
windows_sandbox = "elevated"
accept_acl_changes = true

[synthesis]
enabled = true
provider = "codex"
'''


def test_an_old_config_file_still_loads_as_two_agents(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(OLD_LAYOUT, encoding="utf-8")
    config = load_config(path)
    assert [(n, a.provider, a.model, a.effort, a.role) for n, a in config.agents.items()] == [
        ("claude", "claude", "sonnet", None, "peer"), ("codex", "codex", "gpt-6.2-sol", None, "peer")]
    assert config.providers.codex.accept_acl_changes is True and config.providers.claude.path.endswith("claude.exe")
    assert config.synthesis.agent == "codex" and config.session.mode == "symmetric"


# effort reaches the CLIs through the flags found in their --help (claude) and `codex debug models` (codex)

def test_claude_gets_effort_as_a_flag_only_when_set():
    def argv(effort):
        return ClaudeCLI("claude", "sonnet", effort=effort)._argv(Proposal, ())

    assert argv("high")[argv("high").index("--effort") + 1] == "high"
    assert "--effort" not in argv(None)


def test_codex_gets_effort_as_a_config_override_only_when_set(tmp_path):
    def argv(effort):
        return CodexCLI("codex", "m", effort=effort)._argv(tmp_path, tmp_path / "s", tmp_path / "o")

    assert "model_reasoning_effort=\"max\"" in argv("max") and "-c" in argv("max")
    assert not any("model_reasoning_effort" in a for a in argv(None))


def test_calls_record_agent_provider_model_and_effort(tmp_path):
    agents = {"left": AgentConfig(provider="claude", model="sonnet", effort="high"),
              "right": AgentConfig(provider="claude", model="haiku")}
    left = FakeProvider("left", proposal("Use a queue"), critique(review("right-1")))
    right = FakeProvider("right", proposal("Write tests"), critique(review("left-1")))
    orch = Orchestrator.create(make_config(tmp_path, agents=agents), {"left": left, "right": right}, "topic")
    state = orch.run()
    assert state.status == "finalized"
    assert {(c.agent, c.provider, c.effort) for c in state.calls} == {("left", "claude", "high"),
                                                                     ("right", "claude", None)}
    assert {i.id for i in state.items} == {"left-1", "right-1"}
    saved = load_state(orch.directory)
    assert saved.agents["left"] == {"provider": "claude", "model": "sonnet", "effort": "high", "role": "peer"}
    usage = section(deliverable(orch), "Usage")
    assert "- left (claude, model sonnet, effort high):" in usage and "- right (claude, model haiku, effort default):" in usage
    assert re.search(r"\| left \| claude \| left-model \| high \|", usage)
    assert re.search(r"\| right \| claude \| right-model \| default \|", usage)


def test_a_session_saved_before_agents_existed_still_reads(tmp_path):
    record = CallRecord.model_validate({"provider": "codex", "step": "propose", "round": 1, "wall_s": 1.0})
    assert record.agent is None and record.who == "codex" and record.effort is None


def test_token_limits_belong_to_the_provider_not_the_agent(tmp_path):
    agents = {"left": AgentConfig(provider="claude", model="a"), "right": AgentConfig(provider="claude", model="b")}
    left = FakeProvider("left", proposal("x"), critique(review("right-1")))
    right = FakeProvider("right", proposal("y"), critique(review("left-1")))
    config = make_config(tmp_path, agents=agents, tokens={})
    config.budget.claude.max_output_tokens = 15  # each call outputs 10: the second call by any claude agent is last
    state = Orchestrator.create(config, {"left": left, "right": right}, "topic").run()
    assert state.status == "finalized" and state.stop_reason.startswith("budget: claude max_output_tokens")


# --- step 3: the versioned protocol ------------------------------------------------------------

def version_in(prompt):
    return re.search(r"proposal_version: (v\d+-[0-9a-f]{8})\.", prompt).group(1)


def agreeing_pair(**extra):
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1")))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    return claude, codex


def test_each_step_has_a_version_both_agents_receive(tmp_path):
    claude, codex = agreeing_pair()
    orch = start(tmp_path, claude, codex)
    orch.run()
    assert version_in(claude.calls[1].prompt) == version_in(codex.calls[1].prompt)
    assert "cites another version is rejected" in claude.calls[1].prompt
    assert "proposal_version" not in claude.calls[0].prompt  # proposals come first: nothing to cite yet


def test_the_version_changes_when_a_decision_changes(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1")),
                          revision(response("claude-1", "revise", text="Use a cron job", reason="fair")),
                          critique())
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         critique(review("claude-1")))
    orch = start(tmp_path, claude, codex)
    orch.run()
    seen = [version_in(c.prompt) for c in (*claude.calls[1:2], *claude.calls[2:3], *codex.calls[2:3])]
    assert seen[0].startswith("v1-") and seen[1].startswith("v2-") and seen[2].startswith("v2-")
    assert seen[0] != seen[1]  # same decision log would hash the same; this one changed


def test_the_same_decision_log_hashes_the_same(tmp_path):
    first = start(tmp_path / "a", *agreeing_pair())
    second = start(tmp_path / "b", *agreeing_pair())
    for orch in (first, second):
        orch.step()
    assert first._version() == second._version() and first._version().startswith("v1-")


def test_a_reply_citing_another_version_is_rejected_and_asked_for_once_more(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"), version="v1-00000000"),
                          critique(review("codex-1")))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    state = start(tmp_path, claude, codex).run()
    assert state.status == "finalized"
    bad, good = [c for c in state.calls if c.provider == "claude" and c.step == "critique"]
    assert (bad.error_kind, bad.is_repair, good.error_kind, good.is_repair) == ("malformed", False, None, True)
    assert "proposal_version must be" in claude.calls[2].prompt  # the retry says why


def test_a_second_wrong_version_stops_the_session_without_applying_anything(tmp_path):
    wrong = critique(review("codex-1"), version="v1-00000000")
    claude = FakeProvider("claude", proposal("Use a queue"), wrong, wrong)
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    orch = start(tmp_path, claude, codex)
    state = orch.run()
    assert state.status == "error" and state.last_error.kind == "malformed"
    assert item(orch, "codex-1").reviewed is False


def test_a_revision_must_cite_the_version_too(tmp_path):
    claude, codex = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1")),
                                 revision(response("claude-1"), version="v9-00000000"),
                                 revision(response("claude-1"))), \
        FakeProvider("codex", proposal("Write tests"), critique(review("claude-1", "conflict", "no", "other")),
                     critique(review("claude-1", "conflict", "still no", "other")))
    state = start(tmp_path, claude, codex).run()
    revise = [c for c in state.calls if c.step == "revise"]
    assert [(c.error_kind, c.is_repair) for c in revise] == [("malformed", False), (None, True)]
    assert Revision in [c.schema for c in claude.calls]


def test_the_critique_schema_has_the_specified_fields():
    fields = set(Critique.model_fields)
    assert {"proposal_version", "accept", "object", "replace", "new", "evidence_requests", "user_questions",
            "no_new_objections", "note"} <= fields
    assert "reviews" not in fields and "additions" not in fields


def test_a_note_is_capped_stored_and_kept_from_the_other_agent(tmp_path):
    secret = "ZEBRA-NOTE for the person only"
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"), note=secret))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    orch = start(tmp_path, claude, codex)
    state = orch.run()
    assert [(n.agent, n.text) for n in state.notes] == [("claude", secret)]
    assert secret in section(deliverable(orch), "Agent notes (for you only; never shown to the other agent)")
    assert all(secret not in c.prompt for c in (*claude.calls, *codex.calls))


def test_a_note_over_150_words_is_rejected(tmp_path):
    long = " ".join(["word"] * 151)
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"), note=long),
                          critique(review("codex-1"), note=" ".join(["word"] * 150)))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    state = start(tmp_path, claude, codex).run()
    assert state.status == "finalized" and [c.error_kind for c in state.calls if c.step == "critique"
                                            and c.provider == "claude"] == ["malformed", None]
    assert len(state.notes[0].text.split()) == 150


def test_no_new_objections_cannot_come_with_an_objection(tmp_path):
    contradictory = critique(review("codex-1", "conflict", "no", "other"), quiet=True)
    claude = FakeProvider("claude", proposal("Use a queue"), contradictory, critique(review("codex-1"), quiet=True))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    state = start(tmp_path, claude, codex).run()
    first = [c for c in state.calls if c.provider == "claude" and c.step == "critique"][0]
    assert first.error_kind == "malformed"
    assert "no_new_objections is true" in claude.calls[2].prompt


def test_no_new_objections_cannot_come_with_a_failed_quote_check(tmp_path):
    flagged = critique(review("codex-1", support="wrong_lines"), quiet=True)
    claude = FakeProvider("claude", proposal("Use a queue"), flagged, critique(review("codex-1")))
    codex = FakeProvider("codex", proposal("Write tests"), critique(review("claude-1")))
    state = start(tmp_path, claude, codex).run()
    assert [c.error_kind for c in state.calls if c.provider == "claude" and c.step == "critique"][0] == "malformed"


def test_every_entry_kind_is_applied(tmp_path):
    claude = FakeProvider(
        "claude", proposal("Use a queue"),
        critique(review("codex-1", "complement", addition="and log it"), additions=["Add metrics"],
                 asks=["Which cloud?"], evidence=["app.py:1-3"]))
    codex = FakeProvider("codex", proposal("Write tests", "Cache it"),
                         critique(review("claude-1", "needs_user", "depends on budget")))
    orch = start(tmp_path, claude, codex)
    orch.run()
    assert item(orch, "codex-1").refinements[0].text == "and log it"
    assert item(orch, "claude-1").agreement == "needs_user"
    assert item(orch, "claude-2").text == "Add metrics" and item(orch, "claude-3").kind == "question"


# --- early stop -------------------------------------------------------------------------------

def contested(codex_review_two, max_rounds=3, more_claude=(), more_codex=()):
    """claude-1 is challenged, defended, and codex's second look is `codex_review_two`."""
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1")),
                          revision(response("claude-1", "maintain", reason="it holds")), *more_claude)
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         codex_review_two, *more_codex)
    return start_session(claude, codex, max_rounds)


def start_session(claude, codex, max_rounds):
    return claude, codex, max_rounds


def run_contested(tmp_path, codex_review_two, max_rounds=3, more_claude=(), more_codex=()):
    claude, codex, rounds = contested(codex_review_two, max_rounds, more_claude, more_codex)
    orch = start(tmp_path, claude, codex, rounds=rounds)
    return orch, orch.run(), claude, codex


def test_both_agents_reporting_nothing_new_ends_the_session_early_and_leaves_disputes_alone(tmp_path):
    orch, state, claude, codex = run_contested(tmp_path, critique(quiet=True))
    assert (state.status, state.early_stop, state.round, state.max_rounds) == ("finalized", True, 2, 3)
    assert state.stop_reason.startswith("early stop")
    disputed = item(orch, "claude-1")
    assert disputed.agreement == "disputed" and [o.reason for o in disputed.objections] == ["too complex"]
    assert disputed.verification != "verified"
    assert state.tokens_saved_estimate and state.tokens_saved_estimate > 0
    assert "rounds run 2 of at most 3; early stop fired" in section(deliverable(orch), "Usage")
    assert "claude-1" in section(deliverable(orch), "Material disagreements") or "Use a queue" in deliverable(orch)


def test_without_that_report_the_next_round_runs(tmp_path):
    again = critique(review("claude-1", "conflict", "still too complex", "Use a cron job"))
    orch, state, claude, codex = run_contested(
        tmp_path, again, more_claude=(revision(response("claude-1", "maintain")),),
        more_codex=(critique(review("claude-1", "conflict", "still", "Use a cron job")),))
    assert state.early_stop is False and state.round == 3 and state.stop_reason == "completed"
    assert state.tokens_saved_estimate is None
    assert "early stop did not fire" in section(deliverable(orch), "Usage")


def test_a_session_that_was_ending_anyway_does_not_count_as_an_early_stop(tmp_path):
    orch, state, *_ = run_contested(tmp_path, critique(quiet=True), max_rounds=2)
    assert state.stop_reason == "completed" and state.early_stop is False and state.tokens_saved_estimate is None


def test_one_agent_reporting_something_new_prevents_an_early_stop(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"), quiet=True),
                          revision(response("claude-1", "maintain")), critique())
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job"), quiet=False),
                         critique(quiet=True))
    state = start(tmp_path, claude, codex, rounds=3).run()
    # round 1: only claude was quiet, so no early stop; round 2's review: codex alone is called and is quiet.
    assert state.round == 2 and state.early_stop is True


def test_an_early_stop_never_turns_a_dispute_into_agreement(tmp_path):
    orch, state, *_ = run_contested(tmp_path, critique(quiet=True))
    assert [(i.id, i.agreement) for i in state.items if i.id == "claude-1"] == [("claude-1", "disputed")]


# --- step 4: modes ----------------------------------------------------------------------------

def pc(tmp_path, claude, codex, **config):
    return Orchestrator.create(make_config(tmp_path, mode="propose-critique", **config),
                               {"claude": claude, "codex": codex}, "How should we add payments?")


def test_propose_critique_has_one_proposer_and_a_critic_who_only_reviews(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue", "Add retries"))
    codex = FakeProvider("codex", critique(review("claude-1"), review("claude-2"), additions=["Sneaky new idea"],
                                           asks=["Which cloud?"]))
    orch = pc(tmp_path, claude, codex)
    state = orch.run()
    assert state.status == "finalized" and state.mode == "propose-critique"
    assert [c.schema for c in claude.calls] == [Proposal] and [c.schema for c in codex.calls] == [Critique]
    assert {i.id for i in state.items} == {"claude-1", "claude-2"}  # the critic added nothing
    assert "new and user_questions: must be empty" in codex.calls[0].prompt
    assert [(c.agent, c.step) for c in state.calls] == [("claude", "propose"), ("codex", "critique")]


def test_propose_critique_runs_revise_and_review_with_the_right_agents(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue"),
                          revision(response("claude-1", "revise", text="Use a cron job", reason="fair")))
    codex = FakeProvider("codex", critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         critique(review("claude-1")))
    orch = pc(tmp_path, claude, codex)
    state = orch.run()
    assert state.status == "finalized" and state.stop_reason == "completed"
    assert [(c.agent, c.step) for c in state.calls] == [("claude", "propose"), ("codex", "critique"),
                                                        ("claude", "revise"), ("codex", "review")]
    assert item(orch, "claude-1").agreement == "agreed" and item(orch, "claude-1").text == "Use a cron job"


def test_the_critic_may_be_the_first_agent(tmp_path):
    agents = {"first": AgentConfig(provider="claude", model="m", role="critic"),
              "second": AgentConfig(provider="codex", model="m", role="proposer")}
    first = FakeProvider("first", critique(review("second-1")))
    second = FakeProvider("second", proposal("Write tests"))
    orch = Orchestrator.create(make_config(tmp_path, mode="propose-critique", agents=agents),
                               {"first": first, "second": second}, "topic")
    state = orch.run()
    assert state.status == "finalized" and [c.agent for c in state.calls] == ["second", "first"]


def test_propose_critique_can_stop_early_when_the_critic_has_nothing_new(tmp_path):
    claude = FakeProvider("claude", proposal("Use a queue"), revision(response("claude-1", "maintain")))
    codex = FakeProvider("codex", critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         critique(quiet=True))
    orch = pc(tmp_path, claude, codex, rounds=3)
    state = orch.run()
    assert state.early_stop and state.round == 2 and item(orch, "claude-1").agreement == "disputed"


def test_symmetric_is_the_default_and_propose_critique_needs_a_proposer_and_a_critic(tmp_path):
    assert load_config(EXAMPLE).session.mode == "symmetric"
    both_peers = ('[agents.a]\nprovider = "claude"\nmodel = "m"\n'
                  '[agents.b]\nprovider = "claude"\nmodel = "m"\n')
    with pytest.raises(ValueError, match="proposer"):
        load_config(_pc_config(tmp_path, both_peers))


def _pc_config(tmp_path, agents):
    path = config_text(tmp_path, agents)
    path.write_text(path.read_text(encoding="utf-8").replace('mode = "symmetric"', 'mode = "propose-critique"'),
                    encoding="utf-8")
    return path


def test_propose_critique_config_loads_with_roles(tmp_path):
    agents = ('[agents.writer]\nprovider = "claude"\nmodel = "m"\nrole = "proposer"\n'
              '[agents.checker]\nprovider = "codex"\nmodel = "m"\nrole = "critic"\n')
    config = load_config(_pc_config(tmp_path, agents))
    assert config.session.mode == "propose-critique"
    with pytest.raises(ValueError):
        load_config(_pc_config(tmp_path, agents.replace('"critic"', '"proposer"')))


def test_notes_do_not_reach_later_prompts_of_either_agent(tmp_path):
    from_claude, from_codex = "AARDVARK private remark", "BADGER private remark"
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"), note=from_claude),
                          revision(response("claude-1", "maintain")))
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job"), note=from_codex),
                         critique(quiet=True))
    orch = start(tmp_path, claude, codex, rounds=3)
    state = orch.run()
    assert {n.text for n in state.notes} == {from_claude, from_codex}
    later = [*claude.calls[2:], *codex.calls[2:]]
    assert len(later) == 2 and all(from_claude not in c.prompt and from_codex not in c.prompt for c in later)
