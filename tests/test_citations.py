import subprocess
import sys

import pytest

from duet.citations import check_citations


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "calc.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("OUTSIDE\n", encoding="utf-8")
    return root


def status(citations, repo, **kw):
    return check_citations(citations, repo, **kw).status


def test_existing_lines_are_valid_and_quoted_with_line_numbers(repo):
    checked = check_citations(["src/calc.py:2-3", "src\\calc.py:1"], repo)
    assert checked.status == "valid" and checked.complete
    assert "2| two\n3| three" in checked.quotes and "1| one" in checked.quotes
    assert "src/calc.py:2-3" in checked.quotes


def test_absolute_path_inside_the_repo_is_accepted(repo):
    assert status([f"{repo / 'src' / 'calc.py'}:1"], repo) == "valid"


def test_no_citations_is_none(repo):
    assert status([], repo) == "none"


@pytest.mark.parametrize("citation", [
    "src/calc.py", "src/calc.py:0", "src/calc.py:4", "src/calc.py:3-2", "src/calc.py:2-9", "src/missing.py:1",
    "src:1", "../outside.txt:1", "src/../../outside.txt:1", "\\\\server\\share\\f.txt:1", "src/calc.py:stream:1",
    "", "src/calc.py:1:5",
])
def test_unresolvable_or_escaping_citations_are_invalid_and_never_quoted(repo, citation):
    checked = check_citations([citation], repo)
    assert checked.status == "invalid" and checked.quotes == "" and not checked.complete


def test_absolute_path_outside_the_repo_is_not_read(repo):
    checked = check_citations([f"{repo.parent / 'outside.txt'}:1"], repo)
    assert checked.status == "invalid" and "OUTSIDE" not in checked.quotes


@pytest.mark.skipif(sys.platform != "win32", reason="uses a Windows junction")
def test_junction_pointing_outside_is_not_followed(repo):
    (repo.parent / "elsewhere").mkdir()
    (repo.parent / "elsewhere" / "f.txt").write_text("OUTSIDE\n", encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "link"), str(repo.parent / "elsewhere")],
                   check=True, capture_output=True)
    checked = check_citations(["link/f.txt:1"], repo)
    assert checked.status == "invalid" and "OUTSIDE" not in checked.quotes


@pytest.mark.parametrize("name", [".env", ".env.local", "config/auth.json", ".ssh/id_rsa", "server.pem",
                                  ".claude/.credentials.json", "secrets.yaml", ".git/config"])
def test_secret_looking_files_are_never_read(repo, name):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("SECRET=1\n", encoding="utf-8")
    checked = check_citations([f"{name}:1"], repo)
    assert checked.status == "invalid" and "SECRET" not in checked.quotes


def test_one_bad_citation_makes_the_set_invalid_but_keeps_good_quotes(repo):
    checked = check_citations(["src/calc.py:1", "nope.py:1"], repo)
    assert checked.status == "invalid" and "1| one" in checked.quotes and not checked.complete


def test_without_a_repo_nothing_can_be_confirmed():
    assert status(["src/calc.py:1"], None) == "invalid"


def test_long_ranges_are_truncated_and_marked_incomplete(repo):
    (repo / "big.txt").write_text("".join(f"line{i}\n" for i in range(1, 101)), encoding="utf-8")
    checked = check_citations(["big.txt:1-100"], repo, max_lines=5)
    assert checked.status == "valid" and not checked.complete
    assert "line5" in checked.quotes and "line6" not in checked.quotes


def test_binary_files_are_invalid(repo):
    (repo / "blob.bin").write_bytes(b"a\0b\n")
    assert status(["blob.bin:1"], repo) == "invalid"
