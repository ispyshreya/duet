import json
import os

import pytest
from pydantic import BaseModel, ConfigDict

from duet.providers.base import ErrorKind
from duet.providers.codex_cli import CodexCLI
from fakes import FakeRunner, codex_failed, codex_ok, lines


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: bool
    note: str


GOOD = json.dumps({"verdict": True, "note": "café ✓"})


def run(runner, cwd, prompt="the prompt", exe="codex.exe"):
    return CodexCLI(exe, model="gpt-test", runner=runner).run(prompt, Answer, cwd, 30)


def ok_runner(**kw):
    return FakeRunner(stdout=codex_ok(GOOD), last_message=GOOD, **kw)


def pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_runs_isolated_and_read_only_with_the_prompt_only_on_stdin(tmp_path):
    runner = ok_runner()
    hostile = 'x" --sandbox danger-full-access'
    run(runner, tmp_path, prompt=hostile)
    call = runner.calls[0]
    argv = call["argv"]
    assert argv[:2] == ["codex.exe", "exec"] and argv[-1] == "-"
    assert pairs(argv, "--sandbox") == ["read-only"] and pairs(argv, "-C") == [str(tmp_path)]
    for flag in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                 "--strict-config"):
        assert flag in argv
    assert set(pairs(argv, "-c")) >= {
        'windows.sandbox="elevated"', 'approval_policy="never"', 'web_search="disabled"',
        "project_doc_max_bytes=0", "skills.include_instructions=false", "skills.bundled.enabled=false",
        "shell_environment_policy.ignore_default_excludes=false"}
    assert set(pairs(argv, "--disable")) >= {
        "apps", "plugins", "hooks", "multi_agent", "skill_search", "browser_use", "browser_use_external",
        "computer_use", "image_generation", "in_app_browser"}
    assert pairs(argv, "-m") == ["gpt-test"]
    assert not any(a.startswith("--dangerously") or a == "--trust" for a in argv)
    assert call["stdin"] == hostile and not any(hostile in a for a in argv)
    assert call["schema"] == Answer.model_json_schema()


def test_child_environment_has_no_api_key_and_can_find_the_bundled_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    (tmp_path / "bin" / "codex-path").mkdir(parents=True)
    runner = ok_runner()
    run(runner, tmp_path, exe=str(tmp_path / "bin" / "codex.exe"))
    env = runner.calls[0]["env"]
    assert "OPENAI_API_KEY" not in env
    assert env["PATH"].split(os.pathsep)[0] == str(tmp_path / "bin" / "codex-path")


def test_scratch_files_stay_out_of_the_repo_and_are_removed(tmp_path):
    runner = ok_runner()
    run(runner, tmp_path)
    argv = runner.calls[0]["argv"]
    for path in pairs(argv, "-o") + pairs(argv, "--output-schema"):
        assert str(tmp_path) != os.path.dirname(path) and not os.path.exists(path)
    assert list(tmp_path.iterdir()) == []


def test_without_a_repo_it_works_in_an_empty_directory():
    runner = ok_runner()
    result = run(runner, None)
    call = runner.calls[0]
    assert result.error is None and call["cwd_listing"] == [] and not call["cwd"].exists()


def test_success_uses_the_final_message_and_reports_no_cost(tmp_path):
    result = run(ok_runner(), tmp_path)
    assert result.error is None and result.parsed == Answer(verdict=True, note="café ✓")
    m = result.metrics
    assert (m.input_tokens, m.cached_input_tokens, m.output_tokens, m.reasoning_tokens) == (500, 300, 40, 10)
    assert (m.cost_usd, m.model, m.wall_s) == (None, "gpt-test", 1.5)


def test_falls_back_to_the_last_agent_message_without_an_output_file(tmp_path):
    result = run(FakeRunner(stdout=codex_ok(GOOD)), tmp_path)
    assert result.parsed.verdict is True


def test_noise_on_stderr_and_a_rejected_patch_do_not_fail_a_good_run(tmp_path):
    rejected = {"type": "file_change", "status": "failed"}
    runner = FakeRunner(stdout=codex_ok(GOOD, extra_items=[rejected]), last_message=GOOD,
                        stderr="ERROR codex_core::tools::router: patch rejected: 401 usage limit")
    assert run(runner, tmp_path).error is None


@pytest.mark.parametrize("item", [
    {"type": "file_change", "status": "completed"},
    {"type": "mcp_tool_call", "status": "completed"},
    {"type": "web_search"},
])
def test_refuses_output_if_a_write_or_external_tool_ran(tmp_path, item):
    result = run(FakeRunner(stdout=codex_ok(GOOD, extra_items=[item]), last_message=GOOD), tmp_path)
    assert result.parsed is None and result.error.kind == ErrorKind.CONFIG


