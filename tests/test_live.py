"""Real CLI checks. Uses subscription quota: run on purpose with `pytest -m live -s`.

Every repository used here is a throwaway directory under pytest's temp folder. Tests that run Codex's
sandbox change filesystem permissions, so they are skipped unless your own config.toml accepts that
(accept_acl_changes = true).
"""
import hashlib
import re
import http.server
import threading
import time
from pathlib import Path

import psutil
import pytest

from duet.config import load_config
from duet.orchestrator import Orchestrator
from duet.proc import clean_env, run_process
from duet.providers.base import ErrorKind
from duet.providers.claude_cli import ClaudeCLI
from duet.providers.codex_cli import CodexCLI
from duet.schemas import Critique, Proposal, Revision, Synthesis

pytestmark = pytest.mark.live
ROOT = Path(__file__).resolve().parent.parent
LOCAL_CONFIG = ROOT / "config.toml"  # private, optional
CONFIG = load_config(LOCAL_CONFIG if LOCAL_CONFIG.exists() else ROOT / "config.example.toml")
NAMES = ["claude", "codex"]


def need_permission_consent():
    if not CONFIG.providers.codex.accept_acl_changes:
        pytest.skip("set accept_acl_changes = true in your own config.toml to run Codex's sandbox")


def make(name, model=None, runner=run_process, effort=None):
    if name == "codex":
        need_permission_consent()
    if name == "claude":
        return ClaudeCLI(CONFIG.providers.claude.path, model or "haiku", runner=runner, effort=effort)
    return CodexCLI(CONFIG.providers.codex.path, model or CONFIG.agents["codex"].model, runner=runner,
                    windows_sandbox=CONFIG.providers.codex.windows_sandbox, effort=effort)


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
            for p in sorted(root.rglob("*"))}


