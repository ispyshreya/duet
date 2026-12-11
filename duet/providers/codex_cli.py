"""Codex CLI adapter (codex exec). Flags verified in docs/cli_findings.md."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel

from duet.proc import clean_env, run_process

from .base import (ErrorKind, Metrics, Provider, ProviderError, Result, failure, json_events, validated,
                   working_directory)

_CONFIG_OVERRIDES = ('approval_policy="never"', 'web_search="disabled"', "project_doc_max_bytes=0",
                     "skills.include_instructions=false", "skills.bundled.enabled=false",
                     "shell_environment_policy.ignore_default_excludes=false")
_DISABLED = ("apps", "plugins", "hooks", "multi_agent", "skill_search", "browser_use", "browser_use_external",
             "computer_use", "image_generation", "in_app_browser")
_PATH_LIKE = re.compile(r"[\w./\\:-]+\.\w{1,8}")  # a token that looks like a file name, with its folders
_AUTH = re.compile(r"\b401\b|unauthorized|not logged in|authenticat|refresh token|codex login", re.IGNORECASE)
_USAGE = re.compile(r"usage[ _]limit|rate[ _]limit|\b429\b|quota|hit your .{0,30}limit", re.IGNORECASE)
_CONFIG = re.compile(r"invalid_json_schema|invalid_request_error|model is not supported|unknown configuration|"
                     r"unknown feature|error loading config|unexpected argument|sandbox failed", re.IGNORECASE)


class CodexCLI(Provider):
    name = "codex"

    def __init__(self, executable: str, model: str | None = None, runner=run_process,
                 windows_sandbox: str = "elevated", effort: str | None = None):
        super().__init__(executable, model, runner, effort)
        self.windows_sandbox = windows_sandbox

    def _argv(self, workdir: Path, schema_file: Path, output_file: Path) -> list[str]:
        argv = [self.executable, "exec", "--json", "--sandbox", "read-only", "-C", str(workdir), "--ephemeral",
                "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "--strict-config",
                "-c", f'windows.sandbox="{self.windows_sandbox}"']
        for override in _CONFIG_OVERRIDES:
            argv += ["-c", override]
        for feature in _DISABLED:
            argv += ["--disable", feature]
        if self.model:
            argv += ["-m", self.model]
        if self.effort:
            argv += ["-c", f'model_reasoning_effort="{self.effort}"']
        return argv + ["--output-schema", str(schema_file), "-o", str(output_file), "-"]

    def _env(self) -> dict[str, str]:
        env = clean_env()
        bundled = Path(self.executable).parent / "codex-path"  # ships ripgrep
        if bundled.is_dir():
            key = next((k for k in env if k.upper() == "PATH"), "PATH")
            env[key] = f"{bundled}{os.pathsep}{env.get(key, '')}"
        return env

    def run(self, prompt: str, schema: type[BaseModel], cwd: Path | str | None, timeout: float) -> Result:
        with tempfile.TemporaryDirectory(prefix="duet-", ignore_cleanup_errors=True) as name:
            scratch = Path(name)
            schema_file, output_file = scratch / "schema.json", scratch / "last_message.json"
            schema_file.write_text(json.dumps(schema.model_json_schema()), encoding="utf-8")
            with working_directory(cwd, scratch) as workdir:
                proc = self._runner(self._argv(workdir, schema_file, output_file), stdin_text=prompt,
                                    cwd=workdir, timeout=timeout, env=self._env())
            final_file = (output_file.read_text(encoding="utf-8", errors="replace")
                          if output_file.exists() else None)

        metrics = Metrics(wall_s=proc.wall_s, model=self.model)
        if error := self._process_error(proc, metrics):
            return error
        events = json_events(proc.stdout)
        completed = next((e for e in reversed(events) if e.get("type") == "turn.completed"), None)
        failed = next((e for e in reversed(events) if e.get("type") == "turn.failed"), None)
        if completed and (usage := completed.get("usage")):
            metrics = Metrics(proc.wall_s, input_tokens=usage.get("input_tokens"),
                              cached_input_tokens=usage.get("cached_input_tokens"),
                              output_tokens=usage.get("output_tokens"),
                              reasoning_tokens=usage.get("reasoning_output_tokens"),
                              model=self.model, raw_usage=usage)

        items = [e.get("item", {}) for e in events if e.get("type") == "item.completed"]
        commands = [i.get("command", "") for i in items if i.get("type") == "command_execution"]
        metrics.tool_calls = len(commands)
        metrics.read_paths = list(dict.fromkeys(m for c in commands for m in _PATH_LIKE.findall(c)))
        if violation := self._read_only_violation(items):
            return failure(ErrorKind.CONFIG, violation, metrics)
        if failed or completed is None or proc.returncode:
            reported = [e.get("message") for e in events if e.get("type") == "error"]
            message = ((failed or {}).get("error", {}).get("message") or (reported[-1] if reported else None)
                       or proc.stderr.strip()[-500:])
            if not message:
                kind = ErrorKind.OTHER if proc.returncode else ErrorKind.MALFORMED
                return failure(kind, "the turn did not complete", metrics)
            return failure(self._classify(message), message, metrics)

        messages = [i.get("text", "") for i in items if i.get("type") == "agent_message"]
        text = final_file if final_file is not None else (messages[-1] if messages else "")
        return validated(text, schema, metrics)

    @staticmethod
    def _read_only_violation(items: list[dict]) -> str | None:
        for item in items:
            kind = item.get("type")
            if kind == "file_change" and item.get("status") == "completed":
                return "read-only check failed: Codex reports a completed file change"
            if kind in ("mcp_tool_call", "web_search"):
                return f"isolation check failed: Codex used a disabled tool ({kind})"
        return None

    @staticmethod
    def _classify(message: str) -> ErrorKind:
        for pattern, kind in ((_USAGE, ErrorKind.USAGE_LIMIT), (_AUTH, ErrorKind.AUTH),
                              (_CONFIG, ErrorKind.CONFIG)):
            if pattern.search(message):
                return kind
        return ErrorKind.OTHER

    def preflight(self, timeout: float) -> ProviderError | None:
        with working_directory(None) as workdir:
            proc = self._runner([self.executable, "login", "status"], stdin_text="", cwd=workdir,
                                timeout=timeout, env=self._env())
        if proc.launch_error or proc.timed_out:
            return ProviderError(ErrorKind.CONFIG, f"codex CLI unavailable: {proc.launch_error or 'timed out'}")
        report = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode == 0 and "Logged in using ChatGPT" in report:
            return None
        if proc.returncode == 0 and "API key" in report:
            return ProviderError(ErrorKind.CONFIG, "Codex CLI is logged in with an API key; "
                                                   "run `codex login` with a ChatGPT account")
        return ProviderError(ErrorKind.AUTH, "Codex CLI is not logged in; run `codex login`")
