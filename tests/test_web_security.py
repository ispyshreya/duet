"""Authentication, Host/Origin validation, CSRF, id confinement and headers."""
import pytest

from web_support import ORIGIN, Web


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


def anonymous(web):
    web.client.cookies.clear()
    return web.client


def test_every_data_route_needs_the_session_cookie(web):
    sid = web.create()["id"]
    client = anonymous(web)
    for path in ("/api/sessions", f"/api/sessions/{sid}", f"/api/sessions/{sid}/events",
                 f"/api/sessions/{sid}/deliverable", f"/api/sessions/{sid}/deliverable.md",
                 f"/api/sessions/{sid}/transcript", f"/api/sessions/{sid}/consent", "/api/options",
                 "/api/providers/claude/status", "/api/auth/session"):
        assert client.get(path).status_code == 401, path
    for action in ("start", "pause", "resume", "stop", "finalize"):
        assert client.post(f"/api/sessions/{sid}/{action}", headers={"Origin": ORIGIN}).status_code == 401
    assert client.post("/api/sessions", json={"topic": "x"}, headers={"Origin": ORIGIN}).status_code == 401


def test_only_the_health_check_is_public_and_it_reveals_nothing(web):
    assert anonymous(web).get("/api/health").json() == {"ok": True}


def test_the_launch_token_works_once_and_a_wrong_one_never(tmp_path):
    fresh = Web(tmp_path, autologin=False)
    try:
        client = fresh.client
        for query in ({"token": "wrong"}, {"token": ""}, {}):  # a bad link sends the browser to the app, signed out
            bad = client.get("/auth/login", params=query, follow_redirects=False)
            assert bad.status_code == 303 and "set-cookie" not in bad.headers
            assert client.get("/api/sessions").status_code == 401
        good = client.get("/auth/login", params={"token": fresh.settings.launch_token}, follow_redirects=False)
        assert good.status_code == 303 and "set-cookie" in good.headers
        assert client.get("/api/sessions").status_code == 200
        client.cookies.clear()
        spent = client.get("/auth/login", params={"token": fresh.settings.launch_token}, follow_redirects=False)
        assert "set-cookie" not in spent.headers and client.get("/api/sessions").status_code == 401
    finally:
        fresh.close()


def test_the_cookie_is_httponly_and_samesite_strict(tmp_path):
    from duet_web import security
    fresh = Web(tmp_path, autologin=False)
    try:
        response = fresh.client.get("/auth/login", params={"token": fresh.settings.launch_token},
                                    follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/"
        header = response.headers["set-cookie"].lower()
        assert "httponly" in header and "samesite=strict" in header and f"{security.COOKIE}=" in header
    finally:
        fresh.close()


def test_a_bad_host_header_is_refused_even_when_signed_in(web):
    for host in ("evil.example", "127.0.0.1:9999", "127.0.0.1"):
        assert web.get("/api/sessions", headers={"Host": host}).status_code == 403
        assert web.get("/api/health", headers={"Host": host}).status_code == 403


def test_localhost_is_an_allowed_host(web):
    assert web.get("/api/health", headers={"Host": "localhost:8765"}).status_code == 200


def test_a_foreign_origin_is_refused_for_reads_and_writes(web):
    assert web.get("/api/sessions", headers={"Origin": "http://evil.example"}).status_code == 403
    assert web.client.post("/api/sessions", json={"topic": "x"},
                           headers={"Origin": "http://evil.example", "X-CSRF-Token": web.csrf}).status_code == 403


def test_a_write_needs_an_origin_and_the_csrf_token(web):
    body = {"topic": "x"}
    assert web.client.post("/api/sessions", json=body, headers={"X-CSRF-Token": web.csrf}).status_code == 403
    assert web.client.post("/api/sessions", json=body, headers={"Origin": ORIGIN}).status_code == 403
    assert web.client.post("/api/sessions", json=body,
                           headers={"Origin": ORIGIN, "X-CSRF-Token": "guess"}).status_code == 403
    assert web.client.post("/api/sessions", json=body, headers=web.headers).status_code == 201


def test_logout_ends_the_session(web):
    assert web.post("/api/auth/logout").status_code == 200
    assert web.get("/api/sessions").status_code == 401


@pytest.mark.parametrize("bad", ["..", "..%2f..%2fetc", "20261201-101010-ABCDEF", "x", "20261201-101010-abcdef/../..",
                                 "20261201-101010-abcdeg"])
def test_a_malformed_or_traversing_session_id_is_a_404(web, bad):
    assert web.get(f"/api/sessions/{bad}").status_code == 404
    assert web.get(f"/api/sessions/{bad}/deliverable").status_code == 404
    assert web.post(f"/api/sessions/{bad}/stop").status_code in (404, 405)  # a normalised path may hit no route


def test_a_well_formed_id_that_does_not_exist_is_a_404(web):
    assert web.get("/api/sessions/20261201-101010-abcdef").status_code == 404


def test_every_response_carries_hardening_headers_and_api_docs_are_off(web):
    response = web.get("/api/sessions")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    for path in ("/docs", "/redoc", "/openapi.json"):  # the app shell answers these, never API documentation
        text = web.get(path).text.lower()
        assert "swagger" not in text and '"openapi"' not in text and "redoc" not in text


def test_model_names_cannot_inject_command_line_options(web):
    agents = [{"name": "a", "provider": "claude", "model": "--dangerously-skip-permissions"},
              {"name": "b", "provider": "codex", "model": "gpt-x"}]
    assert web.post("/api/sessions", {"topic": "x", "agents": agents}).status_code == 422
    agents[0]["model"] = "sonnet; rm -rf /"
    assert web.post("/api/sessions", {"topic": "x", "agents": agents}).status_code == 422


def test_unknown_fields_and_oversized_input_are_refused(web):
    assert web.post("/api/sessions", {"topic": "x", "surprise": 1}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x" * 5000}).status_code == 422
    assert web.post("/api/sessions", {"topic": "x", "context": "y" * 40000}).status_code == 422
    assert web.post("/api/sessions", {"topic": "   "}).status_code == 422
