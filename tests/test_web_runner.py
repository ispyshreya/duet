"""Worker lifecycle through the API, with real worker subprocesses and scripted fake providers."""
import json
import os
import subprocess
import sys
import time

import psutil
import pytest

from duet import acl
from duet_web import files, locking, store
from duet_web.runner import Runner
from web_support import TESTS, Web


def make(tmp_path, **kw):
    return Web(tmp_path, subprocess_workers=True, **kw)


def new_session(web, **body):
    sid = web.create(**body)["id"]
    assert web.post(f"/api/sessions/{sid}/consent", {"acknowledged": True}).status_code == 200
    return sid


@pytest.fixture
def web(tmp_path):
    w = make(tmp_path)
    yield w
    cleanup(w)


def cleanup(web):
    for sid in store.list_ids(web.sessions):
        holder = Runner(web.settings, web.sessions).live_worker(web.sessions / sid)
        if holder:
            from duet.proc import kill_tree
            kill_tree(holder.pid)
    web.close()


def state_of(web, sid):
    return store.read_state(web.sessions / sid)


# --- start to finish --------------------------------------------------------------------------

def test_a_session_runs_to_completion_in_a_worker_and_releases_its_lock(web):
    sid = new_session(web)
    assert web.post(f"/api/sessions/{sid}/start").status_code == 200
    assert web.wait_for(sid, {"finalized"}) == "finalized"
    detail = web.get(f"/api/sessions/{sid}").json()
    assert detail["stop_reason"] == "completed" and detail["calls"] == 4
    assert "Use a queue" in web.get(f"/api/sessions/{sid}/deliverable").json()["markdown"]
    import time
    deadline = time.time() + 15
    while True:
        worker = files.read_json(web.sessions / sid / files.WORKER)
        if worker.get("phase") == "exited" or time.time() > deadline:
            break
        time.sleep(0.05)
    assert worker["exit_reason"] == "completed" and worker["phase"] == "exited"
    assert not (web.sessions / sid / locking.LOCK).exists()


def test_start_is_only_for_a_session_that_has_not_started_and_finalized_sessions_refuse_everything(web):
    sid = new_session(web)
    web.post(f"/api/sessions/{sid}/start")
    web.wait_for(sid, {"finalized"})
    for action in ("start", "resume", "pause", "stop", "finalize"):
        assert web.post(f"/api/sessions/{sid}/{action}").status_code == 409, action


def test_resume_is_refused_for_a_session_that_never_started(web):
    sid = new_session(web)
    assert web.post(f"/api/sessions/{sid}/resume").status_code == 409
    assert web.post(f"/api/sessions/{sid}/pause").status_code == 409
    assert web.post(f"/api/sessions/{sid}/stop").status_code == 409


# --- consent ----------------------------------------------------------------------------------

def test_a_codex_session_will_not_start_until_the_user_consents(web):
    sid = web.create()["id"]
    refused = web.post(f"/api/sessions/{sid}/start")
    assert refused.status_code == 409 and refused.json()["code"] == "consent_required"
    assert refused.json()["warning"] == acl.WARNING and refused.json()["repo"] is None
    assert not (web.sessions / sid / files.WORKER).exists()  # nothing was spawned
    assert web.post(f"/api/sessions/{sid}/consent", {"acknowledged": True}).status_code == 200
    assert web.post(f"/api/sessions/{sid}/start").status_code == 200
    web.wait_for(sid, {"finalized"})


def test_the_users_own_accept_flag_does_not_bypass_consent_in_the_web_path(tmp_path):
    web = make(tmp_path, accept=True)
    try:
        sid = web.create()["id"]
        assert web.post(f"/api/sessions/{sid}/start").json()["code"] == "consent_required"
    finally:
        cleanup(web)


