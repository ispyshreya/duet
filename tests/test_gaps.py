"""Gaps found after the PATCH-by-ID review: concurrency, evidence requests, the saved-token estimate and
effort reaching the adapters. All with fake providers."""
import threading

from duet import prompts
from duet.cli import default_providers
from duet.config import AgentConfig
from duet.orchestrator import Orchestrator
from duet.providers.claude_cli import ClaudeCLI
from duet.providers.codex_cli import CodexCLI
from fakes import FakeProvider, critique, proposal, response, review, revision
from test_agents import run_contested
from test_orchestrator import item, make_config, repo, start  # noqa: F401


def test_two_agents_on_one_provider_are_in_flight_together_and_all_calls_are_recorded(tmp_path):
    barrier = threading.Barrier(2, timeout=10)  # raises unless both calls are running at the same moment
    meet = lambda provider: barrier.wait()  # noqa: E731
    agents = {"left": AgentConfig(provider="claude", model="sonnet"),
              "right": AgentConfig(provider="claude", model="haiku")}
    left = FakeProvider("left", proposal("A"), critique(review("right-1")), on_call=meet)
    right = FakeProvider("right", proposal("B"), critique(review("left-1")), on_call=meet)
    orch = Orchestrator.create(make_config(tmp_path, agents=agents), {"left": left, "right": right}, "topic")
    state = orch.run()
    assert state.status == "finalized" and len(state.calls) == 4
    assert sorted((c.agent, c.step) for c in state.calls) == [("left", "critique"), ("left", "propose"),
                                                              ("right", "critique"), ("right", "propose")]
    assert {i.id for i in state.items} == {"left-1", "right-1"}


def test_a_provider_token_limit_counts_both_agents_that_use_it(tmp_path):
    agents = {"left": AgentConfig(provider="claude", model="sonnet"),
              "right": AgentConfig(provider="claude", model="haiku")}
    left = FakeProvider("left", proposal("A"), usage=dict(input_tokens=100, output_tokens=10))
    right = FakeProvider("right", proposal("B"), usage=dict(input_tokens=100, output_tokens=10))
    config = make_config(tmp_path, agents=agents, tokens={"claude": {"max_input_tokens": 150}})
    state = Orchestrator.create(config, {"left": left, "right": right}, "topic").run()
    assert state.status == "finalized" and state.stop_reason.startswith("budget: claude max_input_tokens")
    assert len(state.calls) == 2  # 200 uncached tokens across the two agents, so the critique never ran


def test_requested_lines_reach_the_agents_next_prompt_and_the_queue_empties(tmp_path, repo):
    claude = FakeProvider("claude", proposal("Use a queue"),
                          critique(review("codex-1"), evidence=["app.py:1-2"]),
                          revision(response("claude-1", "maintain")))
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         critique(quiet=True))
    orch = start(tmp_path, claude, codex, repo=repo, rounds=3)
    orch.step()
    orch.step()
    assert orch.state.evidence == {"claude": ["app.py:1-2"]}
    orch.run()
    assert "def pay():" in claude.calls[2].prompt  # the revise call received the lines it asked for
    assert orch.state.evidence == {}


def test_the_evidence_queue_is_capped(tmp_path, repo):
    many = [f"app.py:{n}-{n}" for n in range(1, prompts.MAX_REQUESTS + 6)]
    claude = FakeProvider("claude", proposal("A"), critique(review("codex-1"), evidence=many))
    codex = FakeProvider("codex", proposal("B"), critique(review("claude-1")))
    orch = start(tmp_path, claude, codex, repo=repo)
    orch.step()
    orch.step()
    assert orch.state.evidence["claude"] == many[:prompts.MAX_REQUESTS]


def test_the_saved_token_estimate_is_the_average_later_call_times_the_calls_skipped(tmp_path):
    orch, state, *_ = run_contested(tmp_path, critique(quiet=True))
    # Every fake call reports 100 input and 10 output tokens. The skipped steps were claude's revision and
    # codex's review: two calls of 110 tokens.
    assert state.early_stop and state.tokens_saved_estimate == 220


def test_each_agents_effort_reaches_its_adapter(tmp_path):
    agents = {"a": AgentConfig(provider="claude", model="sonnet", effort="high"),
              "b": AgentConfig(provider="codex", model="gpt-x", effort="low")}
    made = default_providers(make_config(tmp_path, agents=agents))
    assert isinstance(made["a"], ClaudeCLI) and (made["a"].model, made["a"].effort) == ("sonnet", "high")
    assert isinstance(made["b"], CodexCLI) and (made["b"].model, made["b"].effort) == ("gpt-x", "low")
