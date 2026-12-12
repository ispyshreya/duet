"""The read API and session creation, with the engine driven in-process by fake providers."""
import json
import threading
import time
from pathlib import Path

import pytest

from duet import acl
from duet.orchestrator import Orchestrator
from duet_web import files, store
from fakes import FakeProvider, critique, proposal, response, review, revision
from web_support import ORIGIN, Web


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


def drive(web, session_id, claude, codex):
    """Run the session in this process with scripted providers, as a worker would."""
    directory = web.sessions / session_id
    config = store.effective_config(directory)
    acl.acknowledge(config, store.read_state(directory).repo)  # as the user would in the consent screen
    return Orchestrator.load(config, {"claude": claude, "codex": codex}, session_id).run()


def agreeing():
    return (FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1"))),
            FakeProvider("codex", proposal("Write tests"), critique(review("claude-1"))))


def disputed_scenario():
    claude = FakeProvider("claude", proposal("Use a queue"), critique(review("codex-1")),
                          revision(response("claude-1", "maintain", reason="it holds")))
    codex = FakeProvider("codex", proposal("Write tests"),
                         critique(review("claude-1", "conflict", "too complex", "Use a cron job")),
                         critique(review("claude-1", "conflict", "still too complex", "Use a cron job")))
    return claude, codex


# --- history, detail, deliverable -------------------------------------------------------------

def test_a_new_session_is_listed_as_not_started_and_has_no_deliverable(web):
    created = web.create()
    assert created["run_state"] == "not_started" and created["controllable"] is True
    listed = web.get("/api/sessions").json()["sessions"]
    assert [s["id"] for s in listed] == [created["id"]]
    assert web.get(f"/api/sessions/{created['id']}/deliverable").status_code == 404
    assert web.get(f"/api/sessions/{created['id']}/deliverable.md").status_code == 404


def test_a_finished_session_exposes_items_usage_limits_and_the_deliverable(web):
    sid = web.create()["id"]
    drive(web, sid, *agreeing())
    detail = web.get(f"/api/sessions/{sid}").json()
    assert (detail["status"], detail["run_state"], detail["stop_reason"]) == ("finalized", "finalized", "completed")
    assert {i["id"] for i in detail["items"]} == {"claude-1", "codex-1"}
    assert detail["unresolved_ids"] == [] and detail["calls"] == 4
    assert any(line.startswith("- claude (claude, model") for line in detail["usage"])
    assert detail["budget"]["max_model_calls"] == 12 and detail["limits"] == []
    assert {c["agent"] for c in detail["call_records"]} == {"claude", "codex"}
    markdown = web.get(f"/api/sessions/{sid}/deliverable").json()["markdown"]
    assert "Use a queue" in markdown
    raw = web.get(f"/api/sessions/{sid}/deliverable.md")
    assert raw.headers["content-type"].startswith("text/markdown") and "attachment" not in raw.headers.get(
        "content-disposition", "")
    download = web.get(f"/api/sessions/{sid}/deliverable.md", params={"download": "true"})
    assert f"duet-{sid}.md" in download.headers["content-disposition"]
    assert "## round 1" in web.get(f"/api/sessions/{sid}/transcript").text


def test_unresolved_disagreements_are_reported_through_finalization(web):
    sid = web.create(max_rounds=2)["id"]
    drive(web, sid, *disputed_scenario())
    detail = web.get(f"/api/sessions/{sid}").json()
    assert detail["status"] == "finalized" and "claude-1" in detail["unresolved_ids"]
    assert detail["unresolved"] >= 1
    dispute = next(i for i in detail["items"] if i["id"] == "claude-1")
    assert dispute["agreement"] == "disputed" and dispute["objections"]
    assert "Material disagreements" in web.get(f"/api/sessions/{sid}/deliverable").json()["markdown"]


def test_the_context_text_is_never_returned(web):
    sid = web.create(context="PRIVATE-BACKGROUND-TEXT")["id"]
    text = web.get(f"/api/sessions/{sid}").text
    assert "PRIVATE-BACKGROUND-TEXT" not in text
    detail = json.loads(text)
    assert detail["has_context"] is True and detail["context_chars"] == len("PRIVATE-BACKGROUND-TEXT")


def test_sessions_made_by_the_cli_are_listed_but_cannot_be_controlled(web):
    sid = web.create()["id"]
    (web.sessions / sid / files.CONFIG).unlink()
    summary = web.get(f"/api/sessions/{sid}").json()
    assert summary["controllable"] is False and summary["limits"] is None
    refused = web.post(f"/api/sessions/{sid}/start")
    assert refused.status_code == 409 and refused.json()["code"] == "not_controllable"


