"""Shared helpers for the web backend tests. Nothing here calls a provider."""
import json
import re
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from duet_web.app import create_app
from duet_web.settings import Settings

import web_factory

TESTS = Path(__file__).resolve().parent
EXAMPLE = TESTS.parent / "config.example.toml"
ORIGIN = "http://127.0.0.1:8765"


def write_base_config(tmp_path, accept=False):
    text = EXAMPLE.read_text(encoding="utf-8")
    text = text.replace('dir = "sessions"', 'dir = "sessions"')
    if accept:
        text = text.replace("accept_acl_changes = false", "accept_acl_changes = true")
    # Executables that exist, so the options endpoint can report them found.
    for name in ("claude", "codex"):
        text = re.sub(rf'(\[providers\.{name}\]\npath = )"[^"]*"',
                      lambda m: m.group(1) + json.dumps(sys.executable), text)
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


class Web:
    """An app plus a signed-in client."""

    def __init__(self, tmp_path, accept=False, max_active=1, subprocess_workers=False, probe=None, autologin=True, env=None, **settings):
        self.config_path = write_base_config(tmp_path, accept)
        extra = {}
        if subprocess_workers:
            extra = dict(provider_factory="web_factory:build",
                         worker_env={"DUET_WEB_TESTING": "1", "PYTHONPATH": str(TESTS), **(env or {})})
        self.settings = Settings(config_path=self.config_path, max_active_sessions=max_active, **extra, **settings)
        kwargs = {"provider_factory": web_factory.build}
        if probe:
            kwargs["probe"] = probe
        self.app = create_app(self.settings, **kwargs)
        self.sessions = tmp_path / "sessions"
        self.client = TestClient(self.app, base_url=ORIGIN)
        self.client.__enter__()
        if autologin:
            self.login()

    def login(self):
        self.client.cookies.clear()
        assert self.client.get("/auth/login", params={"token": self.settings.launch_token}).status_code == 200
        self.csrf = self.client.get("/api/auth/session").json()["csrf_token"]
        self.headers = {"Origin": ORIGIN, "X-CSRF-Token": self.csrf}

    def close(self):
        self.client.__exit__(None, None, None)

    def get(self, path, **kw):
        return self.client.get(path, **kw)

    def post(self, path, json=None, **kw):
        return self.client.post(path, json=json, headers=self.headers, **kw)

    def create(self, **body):
        body.setdefault("topic", "How should we add payments?")
        response = self.post("/api/sessions", body)
        assert response.status_code == 201, response.text
        return response.json()

    def wait_for(self, session_id, states, timeout=40):
        deadline = time.monotonic() + timeout
        seen = None
        while time.monotonic() < deadline:
            seen = self.get(f"/api/sessions/{session_id}").json()["run_state"]
            if seen in states:
                return seen
            time.sleep(0.2)
        raise AssertionError(f"session stayed {seen}, wanted one of {states}")
