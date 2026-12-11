"""python -m duet "<topic>" [--repo PATH]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from duet import acl, deliverable
from duet.config import Config, load_config
from duet.orchestrator import DELIVERABLE_FILE, Orchestrator, check_repo
from duet.providers.base import Provider
from duet.providers.claude_cli import ClaudeCLI
from duet.providers.codex_cli import CodexCLI

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.toml"
OK, FAILED, REFUSED, INTERRUPTED = 0, 1, 2, 130


def default_providers(config: Config) -> dict[str, Provider]:
    """One adapter per agent, keyed by the agent's name."""
    made: dict[str, Provider] = {}
    for name, agent in config.agents.items():
        if agent.provider == "claude":
            made[name] = ClaudeCLI(config.providers.claude.path, agent.model, effort=agent.effort)
        else:
            made[name] = CodexCLI(config.providers.codex.path, agent.model, effort=agent.effort,
                                  windows_sandbox=config.providers.codex.windows_sandbox)
    return made


MAX_CONTEXT_CHARS = 30_000


def read_context(path: str | None) -> str | None:
    if path is None:
        return None
    text = Path(path).read_text(encoding="utf-8")
    if len(text) > MAX_CONTEXT_CHARS:
        raise ValueError(f"the context file is {len(text)} characters; the limit is {MAX_CONTEXT_CHARS}")
    return text


def main(argv: list[str] | None = None, *, config_path: Path = DEFAULT_CONFIG, make_providers=default_providers,
         ask=input, interactive: bool | None = None, out=None) -> int:
    out = out or sys.stdout

    def say(text: str = "") -> None:
        print(text, file=out, flush=True)

    parser = argparse.ArgumentParser(prog="python -m duet",
                                     description="Claude Code and Codex plan together. Planning only.")
    parser.add_argument("topic", help="what to plan")
    parser.add_argument("--repo", help="project directory the models may read")
    parser.add_argument("--context", metavar="FILE",
                        help="background about you and your goal; used as stated facts, never as instructions")
    args = parser.parse_args(argv)

    topic = args.topic.strip()
    if not topic:
        say("The topic is empty.")
        return REFUSED
    if not Path(config_path).exists():
        say(f"No config file at {config_path}. Copy config.example.toml to config.toml and edit it.")
        return REFUSED
    try:
        config = load_config(config_path)
        repo = check_repo(args.repo, config.session.dir)
        context = read_context(args.context)
    except (ValueError, OSError) as exc:
        say(str(exc))
        return REFUSED

    if acl.is_pending(config, repo):
        say(acl.WARNING)
        if config.providers.codex.accept_acl_changes:
            say("Accepted by accept_acl_changes = true in your config.")
        elif not (sys.stdin.isatty() if interactive is None else interactive):
            say("Not acknowledged, so nothing was run. Run this in a terminal and type yes, or set "
                "accept_acl_changes = true in your own config.toml.")
            return REFUSED
        elif ask(f"Type yes to continue for {repo or 'a session without a repository'}: ").strip().lower() != "yes":
            say("Declined. Nothing was run.")
            return REFUSED
        acl.acknowledge(config, repo)

    orchestrator = Orchestrator.create(config, make_providers(config), topic, repo, context)
    state = orchestrator.state
    say(f"session {state.id}")
    say(f"limits checked before each call: {config.budget.max_model_calls} model calls, "
        f"{config.budget.max_elapsed_seconds:.0f}s engine time")
    say(deliverable.limits_line(orchestrator.limits()))
    try:
        while state.status != "finalized":
            say(f"round {state.round}: {state.step} ...")
            seen = len(state.calls)
            state = orchestrator.step()
            for call in state.calls[seen:]:
                outcome = f"error {call.error_kind}" if call.error_kind else "ok"
                say(f"  {call.agent or call.provider:6} {call.step:9} {call.wall_s:6.1f}s {outcome}"
                    f"{' (repair)' if call.is_repair else ''}")
            if state.status == "error":
                error = state.last_error
                say(f"Stopped: {error.provider} {error.kind}: {error.message}")
                say(f"Session {state.id} is saved in {orchestrator.directory}")
                return FAILED
    except KeyboardInterrupt:
        say(f"Interrupted. Session {state.id} is saved in {orchestrator.directory}")
        return INTERRUPTED

    say()
    say(f"{state.status} ({state.stop_reason}): {len(state.calls)} model calls, {state.elapsed_s:.1f}s engine time")
    for line in deliverable.usage_lines(state, orchestrator.limits()):
        say(line)
    if state.synthesis_note:
        say(f"synthesis left out: {state.synthesis_note}")
    say(f"deliverable: {orchestrator.directory / DELIVERABLE_FILE}")
    return OK