def test_junk_folders_and_half_written_sessions_are_skipped_in_the_list(web):
    web.create()
    (web.sessions / "not-a-session").mkdir()
    (web.sessions / "20261201-101010-abcdef").mkdir()  # no state.json
    broken = web.sessions / "20261201-101011-abcdef"
    broken.mkdir()
    (broken / "state.json").write_text("{not json", encoding="utf-8")
    assert len(web.get("/api/sessions").json()["sessions"]) == 1


# --- options and providers --------------------------------------------------------------------

def test_options_describe_providers_modes_defaults_and_limits(web):
    options = web.get("/api/options").json()
    assert options["providers"]["claude"]["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert options["providers"]["claude"]["executable_found"] is True
    assert options["providers"]["codex"]["models_from_config"] == ["gpt-6.2-sol"]
    assert [m["id"] for m in options["modes"]] == ["symmetric", "propose-critique"]
    assert [a["name"] for a in options["defaults"]["agents"]] == ["claude", "codex"]
    assert options["max_active_sessions"] == 1 and options["codex_consent"] == acl.WARNING


def test_provider_status_uses_the_probe_and_caches_it(tmp_path):
    calls = []

    def probe(config, name):
        calls.append(name)
        return {"configured": True, "ok": name == "claude", "kind": None if name == "claude" else "auth",
                "message": "signed in" if name == "claude" else "not logged in"}

    web = Web(tmp_path, probe=probe)
    try:
        assert web.get("/api/providers/claude/status").json()["ok"] is True
        assert web.get("/api/providers/claude/status").json()["ok"] is True
        assert web.get("/api/providers/codex/status").json()["kind"] == "auth"
        assert calls == ["claude", "codex"]
        assert web.get("/api/providers/gemini/status").status_code == 404
    finally:
        web.close()


# --- creating sessions ------------------------------------------------------------------------

def test_agents_are_configured_independently_including_two_of_one_provider(web):
    agents = [{"name": "left", "provider": "claude", "model": "sonnet", "effort": "high"},
              {"name": "right", "provider": "claude", "model": "haiku", "effort": "low"}]
    sid = web.create(agents=agents)["id"]
    detail = web.get(f"/api/sessions/{sid}").json()
    assert [(a["name"], a["provider"], a["model"], a["effort"], a["role"]) for a in detail["agents"]] == [
        ("left", "claude", "sonnet", "high", "peer"), ("right", "claude", "haiku", "low", "peer")]
    stored = json.loads((web.sessions / sid / files.CONFIG).read_text(encoding="utf-8"))
    assert stored["agents"]["right"]["effort"] == "low"


def test_roles_and_mode_are_validated_by_the_engine_rules(web):
    agents = [{"name": "a", "provider": "claude", "model": "sonnet", "role": "proposer"},
              {"name": "b", "provider": "codex", "model": "gpt-x", "role": "critic"}]
    created = web.create(mode="propose-critique", agents=agents)
    assert web.get(f"/api/sessions/{created['id']}").json()["mode"] == "propose-critique"
    assert web.post("/api/sessions", {"topic": "x", "mode": "symmetric", "agents": agents}).status_code == 422
    peers = [{**a, "role": "peer"} for a in agents]
    assert web.post("/api/sessions", {"topic": "x", "mode": "propose-critique", "agents": peers}).status_code == 422


def test_unsupported_effort_duplicate_names_and_wrong_agent_counts_are_422(web):
    good = [{"name": "a", "provider": "claude", "model": "sonnet"}, {"name": "b", "provider": "codex", "model": "m"}]
    bad_effort = [{**good[0], "effort": "ultra"}, good[1]]
    assert web.post("/api/sessions", {"topic": "x", "agents": bad_effort}).status_code == 422
    same_name = [good[0], {**good[1], "name": "a"}]
    assert web.post("/api/sessions", {"topic": "x", "agents": same_name}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x", "agents": good[:1]}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x", "agents": [*good, {**good[0], "name": "c"}]}).status_code == 422


