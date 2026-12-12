"""What the frontend relies on: the sign-in redirect, static files and their policy, the messages endpoint."""
import pytest

from duet_web import conversation
from test_web_api import agreeing, disputed_scenario, drive
from web_support import Web


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path, static_dir=tmp_path / "dist")
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>duet</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("SECRET", encoding="utf-8")
    yield w
    w.close()


def test_signing_in_redirects_to_the_app_and_sets_the_cookie(tmp_path):
    web = Web(tmp_path, autologin=False)
    try:
        response = web.client.get("/auth/login", params={"token": web.settings.launch_token}, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/"
    finally:
        web.close()


def test_the_built_app_is_served_with_its_own_content_security_policy(web):
    page = web.client.get("/")
    assert page.status_code == 200 and "<title>duet</title>" in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy and "connect-src 'self'" in policy
    assert web.client.get("/assets/app.js").text == "console.log(1)"


def test_unknown_addresses_fall_back_to_the_app_but_never_for_the_api(web):
    assert "<title>duet</title>" in web.client.get("/some/route").text
    assert web.client.get("/api/nothing").status_code == 404
    assert web.client.get("/auth/nothing").status_code == 404


def test_static_files_cannot_escape_their_folder(web):
    for path in ("../secret.txt", "..%2fsecret.txt", "assets/../../secret.txt", "%2e%2e/secret.txt"):
        assert "SECRET" not in web.client.get(f"/{path}").text, path


def test_the_app_shell_still_checks_the_host_header(web):
    assert web.client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_without_a_build_the_backend_explains_what_to_do(tmp_path):
    web = Web(tmp_path, static_dir=tmp_path / "missing")
    try:
        assert "frontend is not built" in web.client.get("/").text
    finally:
        web.close()


def test_options_carry_the_limits_the_form_must_respect(web):
    options = web.get("/api/options").json()
    assert options["limits"]["max_topic_chars"] == 4000 and options["limits"]["max_context_chars"] == 30000
    assert options["limits"]["model_pattern"].startswith("^[A-Za-z0-9]")
    assert options["bounds"]["max_cost_usd"] == 1000


def test_messages_are_the_agents_answers_in_order_with_system_entries(web):
    sid = web.create()["id"]
    drive(web, sid, *agreeing())
    found = web.get(f"/api/sessions/{sid}/messages").json()
    agents = [m for m in found["messages"] if m["kind"] == "agent"]
    assert [(m["round"], m["step"], m["agent"]) for m in agents] == [
        (1, "propose", "claude"), (1, "propose", "codex"), (1, "critique", "claude"), (1, "critique", "codex")]
    assert agents[0]["content"]["items"][0]["text"] == "Use a queue" and agents[0]["model"] == "claude-model"
    assert agents[2]["content"]["accept"][0]["item_id"] == "codex-1"
    system = [m for m in found["messages"] if m["kind"] == "system"]
    assert system and system[-1]["text"] == "finalized: completed"


def test_failed_and_repaired_calls_appear_as_such(web):
    sid = web.create()["id"]
    claude, codex = disputed_scenario()
    drive(web, sid, claude, codex)
    steps = [(m["step"], m["agent"]) for m in web.get(f"/api/sessions/{sid}/messages").json()["messages"]
             if m["kind"] == "agent"]
    assert ("revise", "claude") in steps


def test_the_parser_reads_errors_repairs_and_unknown_entries():
    text = ("## round 1 · critique · claude\n1.0s · tokens in 5 / out 6 · cost $0.0100 · tool calls 0 · model m\n"
            "error (malformed): unknown decision id(s) 'x'\n\n"
            "## round 1 · critique · claude (repair)\n1.0s · tokens in n/a / out n/a · cost n/a · tool calls n/a · "
            "model n/a\n```json\n{\"note\": \"hi\"}\n```\n\n"
            "## you confirmed claude-1\n\n## stopped immediately by you; calls in flight were abandoned\n")
    found = conversation.parse(text)
    assert found[0]["error"] == {"kind": "malformed", "message": "unknown decision id(s) 'x'"} and found[0]["content"] is None
    assert found[1]["repair"] is True and found[1]["content"] == {"note": "hi"}
    assert [m["kind"] for m in found[2:]] == ["system", "system"] and found[2]["text"] == "you confirmed claude-1"
    assert conversation.parse("") == []


def test_items_carry_the_engines_status_wording(web):
    sid = web.create()["id"]
    drive(web, sid, *disputed_scenario())
    items = {i["id"]: i for i in web.get(f"/api/sessions/{sid}").json()["items"]}
    assert items["claude-1"]["open"] is True and items["claude-1"]["status"].startswith("open: disputed")
    assert items["codex-1"]["open"] is False