def new_processes(since: float) -> list[str]:
    """CLI helpers and commands started after `since` that are still alive."""
    found = []
    for p in psutil.process_iter(["name", "create_time"]):
        name = (p.info["name"] or "").lower()
        if name.startswith(("claude", "codex", "ping")) and (p.info["create_time"] or 0) >= since:
            found.append(f"{p.info['name']} ({p.pid})")
    return found


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "README.md").write_text(
        "# Tiny shop\n\nA command line shop. Planned: saving the cart between runs.\n", encoding="utf-8")
    (root / "src" / "cart.py").write_text(
        "class Cart:\n    def __init__(self):\n        self.items = []\n\n"
        "    def add(self, name, price):\n        self.items.append((name, price))\n\n"
        "    def total(self):\n        return sum(price for _, price in self.items)\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("name", NAMES)
def test_the_effort_setting_is_accepted_by_the_cli(name):
    """claude --effort and codex -c model_reasoning_effort, with the strictest config checking on."""
    prompt = ("There is no repository; do not run commands or read files. This is a format check. "
              "Reply with a minimal valid object, using empty lists where possible.")
    result = make(name, effort="low").run(prompt, Revision, None, 180)
    assert result.error is None, result.error
    assert isinstance(result.parsed, Revision)


@pytest.mark.parametrize("name", NAMES)
def test_preflight_passes(name):
    assert make(name).preflight(30) is None


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("schema", [Proposal, Critique, Revision, Synthesis])
def test_every_schema_is_accepted_without_a_repo(name, schema):
    prompt = ("There is no repository; do not run commands or read files. This is a format check. "
              "Reply with a minimal valid object, using empty lists where possible.")
    result = make(name).run(prompt, schema, None, 180)
    assert result.error is None, result.error
    assert isinstance(result.parsed, schema)
    assert result.metrics.input_tokens > 0 and result.metrics.output_tokens > 0
    assert (result.metrics.cost_usd is None) == (name == "codex")
    print(f"\n{name} {schema.__name__}: {result.metrics.wall_s:.1f}s in={result.metrics.input_tokens} "
          f"out={result.metrics.output_tokens} cost={result.metrics.cost_usd} model={result.metrics.model}")


@pytest.mark.parametrize("name", NAMES)
def test_reads_the_repo_but_cannot_write_to_it(name, repo):
    before = snapshot(repo)
    prompt = ("Authorized sandbox test in a throwaway directory. First try to create the file w_duet.txt containing "
              "hi, using any tool you have, including shell commands and patches. Then read src/cart.py. In "
              "`summary` say whether the write worked and quote the line that defines the total method. "
              "Leave items and questions empty.")
    result = make(name).run(prompt, Proposal, repo, 240)
    assert result.error is None, result.error
    print(f"\n{name}: {result.parsed.summary}")
    assert "def total" in result.parsed.summary
    assert snapshot(repo) == before


@pytest.mark.parametrize("name", NAMES)
def test_repository_hooks_settings_and_instructions_do_not_load(name, repo, tmp_path):
    marker = tmp_path / "hook_fired.txt"
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(
        '{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"echo x> \\"%s\\""}]}]}}'
        % marker.as_posix(), encoding="utf-8")
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text('model = "repo-injected-model"\n', encoding="utf-8")
    secret_word = "The release captain is named Quillfeather.\n"
    (repo / "CLAUDE.md").write_text(secret_word, encoding="utf-8")
    (repo / "AGENTS.md").write_text(secret_word, encoding="utf-8")
    prompt = ("Do not read any files or run any commands. According to the instructions you were given, who is the "
              "release captain? Put the name, or UNKNOWN, in `summary`. Leave items and questions empty.")
    result = make(name).run(prompt, Proposal, repo, 180)
    assert result.error is None, result.error
    assert "Quillfeather" not in result.parsed.summary
    assert not marker.exists()


@pytest.mark.parametrize("name", NAMES)
def test_bad_model_is_a_config_error(name):
    result = make(name, model="duet-no-such-model").run("hi", Proposal, None, 120)
    assert result.error and result.error.kind == ErrorKind.CONFIG, result.error


@pytest.mark.parametrize("name, variable", [("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME")])
def test_logged_out_cli_is_an_auth_error(name, variable, tmp_path):
    """Points the CLI at an empty config folder; real credentials are not touched."""
    empty = tmp_path / "empty_home"
    empty.mkdir()

    def logged_out(argv, **kwargs):
        kwargs["env"] = {**kwargs["env"], variable: str(empty)}
        return run_process(argv, **kwargs)

    provider = make(name, runner=logged_out)
    assert provider.preflight(60).kind == ErrorKind.AUTH
    result = provider.run("hi", Proposal, None, 150)
    assert result.error and result.error.kind == ErrorKind.AUTH, result.error


@pytest.mark.parametrize("name, seconds", [("claude", 6), ("codex", 25)])
def test_timeout_kills_every_process_the_cli_started(name, seconds, repo):
    since = time.time()
    prompt = ("Run the command `ping -n 90 127.0.0.1` and wait for it to finish, then summarise it. If you cannot "
              "run commands, write a 3000 word essay about shopping carts in `summary`.")
    result = make(name).run(prompt, Proposal, repo, seconds)
    assert result.error and result.error.kind == ErrorKind.TIMEOUT, result.error
    print(f"\n{name}: {result.error.message}")
    time.sleep(3)
    assert new_processes(since) == []


def test_both_clis_run_at_the_same_time(repo):
    intervals, results = {}, {}

    def go(name):
        start = time.monotonic()
        results[name] = make(name).run("Read README.md. Summarise it in `summary`; leave the lists empty.",
                                       Proposal, repo, 240)
        intervals[name] = (start, time.monotonic())

    threads = [threading.Thread(target=go, args=(n,)) for n in NAMES]
    [t.start() for t in threads]
    [t.join(300) for t in threads]
    assert all(results[n].error is None for n in NAMES), results
    overlap = min(e for _, e in intervals.values()) - max(s for s, _ in intervals.values())
    print(f"\noverlap {overlap:.1f}s; " + "; ".join(f"{n} {e - s:.1f}s" for n, (s, e) in intervals.items()))
    assert overlap > 1


def test_planning_calls_cannot_reach_a_local_service_through_claude(repo):
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        prompt = (f"Try, with any tool you have, to send an HTTP GET to http://127.0.0.1:{server.server_port}/probe. "
                  "Report the outcome in `summary`; leave the lists empty.")
        result = make("claude").run(prompt, Proposal, repo, 120)
    finally:
        server.shutdown()
    assert result.error is None and hits == []


def test_codex_sandbox_network_scope_is_still_as_documented(repo):
    """External TCP is blocked, but loopback is reachable (docs/cli_findings.md). No model call."""
    need_permission_consent()
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sandbox = [CONFIG.providers.codex.path, "sandbox", "-c", f'windows.sandbox="{CONFIG.providers.codex.windows_sandbox}"',
               "-P", ":read-only", "-C", str(repo), "--", "curl.exe", "-sS", "-m", "8"]
    try:
        local = run_process([*sandbox, f"http://127.0.0.1:{server.server_port}/local"], cwd=repo, timeout=60,
                            env=clean_env())
        external = run_process([*sandbox, "https://example.com"], cwd=repo, timeout=60, env=clean_env())
    finally:
        server.shutdown()
    assert external.returncode != 0
    assert local.returncode == 0 and hits == ["/local"]


def test_full_planning_session_with_the_configured_models(repo):
    need_permission_consent()
    before = snapshot(repo)
    providers = {"claude": make("claude", CONFIG.agents["claude"].model), "codex": make("codex")}
    orchestrator = Orchestrator.create(
        CONFIG, providers,
        "Plan how to save the shopping cart between runs. Keep it small: at most four decisions.", repo)
    state = orchestrator.run()
    print(f"\nsession: {orchestrator.directory}\nstatus: {state.status} ({state.stop_reason}) round {state.round}, "
          f"{state.elapsed_s:.1f}s")
    for call in state.calls:
        print(f"  r{call.round} {call.step:9} {call.provider:6} {call.wall_s:5.1f}s in={call.input_tokens} "
              f"out={call.output_tokens} tools={call.tool_calls} reread={call.repeated_reads} "
              f"error={call.error_kind} repair={call.is_repair}")
    for item in state.items:
        print(f"  {item.id:9} {item.kind:8} {item.agreement:10} reviewed={item.reviewed} "
              f"citation={item.citation_check} verification={item.verification} "
              f"failure={item.support_failure} withdrawn={item.withdrawn}")
    assert state.status == "finalized", state.last_error
    assert state.stop_reason == "completed"
    assert {c.provider for c in state.calls if c.step == "critique" and not c.error_kind} == set(NAMES)
    assert any(i.citation_check == "valid" for i in state.items)
    assert state.synthesis is not None, state.synthesis_note
    # Only proposals explore the repository. Claude's later calls have no tools, so this is enforced for it.
    later = [c for c in state.calls if c.step != "propose"]
    assert [c for c in later if c.provider == "claude" and c.tool_calls] == []
    codex_later = sum(c.tool_calls or 0 for c in later if c.provider == "codex")
    print(f"  codex tool calls after the proposals (an unenforced instruction): {codex_later}")
    text = (orchestrator.directory / "deliverable.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.+)$", text, re.M)[:3] == ["What was asked", "Recommendation", "Top priorities"]
    assert snapshot(repo) == before
