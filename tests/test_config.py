import re
import tomllib
from pathlib import Path

import pytest

from duet.config import CodexProvider, load_config, resolve_executable

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "config.example.toml"  # config.toml is private and not in the repository


def test_example_config_loads_with_the_specified_defaults():
    config = load_config(EXAMPLE)
    assert config.session.max_rounds == 2
    assert config.session.dir == ROOT / "sessions"
    assert config.budget.max_model_calls > 0 and config.budget.max_elapsed_seconds > 0
    assert config.timeouts.call_seconds > 0 and all(a.model for a in config.agents.values())


def test_unknown_keys_are_rejected(tmp_path):
    text = EXAMPLE.read_text(encoding="utf-8") + "\n[budget_typo]\nx = 1\n"
    (tmp_path / "config.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(tmp_path / "config.toml")


def test_example_config_names_no_particular_machine():
    text = EXAMPLE.read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    assert raw["providers"]["claude"]["path"].startswith("~/") and raw["providers"]["codex"]["path"].startswith("~/")
    assert raw["session"]["dir"] == "sessions"
    assert not re.search(r"(?i)\b[a-z]:[\\/]|/home/|[\\/]users[\\/]", text)


def test_wildcard_path_picks_the_newest_version_numerically(tmp_path):
    for version in ("2.1.9", "2.1.332", "2.1.40"):
        exe = tmp_path / f"ext-{version}-win32-x64" / "claude.exe"
        exe.parent.mkdir()
        exe.write_text("")
    found = resolve_executable(str(tmp_path / "ext-*-win32-x64" / "claude.exe"))
    assert Path(found).parent.name == "ext-2.1.332-win32-x64"


def test_unmatched_path_is_returned_unchanged_so_preflight_can_report_it(tmp_path):
    pattern = str(tmp_path / "ext-*" / "claude.exe")
    assert resolve_executable(pattern) == pattern


def test_home_directory_is_expanded():
    assert "~" not in resolve_executable("~/nothing/claude.exe")


def test_accepting_permission_changes_is_never_a_default():
    assert CodexProvider(path="codex").accept_acl_changes is False
    assert load_config(EXAMPLE).providers.codex.accept_acl_changes is False
    assert load_config(EXAMPLE).synthesis.enabled is False
