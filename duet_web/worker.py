"""The subprocess that runs one session: `python -m duet_web.worker <session-id> --sessions-dir <dir>`.

It only loops `Orchestrator.step()` and reports what it is doing; all orchestration stays in the engine.
Pause and finalize requests arrive through control.json and are honoured between steps, so calls in
flight always finish. Immediate stop is done by the backend killing this process tree.
"""
from __future__ import annotations

import argparse
import importlib
import os
import re
import sys
import time
import traceback
from pathlib import Path

from duet import acl
from duet.config import Config
from duet.orchestrator import Orchestrator

from duet_web import files, locking

SESSION_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
EXIT_LOCK_HELD, EXIT_BAD_INPUT = 3, 4
USER_FINALIZE = "finalized by user"


def load_providers(config: Config, factory_spec: str | None):
    if factory_spec:
        if os.environ.get("DUET_WEB_TESTING") != "1":
            raise SystemExit("--provider-factory is only honoured when DUET_WEB_TESTING=1")
        module, _, name = factory_spec.partition(":")
        return getattr(importlib.import_module(module), name)(config)
    from duet.cli import default_providers
    return default_providers(config)


def run(directory: Path, config: Config, providers, command: str) -> str:
    """Returns why the worker ended: paused, completed, finalized, error."""
    session_id = directory.name
    orchestrator = Orchestrator.load(config, providers, session_id)
    state = orchestrator.state
    while True:
        if state.status == "finalized":
            return "completed"
        wanted = "finalize" if command == "finalize" else files.control_command(directory)
        if wanted == "finalize":
            files.update_worker(directory, phase="finalizing", step=state.step, round=state.round, waiting_on=[])
            orchestrator.finalize(USER_FINALIZE)
            return "finalized"
        if wanted == "pause":
            return "paused"
        files.update_worker(directory, phase="running", step=state.step, round=state.round,
                            waiting_on=orchestrator.active_agents())
        state = orchestrator.step()
        if state.status == "error":
            return "error"
        files.update_worker(directory, phase="between_steps", step=state.step, round=state.round, waiting_on=[])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m duet_web.worker")
    parser.add_argument("session")
    parser.add_argument("--sessions-dir", required=True)
    parser.add_argument("--command", choices=("run", "finalize"), default="run")
    parser.add_argument("--provider-factory", default=None, help="testing only")
    args = parser.parse_args(argv)
    if not SESSION_ID.match(args.session):
        print("not a session id", file=sys.stderr)
        return EXIT_BAD_INPUT
    directory = Path(args.sessions_dir).resolve() / args.session
    raw = files.read_json(directory / files.CONFIG)
    if raw is None:
        print("session has no config.json: it was not created by the web interface", file=sys.stderr)
        return EXIT_BAD_INPUT
    config = Config.model_validate(raw)
    config.session.dir = directory.parent
    if config.providers.codex is not None:
        config.providers.codex.accept_acl_changes = False  # consent is only ever given explicitly, in the UI
    token = locking.acquire(directory, args.session)
    if token is None:
        print("another worker holds this session", file=sys.stderr)
        return EXIT_LOCK_HELD
    pid, created = locking.own_identity()
    try:
        files.update_worker(directory, pid=pid, create_time=created, command=args.command, phase="starting",
                            exit_reason=None, error=None, started=time.time())
        if message := _consent_missing(config, directory, args.command):
            files.update_worker(directory, phase="exited", exit_reason="error", error=message)
            print(message, file=sys.stderr)
            return 1
        providers = load_providers(config, args.provider_factory)
        reason = run(directory, config, providers, args.command)
        files.update_worker(directory, phase="exited", exit_reason=reason, waiting_on=[])
        return 0
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised as a failure exit code
        traceback.print_exc()
        files.update_worker(directory, phase="exited", exit_reason="crashed", error=f"{type(exc).__name__}: {exc}"[:500])
        return 1
    finally:
        locking.release(directory, token)


def codex_needed(config: Config, command: str) -> bool:
    """Running steps may call any agent. Finalizing calls a model only for the optional synthesis."""
    if command == "run":
        return acl.uses_codex(config)
    agent = config.synthesis.agent or next(iter(config.agents))
    return config.synthesis.enabled and config.agents[agent].provider == "codex"


def _consent_missing(config: Config, directory: Path, command: str) -> str | None:
    state = files.read_json(directory / "state.json") or {}
    if codex_needed(config, command) and acl.is_pending(config, state.get("repo")):
        return "Codex permission changes have not been acknowledged for this repository"
    return None


if __name__ == "__main__":
    sys.exit(main())