def test_the_worker_itself_refuses_to_run_codex_without_consent(web):
    sid = web.create()["id"]  # bypass the API check by launching the worker directly
    result = subprocess.run(
        [sys.executable, "-m", "duet_web.worker", sid, "--sessions-dir", str(web.sessions),
         "--provider-factory", "web_factory:build"],
        env={**os.environ, "DUET_WEB_TESTING": "1", "PYTHONPATH": os.pathsep.join([str(TESTS), os.getcwd()])},
        capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and "not been acknowledged" in result.stderr
    assert state_of(web, sid).calls == []
    assert files.read_json(web.sessions / sid / files.WORKER)["exit_reason"] == "error"


def test_a_session_using_only_claude_needs_no_consent_to_start(web):
    agents = [{"name": "a", "provider": "claude", "model": "sonnet"},
              {"name": "b", "provider": "claude", "model": "haiku"}]
    sid = web.create(agents=agents)["id"]
    assert web.post(f"/api/sessions/{sid}/start").status_code == 200
    assert web.wait_for(sid, {"finalized"}) == "finalized"
    assert {c.agent for c in state_of(web, sid).calls} == {"a", "b"}


def test_the_provider_factory_flag_is_ignored_outside_testing(tmp_path):
    web = make(tmp_path)
    try:
        sid = new_session(web)
        result = subprocess.run(
            [sys.executable, "-m", "duet_web.worker", sid, "--sessions-dir", str(web.sessions),
             "--provider-factory", "os:getcwd"],
            env={k: v for k, v in os.environ.items() if k != "DUET_WEB_TESTING"}, capture_output=True, text=True,
            timeout=60)
        assert result.returncode != 0 and "only honoured when DUET_WEB_TESTING=1" in result.stderr
    finally:
        cleanup(web)


# --- pause, stop, resume, finalize ------------------------------------------------------------

def test_pause_halts_after_the_current_step_and_resume_continues(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        assert web.post(f"/api/sessions/{sid}/pause").json()["run_state"] == "pausing"
        assert web.wait_for(sid, {"paused"}) == "paused"
        paused = state_of(web, sid)
        assert paused.status == "active" and len(paused.calls) == 2 and paused.step == "critique"  # step 1 finished
        assert files.read_json(web.sessions / sid / files.WORKER)["exit_reason"] == "paused"
        assert not (web.sessions / sid / locking.LOCK).exists()
        assert web.post(f"/api/sessions/{sid}/resume").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
        assert len(state_of(web, sid).calls) == 4  # nothing repeated
    finally:
        cleanup(web)


def test_stop_kills_the_worker_and_its_children_at_once_and_resume_recovers(tmp_path):
    pidfile = tmp_path / "children.txt"
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "20", "DUET_FAKE_CHILD_PIDFILE": str(pidfile)})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (pidfile.exists() and len(pidfile.read_text().split()) >= 2):
            time.sleep(0.2)
        children = [int(p) for p in pidfile.read_text().split()]
        holder = locking.read_holder(web.sessions / sid)
        assert holder and all(psutil.pid_exists(p) for p in children)
        started = time.monotonic()
        stopped = web.post(f"/api/sessions/{sid}/stop")
        assert stopped.status_code == 200 and time.monotonic() - started < 15
        assert stopped.json()["run_state"] == "stopped"
        assert not psutil.pid_exists(holder.pid)
        time.sleep(0.5)
        assert not any(psutil.pid_exists(p) and psutil.Process(p).status() != psutil.STATUS_ZOMBIE for p in children)
        assert not (web.sessions / sid / locking.LOCK).exists()
        state = state_of(web, sid)
        assert state.status == "active" and state.stop_reason is None  # stop never finalizes
        assert not (web.sessions / sid / "deliverable.md").exists()
        assert "stopped immediately" in (web.sessions / sid / "transcript.md").read_text(encoding="utf-8")
        web.settings.worker_env.update(DUET_FAKE_DELAY="0")
        pidfile.unlink()
        assert web.post(f"/api/sessions/{sid}/resume").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
    finally:
        cleanup(web)