@pytest.mark.parametrize("message, kind", [
    ("unexpected status 401 Unauthorized: Missing bearer or basic authentication", ErrorKind.AUTH),
    ("You've hit your usage limit. Try again later.", ErrorKind.USAGE_LIMIT),
    ("exceeded retry limit, last status: 429 Too Many Requests", ErrorKind.USAGE_LIMIT),
    ('{"error":{"code":"invalid_json_schema","type":"invalid_request_error"}}', ErrorKind.CONFIG),
    ("The 'x' model is not supported when using Codex with a ChatGPT account.", ErrorKind.CONFIG),
    ("stream disconnected before completion", ErrorKind.OTHER),
])
def test_classifies_failed_turns(tmp_path, message, kind):
    result = run(FakeRunner(stdout=codex_failed(message), returncode=1), tmp_path)
    assert result.error.kind == kind and result.metrics.input_tokens is None


def test_transient_errors_before_a_completed_turn_are_ignored(tmp_path):
    out = lines({"type": "error", "message": "Reconnecting... 2/5 (401 Unauthorized)"}) + codex_ok(GOOD)
    assert run(FakeRunner(stdout=out, last_message=GOOD), tmp_path).error is None


@pytest.mark.parametrize("stderr, kind", [
    ("Error loading config.toml: unknown configuration field `x` in -c/--config override", ErrorKind.CONFIG),
    ("error: unexpected argument '--nope' found", ErrorKind.CONFIG),
    ("Not logged in", ErrorKind.AUTH),
])
def test_classifies_startup_failures_from_stderr(tmp_path, stderr, kind):
    assert run(FakeRunner(stderr=stderr, returncode=1), tmp_path).error.kind == kind


@pytest.mark.parametrize("answer", ["not json", '{"verdict": "yes", "note": "n"}', ""])
def test_bad_final_answer_is_malformed_and_keeps_the_text(tmp_path, answer):
    result = run(FakeRunner(stdout=codex_ok(answer), last_message=answer), tmp_path)
    assert result.error.kind == ErrorKind.MALFORMED and result.parsed is None and result.text == answer
    assert result.metrics.input_tokens == 500


def test_timeout_and_launch_failure_are_distinct(tmp_path):
    assert run(FakeRunner(returncode=15, timed_out=True), tmp_path).error.kind == ErrorKind.TIMEOUT
    missing = FakeRunner(returncode=None, launch_error="not found: codex.exe")
    assert run(missing, tmp_path).error.kind == ErrorKind.CONFIG


@pytest.mark.parametrize("reply, kind", [
    (dict(stdout="Logged in using ChatGPT\n"), None),
    (dict(stderr="Logged in using ChatGPT\n"), None),
    (dict(stderr="Not logged in\n", returncode=1), ErrorKind.AUTH),
    (dict(stdout="Logged in using an API key - sk-...\n"), ErrorKind.CONFIG),
    (dict(returncode=None, launch_error="not found"), ErrorKind.CONFIG),
])
def test_preflight_requires_a_chatgpt_login(reply, kind):
    runner = FakeRunner(**reply)
    error = CodexCLI("codex.exe", runner=runner).preflight(10)
    assert (error.kind if error else None) == kind
    assert runner.calls[0]["argv"] == ["codex.exe", "login", "status"]
    assert error is None or "sk-" not in error.message


def command(text, exit_code=0):
    return {"type": "command_execution", "command": text, "exit_code": exit_code, "status": "completed"}


def test_reports_commands_and_the_file_names_in_them(tmp_path):
    shell = '"C:\\Program Files\\pwsh.exe" -NoProfile -Command'
    items = [command(f"{shell} 'rg -n \"^\" PROJECT_STATUS.md workflows/evaluation.md'"),
             command(f"{shell} \"Get-Content -LiteralPath 'src\\cli.py' | Select-Object -First 5\""),
             command(f"{shell} 'rg --files'", exit_code=1)]
    m = run(FakeRunner(stdout=codex_ok(GOOD, extra_items=items), last_message=GOOD), tmp_path).metrics
    assert m.tool_calls == 3
    assert {"PROJECT_STATUS.md", "workflows/evaluation.md"} <= set(m.read_paths)
    assert "src\\cli.py" in m.read_paths  # folders are kept, so the orchestrator can resolve it


def test_a_call_without_commands_reports_zero(tmp_path):
    assert run(ok_runner(), tmp_path).metrics.tool_calls == 0
