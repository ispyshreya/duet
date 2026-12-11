"""Claude Code CLI adapter (claude -p). Flags verified in docs/cli_findings.md."""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel

from duet.proc import clean_env

from .base import (ErrorKind, Metrics, Provider, ProviderError, Result, failure, json_events, validated,
                   working_directory)

READ_TOOLS = ("Read", "Glob", "Grep")
_STRUCTURED_TOOL = "StructuredOutput"
_ISOLATION = ("--restricted", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands")
_AUTH = re.compile(r"not logged in|/login|authenticat|invalid api key|oauth|\b401\b", re.IGNORECASE)
_USAGE = re.compile(r"(usage|rate|session|weekly|5-hour) limit|hit your .{0,30}limit|quota exceeded|"
                    r"insufficient quota", re.IGNORECASE)
_CONFIG = re.compile(r"--json-schema|unknown option|unknown argument|selected model", re.IGNORECASE)


class ClaudeCLI(Provider):
    name = "claude"

    def _argv(self, schema: type[BaseModel], tools: tuple[str, ...]) -> list[str]:
        argv = [self.executable, "-p", *_ISOLATION,
                "--tools", ",".join(tools),
                "--permission-mode", "dontAsk", "--permission-prompts", "none",
                "--no-session-persistence",
                "--output-format", "stream-json", "--verbose",
                "--json-schema", json.dumps(schema.model_json_schema(), separators=(",", ":"))]
        if self.model:
            argv += ["--model", self.model]
        if self.effort:
            argv += ["--effort", self.effort]
        return argv

    def run(self, prompt: str, schema: type[BaseModel], cwd: Path | str | None, timeout: float) -> Result:
        tools = READ_TOOLS if cwd is not None else ()
        with working_directory(cwd) as workdir:
            proc = self._runner(self._argv(schema, tools), stdin_text=prompt, cwd=workdir, timeout=timeout,
                                env=clean_env())
        metrics = Metrics(wall_s=proc.wall_s, model=self.model)
        if error := self._process_error(proc, metrics):
            return error

        events = json_events(proc.stdout)
        init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
        final = next((e for e in reversed(events) if e.get("type") == "result"), None)
        if final is None:
            message = proc.stderr.strip() or "no result event in the output"
            if _CONFIG.search(message):
                return failure(ErrorKind.CONFIG, message, metrics)
            if proc.returncode and _AUTH.search(message):
                return failure(ErrorKind.AUTH, message, metrics)
            kind = ErrorKind.OTHER if proc.returncode else ErrorKind.MALFORMED
            return failure(kind, message, metrics, proc.stdout[-2000:])

        metrics = self._metrics(final, init, proc.wall_s)
        metrics.tool_calls, metrics.read_paths = self._tool_use(events)
        if violation := self._isolation_violation(init, tools, failed=bool(final.get("is_error"))):
            return failure(ErrorKind.CONFIG, violation, metrics)
        if final.get("is_error") or proc.returncode:
            message = final.get("result") or "; ".join(final.get("errors") or []) or proc.stderr.strip()
            return failure(self._classify(final, events, message), message or "run failed", metrics)
        structured = final.get("structured_output")
        if structured is None:
            return failure(ErrorKind.MALFORMED, "no structured output in the result", metrics,
                           final.get("result") or "")
        return validated(json.dumps(structured, ensure_ascii=False), schema, metrics)

    @staticmethod
    def _tool_use(events: list[dict]) -> tuple[int, list[str]]:
        """Tool calls (not counting the structured-output tool) and the file or folder paths they named."""
        calls = [block for e in events if e.get("type") == "assistant"
                 for block in e.get("message", {}).get("content", [])
                 if block.get("type") == "tool_use" and block.get("name") != _STRUCTURED_TOOL]
        paths = [str((b.get("input") or {}).get("file_path") or (b.get("input") or {}).get("path") or "")
                 for b in calls]
        return len(calls), list(dict.fromkeys(p for p in paths if p))

    @staticmethod
    def _isolation_violation(init: dict | None, tools: tuple[str, ...], failed: bool) -> str | None:
        """The CLI reports its own setup; refuse the answer unless it matches what we asked for."""
        if init is None:
            return None if failed else "no init event, so isolation cannot be confirmed"
        extra = set(init.get("tools", [])) - set(tools) - {_STRUCTURED_TOOL}
        if extra:
            return f"isolation check failed: unexpected tools {sorted(extra)}"
        if init.get("mcp_servers"):
            return "isolation check failed: MCP servers are loaded"
        if init.get("apiKeySource") != "none":
            return f"isolation check failed: an API key is in use ({init.get('apiKeySource')})"
        if init.get("permissionMode") != "dontAsk":
            return f"isolation check failed: permission mode is {init.get('permissionMode')}"
        return None

    @staticmethod
    def _classify(final: dict, events: list[dict], message: str) -> ErrorKind:
        status = final.get("api_error_status")
        retries = {e.get("error") for e in events if e.get("subtype") == "api_retry"}
        rejected = any(e.get("type") == "rate_limit_event"
                       and e.get("rate_limit_info", {}).get("status") == "rejected" for e in events)
        if rejected or status == 429 or "rate_limit" in retries or _USAGE.search(message or ""):
            return ErrorKind.USAGE_LIMIT
        if status in (401, 403) or "authentication_failed" in retries or _AUTH.search(message or ""):
            return ErrorKind.AUTH
        if status == 404:
            return ErrorKind.CONFIG
        return ErrorKind.OTHER

    def _metrics(self, final: dict, init: dict | None, wall_s: float) -> Metrics:
        usage = final.get("usage") or {}
        by_model = final.get("modelUsage") or {}
        model = (max(by_model, key=lambda m: by_model[m].get("outputTokens", 0)) if by_model
                 else (init or {}).get("model") or self.model)
        parts = [usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
        total_in = sum(p for p in parts if p is not None) if any(p is not None for p in parts) else None
        total_out = usage.get("output_tokens")
        cost = final.get("total_cost_usd")
        # A run that never reached the API reports zeros; that is "unavailable", not zero.
        if not total_in and not total_out:
            return Metrics(wall_s, cost_usd=cost or None, cost_is_estimate=bool(cost), model=model)
        return Metrics(wall_s, input_tokens=total_in, cached_input_tokens=usage.get("cache_read_input_tokens"),
                       output_tokens=total_out,
                       reasoning_tokens=(usage.get("output_tokens_details") or {}).get("thinking_tokens"),
                       cost_usd=cost, cost_is_estimate=cost is not None, model=model, raw_usage=usage)

    def preflight(self, timeout: float) -> ProviderError | None:
        with working_directory(None) as workdir:
            proc = self._runner([self.executable, "auth", "status", "--json"], stdin_text="", cwd=workdir,
                                timeout=timeout, env=clean_env())
        if proc.launch_error or proc.timed_out:
            return ProviderError(ErrorKind.CONFIG, f"claude CLI unavailable: {proc.launch_error or 'timed out'}")
        try:
            status = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return ProviderError(ErrorKind.CONFIG, "could not read `claude auth status` output")
        if not status.get("loggedIn"):
            return ProviderError(ErrorKind.AUTH, "Claude CLI is not logged in; run `claude auth login`")
        if status.get("authMethod") != "claude.ai":
            return ProviderError(ErrorKind.CONFIG, "Claude CLI is not using a claude.ai subscription login "
                                                   f"(authMethod={status.get('authMethod')})")
        return None