def test_finalize_while_running_finishes_the_current_step_then_consolidates(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        assert web.post(f"/api/sessions/{sid}/finalize").json()["run_state"] == "finalizing"
        assert web.wait_for(sid, {"finalized"}) == "finalized"
        state = state_of(web, sid)
        assert state.stop_reason == "finalized by user" and len(state.calls) == 2
        assert (web.sessions / sid / "deliverable.md").exists()
        assert files.read_json(web.sessions / sid / files.WORKER)["exit_reason"] == "finalized"
    finally:
        cleanup(web)


def test_a_session_that_never_ran_can_be_finalized_and_a_stopped_one_too(web):
    sid = new_session(web)
    assert web.post(f"/api/sessions/{sid}/finalize").status_code == 200
    assert web.wait_for(sid, {"finalized"}) == "finalized"
    state = state_of(web, sid)
    assert state.stop_reason == "finalized by user" and state.calls == []
    assert web.get(f"/api/sessions/{sid}/deliverable").status_code == 200


def test_a_stopped_session_can_be_finalized_without_running_again(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "20"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        web.post(f"/api/sessions/{sid}/stop")
        assert web.get(f"/api/sessions/{sid}").json()["run_state"] == "stopped"
        assert web.post(f"/api/sessions/{sid}/finalize").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
        assert state_of(web, sid).stop_reason == "finalized by user" and state_of(web, sid).calls == []
    finally:
        cleanup(web)


def test_pause_resume_stop_and_finalize_are_distinct_states(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        web.post(f"/api/sessions/{sid}/pause")
        assert web.wait_for(sid, {"paused"}) == "paused"  # waited for the step; nothing killed
        web.post(f"/api/sessions/{sid}/resume")
        assert web.wait_for(sid, {"running"}, 10) == "running"
        assert web.post(f"/api/sessions/{sid}/stop").json()["run_state"] == "stopped"  # killed at once
        assert state_of(web, sid).status == "active"
        assert web.post(f"/api/sessions/{sid}/finalize").status_code == 200  # the only way to end it early
        assert web.wait_for(sid, {"finalized"}) == "finalized"
        assert state_of(web, sid).stop_reason == "finalized by user"
    finally:
        cleanup(web)


# --- concurrency, locking, recovery -----------------------------------------------------------

def test_one_session_runs_at_a_time_by_default(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        first, second = new_session(web), new_session(web)
        assert web.post(f"/api/sessions/{first}/start").status_code == 200
        refused = web.post(f"/api/sessions/{second}/start")
        assert refused.status_code == 409 and refused.json()["code"] == "too_many_active"
        assert web.get(f"/api/sessions/{second}").json()["run_state"] == "not_started"
        web.wait_for(first, {"finalized"})
        assert web.post(f"/api/sessions/{second}/start").status_code == 200  # the slot is free again
        web.wait_for(second, {"finalized"})
    finally:
        cleanup(web)


def test_two_sessions_may_run_together_when_configured_up_to_two(tmp_path):
    web = make(tmp_path, max_active=2, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        ids = [new_session(web) for _ in range(3)]
        assert [web.post(f"/api/sessions/{i}/start").status_code for i in ids] == [200, 200, 409]
        assert {web.get(f"/api/sessions/{i}").json()["run_state"] for i in ids[:2]} <= {"running", "finalized"}
        for i in ids[:2]:
            web.wait_for(i, {"finalized"})
    finally:
        cleanup(web)


def test_the_limit_cannot_exceed_two():
    from duet_web.settings import Settings
    for bad in (0, 3):
        with pytest.raises(ValueError):
            Settings(config_path="x", max_active_sessions=bad)


def test_a_second_worker_for_the_same_session_cannot_take_the_lock(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "2"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        result = subprocess.run(
            [sys.executable, "-m", "duet_web.worker", sid, "--sessions-dir", str(web.sessions)],
            env={**os.environ, "DUET_WEB_TESTING": "1"}, capture_output=True, text=True, timeout=60)
        assert result.returncode == 3 and "another worker holds" in result.stderr
        assert web.post(f"/api/sessions/{sid}/start").status_code == 409
        web.wait_for(sid, {"finalized"})
    finally:
        cleanup(web)


def test_a_worker_killed_from_outside_is_interrupted_then_recovered_and_resumable(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "20"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        holder = locking.read_holder(web.sessions / sid)
        psutil.Process(holder.pid).kill()
        assert web.wait_for(sid, {"interrupted"}) == "interrupted"
        assert (web.sessions / sid / locking.LOCK).exists()  # the stale lock is still on disk
        assert Runner(web.settings, web.sessions).recover() == [sid]
        assert not (web.sessions / sid / locking.LOCK).exists()
        assert files.read_json(web.sessions / sid / files.WORKER)["exit_reason"] == "interrupted"
        assert Runner(web.settings, web.sessions).recover() == []  # idempotent
        web.settings.worker_env.update(DUET_FAKE_DELAY="0")
        assert web.post(f"/api/sessions/{sid}/resume").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
    finally:
        cleanup(web)


def test_recovery_leaves_a_live_worker_alone(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "3"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        assert Runner(web.settings, web.sessions).recover() == []
        assert web.get(f"/api/sessions/{sid}").json()["run_state"] in ("running", "finalized")
        web.wait_for(sid, {"finalized"})
    finally:
        cleanup(web)


def test_a_stale_lock_does_not_block_a_new_worker(tmp_path):
    web = make(tmp_path)
    try:
        sid = new_session(web)
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        (web.sessions / sid / locking.LOCK).write_text(json.dumps(
            {"pid": gone.pid, "create_time": 1.0, "token": "dead", "session": sid}), encoding="utf-8")
        assert web.post(f"/api/sessions/{sid}/start").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
    finally:
        cleanup(web)


def test_a_worker_failure_before_it_runs_is_reported_not_hidden(tmp_path):
    web = make(tmp_path)
    try:
        sid = new_session(web)
        (web.sessions / sid / files.CONFIG).write_text("{}", encoding="utf-8")  # an unusable stored configuration
        assert web.post(f"/api/sessions/{sid}/start").status_code == 422  # refused before anything is spawned
        assert not (web.sessions / sid / files.WORKER).exists()
    finally:
        cleanup(web)


def test_the_error_state_is_reported_and_resume_retries(tmp_path):
    web = make(tmp_path)
    try:
        sid = new_session(web)
        state = state_of(web, sid)
        state.status = "error"
        from duet.state import SessionError, save_state
        state.last_error = SessionError(provider="claude", kind="timeout", message="no answer")
        save_state(web.sessions / sid, state)
        detail = web.get(f"/api/sessions/{sid}").json()
        assert detail["run_state"] == "error" and detail["last_error"]["kind"] == "timeout"
        assert web.post(f"/api/sessions/{sid}/resume").status_code == 200
        assert web.wait_for(sid, {"finalized"}) == "finalized"
    finally:
        cleanup(web)


def test_shutting_the_backend_down_pauses_live_workers_without_killing_them(tmp_path):
    web = make(tmp_path, env={"DUET_FAKE_DELAY": "1.5"})
    try:
        sid = new_session(web)
        web.post(f"/api/sessions/{sid}/start")
        Runner(web.settings, web.sessions).pause_all()
        assert files.control_command(web.sessions / sid) == "pause"
        assert web.wait_for(sid, {"paused"}) == "paused"
    finally:
        cleanup(web)
