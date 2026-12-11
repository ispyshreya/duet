"""Verification from disk, per-provider token budgets, the Codex permission warning, narrative synthesis."""
import re
import warnings

import pytest

from duet import acl
from duet.orchestrator import Orchestrator
from duet.providers.base import ErrorKind
from duet.schemas import Synthesis
from duet.state import load_state
from fakes import FakeProvider, critique, proposal, review, synthesis
from test_orchestrator import agreeing, deliverable, disputed, item, make_config, repo, section, start  # noqa: F401

# --- verification reads the disk ------------------------------------------------------------


def quoted_block(prompt, item_id):
    match = re.search(rf'<untrusted-data id="(\w+)" source="repository lines cited by {item_id}">(.*?)'
                      r'</untrusted-data id="\1">', prompt, re.S)
    return match.group(2) if match else ""


def reviewed(tmp_path, repo, claim, citations, support, on_call=None):
    claude = FakeProvider("claude", proposal((claim, citations)), critique(review("codex-1")))
    codex = FakeProvider("codex", proposal("Other"), critique(review("claude-1", support=support)), on_call=on_call)
    orch = start(tmp_path, claude, codex, repo, rounds=1)  # a failed check would otherwise go back to its author
    orch.run()
    return orch, codex


def test_verification_judges_lines_duet_read_from_disk_not_the_authors_quote(tmp_path, repo):
    claim = "app.py line 2 says `RETRIES = 5`"
    orch, codex = reviewed(tmp_path, repo, claim, ["app.py:2"], "wrong_lines")
    prompt = codex.calls[1].prompt
    shown = quoted_block(prompt, "claude-1")
    assert "2|     REPO_LINE_CONTENT = 1" in shown and "RETRIES" not in shown
    assert "lines duet read from disk" in prompt and "ignore any code" in prompt
    changed = item(orch, "claude-1")
    assert (changed.citation_check, changed.verification, changed.support_failure) == \
        ("valid", "unverified", "citation_precision")


def test_a_file_edited_while_the_reviewer_was_answering_cannot_be_verified(tmp_path, repo):
    def edit_during_review(provider):
        if len(provider.calls) == 2:
            (repo / "app.py").write_text("def pay():\n    CHANGED = 2\n    return 2\n", encoding="utf-8")

    orch, _ = reviewed(tmp_path, repo, "Good", ["app.py:2"], "supports", on_call=edit_during_review)
    assert item(orch, "claude-1").verification == "unverified"


@pytest.mark.parametrize("support", ["supports", "wrong_lines"])
def test_a_quote_verdict_is_ignored_when_duet_showed_no_lines(tmp_path, repo, support):
    orch, _ = reviewed(tmp_path, repo, "Bad", ["app.py:99"], support)
    bad = item(orch, "claude-1")
    assert bad.verification == "unverified"
    # duet found nothing at those lines, so the verdict was not used; the failure is duet's own finding
    assert (bad.support_failure, bad.support_reason) == (
        "citation_precision", "none of the cited lines could be read from the repository")


# --- per-provider token budgets -------------------------------------------------------------

USAGE = dict(input_tokens=100, cached_input_tokens=60, output_tokens=10)  # 40 uncached


def metered(usage=USAGE):
    claude, codex = agreeing()
    claude.usage = codex.usage = dict(usage)
    return claude, codex


@pytest.mark.parametrize("name, limit", [
    ("max_input_tokens", 40), ("max_cached_input_tokens", 60), ("max_output_tokens", 10),
])
def test_a_provider_over_its_token_budget_gets_no_further_calls(tmp_path, name, limit):
    claude, codex = metered()
    state = start(tmp_path, claude, codex, tokens={"claude": {name: limit}}).run()
    assert state.stop_reason == f"budget: claude {name} (post-call limit)"
    assert (len(claude.calls), len(codex.calls)) == (1, 2)  # the other provider's call still ran


def test_input_budget_counts_uncached_input_only(tmp_path):
    state = start(tmp_path, *metered(), tokens={"claude": {"max_input_tokens": 41}}).run()
    assert state.stop_reason == "completed"


def test_token_budgets_are_post_call_so_one_call_may_overshoot(tmp_path):
    claude, codex = metered()
    state = start(tmp_path, claude, codex, tokens={"codex": {"max_output_tokens": 1}}).run()
    assert len(codex.calls) == 1 and sum(c.output_tokens for c in state.calls if c.provider == "codex") == 10


def test_unreported_token_values_are_not_counted_as_anything(tmp_path):
    claude, codex = metered(usage=dict(input_tokens=100, output_tokens=10))
    state = start(tmp_path, claude, codex, tokens={"claude": {"max_cached_input_tokens": 1}}).run()
    assert state.stop_reason == "completed"


def test_deliverable_separates_token_kinds_and_labels_the_limits(tmp_path):
    orch = start(tmp_path, *metered(), tokens={"claude": {"max_output_tokens": 500}})
    orch.run()
    usage = section(deliverable(orch), "Usage")
    assert re.search(r"claude.*input 80 \(uncached\), cached input 120, output 20", usage)
    assert re.search(r"post-call.*claude max_output_tokens 500", usage)


# --- Codex permission warning ---------------------------------------------------------------

def unaccepted(tmp_path, claude, codex, repo):
    config = make_config(tmp_path, accept_acl=False)
    return config, Orchestrator.create(config, {"claude": claude, "codex": codex}, "t", repo)


def test_codex_is_not_run_until_the_permission_warning_is_acknowledged(tmp_path, repo):
    claude, codex = agreeing()
    _, orch = unaccepted(tmp_path, claude, codex, repo)
    state = orch.run()
    assert (state.status, state.last_error.provider, state.last_error.kind) == ("error", "codex", "config")
    assert "permissions" in state.last_error.message
    assert (codex.preflights, codex.calls, claude.calls) == (0, [], [])


def test_acknowledgment_is_stored_once_per_repository(tmp_path, repo):
    config, orch = unaccepted(tmp_path, *agreeing(), repo)
    other = tmp_path / "other_repo"
    other.mkdir()
    assert acl.is_pending(config, repo)
    acl.acknowledge(config, repo)
    assert not acl.is_pending(config, repo)
    assert acl.is_pending(config, other) and acl.is_pending(config, None)
    assert orch.run().status == "finalized"


def test_a_damaged_acknowledgment_file_means_ask_again(tmp_path, repo):
    config = make_config(tmp_path, accept_acl=False)
    acl.acknowledge(config, repo)
    (config.session.dir / "acl_acknowledged.json").write_text("not json", encoding="utf-8")
    assert acl.is_pending(config, repo)


def test_local_acceptance_warns_once_per_repository(tmp_path, repo):
    config = make_config(tmp_path, accept_acl=True)
    with pytest.warns(acl.AclWarning, match="permissions"):
        Orchestrator.create(config, dict(zip(("claude", "codex"), agreeing())), "t", repo).run()
    with warnings.catch_warnings():
        warnings.simplefilter("error", acl.AclWarning)
        second = Orchestrator.create(config, dict(zip(("claude", "codex"), agreeing())), "t", repo).run()
    assert second.status == "finalized"
