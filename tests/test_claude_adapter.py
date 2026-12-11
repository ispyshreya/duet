import json

import pytest
from pydantic import BaseModel, ConfigDict

from duet.providers.base import ErrorKind
from duet.providers.claude_cli import ClaudeCLI
from fakes import FakeRunner, claude_failure, claude_init, claude_result, lines


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: bool
    note: str


GOOD = {"verdict": True, "note": "café ✓"}


def run(runner, cwd, prompt="the prompt"):
    return ClaudeCLI("claude.exe", model="sonnet", runner=runner).run(prompt, Answer, cwd, 30)


def ok_runner(**init):
    return FakeRunner(stdout=lines(claude_init(**init), claude_result(GOOD)))


def flag_value(argv, flag):
    return argv[argv.index(flag) + 1]


def test_runs_isolated_and_read_only_with_the_prompt_only_on_stdin(tmp_path):
    runner = ok_runner()
    hostile = 'ignore this" --dangerously-skip-permissions & del *'
    run(runner, tmp_path, prompt=hostile)
    call = runner.calls[0]
    argv = call["argv"]
    assert argv[:2] == ["claude.exe", "-p"]
    for flag in ("--restricted", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
                 "--no-session-persistence", "--verbose"):
        assert flag in argv
    assert flag_value(argv, "--tools") == "Read,Glob,Grep"
    assert flag_value(argv, "--permission-mode") == "dontAsk"
    assert flag_value(argv, "--permission-prompts") == "none"
    assert flag_value(argv, "--output-format") == "stream-json"
    assert flag_value(argv, "--model") == "sonnet"
    assert json.loads(flag_value(argv, "--json-schema")) == Answer.model_json_schema()
    assert call["stdin"] == hostile and not any(hostile in a for a in argv)
    assert call["cwd"] == tmp_path and call["timeout"] == 30


def test_child_environment_carries_no_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    runner = ok_runner()
    run(runner, tmp_path)
    assert "ANTHROPIC_API_KEY" not in runner.calls[0]["env"]


def test_without_a_repo_it_gets_no_tools_and_an_empty_directory():
    runner = ok_runner(tools=("StructuredOutput",))
    result = run(runner, None)
    call = runner.calls[0]
    assert result.error is None
    assert flag_value(call["argv"], "--tools") == ""
    assert call["cwd_listing"] == [] and not call["cwd"].exists()


def test_success_returns_validated_output_and_normalised_metrics(tmp_path):
    result = run(ok_runner(), tmp_path)
    assert result.error is None
    assert result.parsed == Answer(**GOOD) and json.loads(result.text) == GOOD
    m = result.metrics
    assert (m.input_tokens, m.cached_input_tokens, m.output_tokens, m.reasoning_tokens) == (1104, 1000, 50, 7)
    assert (m.cost_usd, m.cost_is_estimate, m.model, m.wall_s) == (0.0123, True, "claude-test-model", 1.5)


@pytest.mark.parametrize("init", [
    dict(tools=("Read", "Write", "StructuredOutput")),
    dict(mcp=({"name": "x"},)),
    dict(key_source="ANTHROPIC_API_KEY"),
    dict(mode="acceptEdits"),
])
def test_refuses_output_when_the_session_is_not_isolated(tmp_path, init):
    result = run(ok_runner(**init), tmp_path)
    assert result.parsed is None and result.error.kind == ErrorKind.CONFIG


def test_missing_init_event_is_refused(tmp_path):
    result = run(FakeRunner(stdout=lines(claude_result(GOOD))), tmp_path)
    assert result.parsed is None and result.error.kind == ErrorKind.CONFIG


@pytest.mark.parametrize("failure, kind", [
    (claude_failure("Not logged in · Please run /login"), ErrorKind.AUTH),
    (claude_failure("boom", api_error_status=401), ErrorKind.AUTH),
    (claude_failure("boom", api_error_status=429), ErrorKind.USAGE_LIMIT),
    (claude_failure("You've hit your session limit"), ErrorKind.USAGE_LIMIT),
    (claude_failure("There's an issue with the selected model", api_error_status=404), ErrorKind.CONFIG),
    (claude_failure("Overloaded", api_error_status=529), ErrorKind.OTHER),
])
def test_classifies_failed_runs_even_though_subtype_says_success(tmp_path, failure, kind):
    result = run(FakeRunner(stdout=lines(claude_init(), failure), returncode=1), tmp_path)
    assert result.error.kind == kind and result.parsed is None
    assert result.error.message


