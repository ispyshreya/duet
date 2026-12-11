"""Codex's Windows sandbox changes filesystem permissions. Warn once per repository and require consent."""
from __future__ import annotations

import json
import warnings
from datetime import datetime, timezone
from pathlib import Path

from duet.config import Config
from duet.state import atomic_write

ACK_FILE = "acl_acknowledged.json"  # inside the sessions folder, which git ignores
NO_REPOSITORY = "(no repository)"
WARNING = (
    "WARNING: Codex's Windows sandbox changes filesystem permissions. Running Codex adds access entries for "
    "its sandbox account to the directory it works in and to folders in your user profile, including folders "
    "that hold CLI credentials. The entries persist after duet exits and duet does not remove them. That "
    "account can then read those files. Details and remediation options: docs/cli_findings.md, section 6."
)


class AclWarning(UserWarning):
    pass


def _key(repo: Path | str | None) -> str:
    return NO_REPOSITORY if repo is None else str(Path(repo).expanduser().resolve()).casefold()


def _load(config: Config) -> dict:
    try:
        stored = json.loads((config.session.dir / ACK_FILE).read_text(encoding="utf-8"))
        return stored if isinstance(stored, dict) else {}
    except (OSError, ValueError):
        return {}


def uses_codex(config: Config) -> bool:
    return any(agent.provider == "codex" for agent in config.agents.values())


def is_pending(config: Config, repo: Path | str | None) -> bool:
    if not uses_codex(config):
        return False  # nothing here changes permissions
    return _key(repo) not in _load(config)


def acknowledge(config: Config, repo: Path | str | None) -> None:
    stored = _load(config)
    stored[_key(repo)] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    config.session.dir.mkdir(parents=True, exist_ok=True)
    atomic_write(config.session.dir / ACK_FILE, json.dumps(stored, indent=1))


def require(config: Config, repo: Path | str | None) -> str | None:
    """None if Codex may run for this repository, otherwise why not."""
    if not is_pending(config, repo):
        return None
    if config.providers.codex is not None and config.providers.codex.accept_acl_changes:
        warnings.warn(WARNING, AclWarning, stacklevel=2)
        acknowledge(config, repo)
        return None
    return (f"{WARNING} Not acknowledged for this repository: call duet.acl.acknowledge(), run "
            "`python -m duet` in a terminal and type yes, or set accept_acl_changes = true in your config.toml.")