def test_budget_and_round_overrides_are_applied_and_bounded(web):
    sid = web.create(max_rounds=3, budget={"max_model_calls": 5, "max_cost_usd": 0.5})["id"]
    detail = web.get(f"/api/sessions/{sid}").json()
    assert detail["max_rounds"] == 3
    assert detail["budget"]["max_model_calls"] == 5 and detail["budget"]["max_cost_usd"] == 0.5
    assert detail["limits"] == ["max_cost_usd 0.5"]  # the post-call limits the engine lists
    assert web.post("/api/sessions", {"topic": "x", "budget": {"max_model_calls": 100000}}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x", "max_rounds": 0}).status_code == 422


def test_a_repository_holding_credentials_or_missing_is_refused(web, tmp_path):
    assert web.post("/api/sessions", {"topic": "x", "repo": str(tmp_path / "nowhere")}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x", "repo": str(Path.home())}).status_code == 422
    inside = web.sessions / "x"
    inside.mkdir(parents=True, exist_ok=True)
    assert web.post("/api/sessions", {"topic": "x", "repo": str(web.sessions)}).status_code == 422


def test_the_stored_configuration_never_auto_accepts_permission_changes(tmp_path):
    web = Web(tmp_path, accept=True)  # the user's own config.toml says accept_acl_changes = true
    try:
        sid = web.create()["id"]
        stored = json.loads((web.sessions / sid / files.CONFIG).read_text(encoding="utf-8"))
        assert stored["providers"]["codex"]["accept_acl_changes"] is False
        assert web.get(f"/api/sessions/{sid}/consent").json()["required"] is True
    finally:
        web.close()


# --- consent ----------------------------------------------------------------------------------

def test_consent_must_be_explicit_and_is_recorded_per_repository(web):
    sid = web.create()["id"]
    assert web.get(f"/api/sessions/{sid}/consent").json()["required"] is True
    assert web.post(f"/api/sessions/{sid}/consent", {}).status_code == 422
    assert web.post(f"/api/sessions/{sid}/consent", {"acknowledged": False}).status_code == 422
    assert web.get(f"/api/sessions/{sid}/consent").json()["required"] is True
    assert web.post(f"/api/sessions/{sid}/consent", {"acknowledged": True}).status_code == 200
    assert web.get(f"/api/sessions/{sid}/consent").json() == {"required": False, "repo": None, "warning": None}
    assert (web.sessions / acl.ACK_FILE).exists()


def test_a_session_without_codex_needs_no_consent(web):
    agents = [{"name": "a", "provider": "claude", "model": "sonnet"},
              {"name": "b", "provider": "claude", "model": "haiku"}]
    created = web.create(agents=agents)
    assert created["consent_required"] is False
    assert web.get(f"/api/sessions/{created['id']}/consent").json()["required"] is False


# --- live updates -----------------------------------------------------------------------------

def read_events(stream, stop_after, timeout=20):
    """Collect (event, data) pairs until `stop_after(event)` is true or the stream ends."""
    events, current = [], {}
    deadline = time.monotonic() + timeout
    for line in stream.iter_lines():
        if time.monotonic() > deadline:
            raise AssertionError(f"no end in time; got {[e[0] for e in events]}")
        if line.startswith("event:"):
            current["event"] = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            current["data"] = json.loads(line.split(":", 1)[1])
        elif line == "" and current:
            events.append((current["event"], current.get("data")))
            if stop_after(current["event"]):
                break
            current = {}
    return events


def test_a_finished_session_streams_a_snapshot_then_ends(web):
    sid = web.create()["id"]
    drive(web, sid, *agreeing())
    with web.client.stream("GET", f"/api/sessions/{sid}/events") as stream:
        events = read_events(stream, lambda e: e == "end")
    assert [e[0] for e in events] == ["snapshot", "end"]
    assert events[0][1]["run_state"] == "finalized" and events[0][1]["id"] == sid
    time.sleep(0.5)
    assert web.app.state.streams["open"] == 0  # the slot is given back when a stream ends


def test_changes_to_a_running_session_arrive_as_updates(web):
    sid = web.create()["id"]
    claude, codex = agreeing()

    def work():
        time.sleep(1.0)
        drive(web, sid, claude, codex)

    thread = threading.Thread(target=work)
    thread.start()
    try:
        with web.client.stream("GET", f"/api/sessions/{sid}/events") as stream:
            events = read_events(stream, lambda e: e == "end")
    finally:
        thread.join(20)
    kinds = [e[0] for e in events]
    assert kinds[0] == "snapshot" and kinds[-1] == "end" and "update" in kinds
    assert events[0][1]["calls"] == 0 and events[-1 - 1][1]["status"] == "finalized"


def test_the_number_of_open_streams_is_capped(tmp_path):
    web = Web(tmp_path, max_event_streams=0)
    try:
        sid = web.create()["id"]
        assert web.get(f"/api/sessions/{sid}/events").status_code == 429
    finally:
        web.close()