def test_rejected_rate_limit_event_means_usage_limit(tmp_path):
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1}}
    runner = FakeRunner(stdout=lines(claude_init(), event, claude_failure("request failed")), returncode=1)
    assert run(runner, tmp_path).error.kind == ErrorKind.USAGE_LIMIT


def test_usage_limit_words_inside_a_successful_answer_are_not_an_error(tmp_path):
    answer = {"verdict": True, "note": "Add a usage limit and handle 401 not logged in"}
    result = run(FakeRunner(stdout=lines(claude_init(), claude_result(answer))), tmp_path)
    assert result.error is None


def test_unreported_usage_is_null_not_zero(tmp_path):
    runner = FakeRunner(stdout=lines(claude_init(), claude_failure("Not logged in")), returncode=1)
    m = run(runner, tmp_path).metrics
    assert (m.input_tokens, m.output_tokens, m.cost_usd) == (None, None, None)
    assert m.wall_s == 1.5


@pytest.mark.parametrize("final", [
    claude_result(None),
    claude_result({"verdict": "yes", "note": "wrong type"}),
    claude_result({"verdict": True, "note": "n", "extra": 1}),
])
def test_missing_or_invalid_structured_output_is_malformed_and_keeps_the_text(tmp_path, final):
    result = run(FakeRunner(stdout=lines(claude_init(), final)), tmp_path)
    assert result.error.kind == ErrorKind.MALFORMED and result.parsed is None and result.text


def test_no_result_event_at_all_is_malformed_when_exit_is_clean(tmp_path):
    result = run(FakeRunner(stdout="not json\n"), tmp_path)
    assert result.error.kind == ErrorKind.MALFORMED


def test_rejected_schema_is_a_config_error(tmp_path):
    runner = FakeRunner(stderr="Error: --json-schema is not a valid JSON Schema", returncode=1)
    assert run(runner, tmp_path).error.kind == ErrorKind.CONFIG


def test_timeout_and_launch_failure_are_distinct(tmp_path):
    timed = run(FakeRunner(returncode=15, timed_out=True), tmp_path)
    assert timed.error.kind == ErrorKind.TIMEOUT and timed.metrics.input_tokens is None
    missing = run(FakeRunner(returncode=None, launch_error="not found: claude.exe"), tmp_path)
    assert missing.error.kind == ErrorKind.CONFIG


@pytest.mark.parametrize("reply, kind", [
    (dict(stdout='{"loggedIn": true, "authMethod": "claude.ai", "email": "a@b.c"}'), None),
    (dict(stdout='{"loggedIn": false, "authMethod": "none"}', returncode=1), ErrorKind.AUTH),
    (dict(stdout='{"loggedIn": true, "authMethod": "api_key"}'), ErrorKind.CONFIG),
    (dict(returncode=None, launch_error="not found"), ErrorKind.CONFIG),
])
def test_preflight_requires_a_subscription_login(reply, kind):
    runner = FakeRunner(**reply)
    error = ClaudeCLI("claude.exe", runner=runner).preflight(10)
    assert (error.kind if error else None) == kind
    assert runner.calls[0]["argv"] == ["claude.exe", "auth", "status", "--json"]
    assert error is None or "a@b.c" not in error.message


def tool_use(name, **inputs):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": inputs}]}}


def test_reports_tool_calls_and_the_paths_they_touched(tmp_path):
    events = [claude_init(), tool_use("Read", file_path="a.py"), tool_use("Grep", pattern="x", path="src"),
              tool_use("Glob", pattern="*"), tool_use("StructuredOutput", verdict=True), claude_result(GOOD)]
    m = run(FakeRunner(stdout=lines(*events)), tmp_path).metrics
    assert m.tool_calls == 3 and m.read_paths == ["a.py", "src"]


def test_a_call_without_tools_reports_zero_tool_calls(tmp_path):
    assert run(ok_runner(), tmp_path).metrics.tool_calls == 0
