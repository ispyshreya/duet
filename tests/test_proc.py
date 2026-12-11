import os
import sys
import threading
import time

import psutil
import pytest

from duet import proc
from duet.proc import clean_env, run_process


def py(code, *args):
    return [sys.executable, "-c", code, *args]


def run(argv, tmp_path, stdin="", timeout=30, env=None):
    return run_process(argv, stdin_text=stdin, cwd=tmp_path, timeout=timeout, env=env or dict(os.environ))


def wait_dead(pid, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not psutil.pid_exists(pid):
            return True
        time.sleep(0.05)
    return False


def test_round_trips_utf8_through_stdin_and_stdout(tmp_path):
    code = "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d); sys.stderr.buffer.write(d)"
    r = run(py(code), tmp_path, stdin="café ✓")
    assert (r.returncode, r.stdout, r.stderr, r.timed_out) == (0, "café ✓", "café ✓", False)


def test_closes_stdin_so_a_reader_sees_eof(tmp_path):
    r = run(py("import sys; print(len(sys.stdin.read()))"), tmp_path, timeout=10)
    assert r.stdout.strip() == "0" and not r.timed_out


def test_arguments_are_not_interpreted_by_a_shell(tmp_path):
    hostile = 'x" & echo pwned > pwned.txt & "'
    r = run(py("import sys; print(sys.argv[1])", hostile), tmp_path)
    assert r.stdout.strip() == hostile
    assert not (tmp_path / "pwned.txt").exists()


def test_runs_in_the_requested_directory(tmp_path):
    r = run(py("import os; print(os.getcwd())"), tmp_path)
    assert os.path.samefile(r.stdout.strip(), tmp_path)


def test_missing_executable_is_reported_not_raised(tmp_path):
    r = run([str(tmp_path / "nope.exe")], tmp_path)
    assert r.returncode is None and r.launch_error


@pytest.mark.skipif(sys.platform != "win32", reason="Windows command line limit")
def test_oversized_command_line_is_named_as_such(tmp_path):
    r = run(py("pass", "x" * 40000), tmp_path)
    assert r.returncode is None and "command line too long" in r.launch_error


def test_large_input_and_output_do_not_deadlock(tmp_path):
    code = "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d); sys.stderr.buffer.write(d)"
    big = "a" * 3_000_000
    r = run(py(code), tmp_path, stdin=big, timeout=30)
    assert len(r.stdout) == len(big) and len(r.stderr) == len(big)


SPAWN_AND_SLEEP = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open("grandchild.pid", "w").write(str(child.pid))
print("started", flush=True)
time.sleep(60)
"""


def test_timeout_kills_the_whole_process_tree_and_keeps_partial_output(tmp_path):
    t0 = time.monotonic()
    r = run(py(SPAWN_AND_SLEEP), tmp_path, timeout=3)
    assert r.timed_out and time.monotonic() - t0 < 20
    assert "started" in r.stdout
    assert wait_dead(int((tmp_path / "grandchild.pid").read_text()))
    assert r.survivors == []


ORPHAN = """
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open("grandchild.pid", "w").write(str(child.pid))
print("parent done", flush=True)
"""

# The base interpreter, not the venv redirector: Microsoft Store Python's venv python.exe
# starts the real interpreter outside the caller's job object, unlike an ordinary executable.
BASE_PYTHON = getattr(sys, "_base_executable", sys.executable)


def test_orphan_holding_the_pipes_does_not_hang_and_is_killed(tmp_path):
    t0 = time.monotonic()
    r = run([BASE_PYTHON, "-c", ORPHAN], tmp_path, timeout=60)
    assert time.monotonic() - t0 < 20
    assert (r.returncode, r.timed_out) == (0, False) and "parent done" in r.stdout
    assert wait_dead(int((tmp_path / "grandchild.pid").read_text()))


def test_interrupt_kills_the_child_before_propagating(tmp_path, monkeypatch):
    seen = {}

    def interrupted(process, timeout):
        seen["pid"] = process.pid
        raise KeyboardInterrupt

    monkeypatch.setattr(proc, "_wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(py("import time; time.sleep(60)"), tmp_path)
    assert wait_dead(seen["pid"])


def test_concurrent_runs_overlap_and_one_timeout_leaves_the_other_alive(tmp_path):
    results = {}

    def go(name, code, timeout):
        results[name] = run(py(code), tmp_path, timeout=timeout)

    threads = [threading.Thread(target=go, args=("slow", "import time; time.sleep(60)", 2)),
               threading.Thread(target=go, args=("ok", "import time; time.sleep(4); print('ok')", 30))]
    t0 = time.monotonic()
    [t.start() for t in threads]
    [t.join(40) for t in threads]
    assert time.monotonic() - t0 < 5.9 + 3  # overlapped rather than ran back to back (2s + 4s + startup)
    assert results["slow"].timed_out
    assert results["ok"].stdout.strip() == "ok" and results["ok"].returncode == 0


def test_clean_env_removes_api_credentials_and_host_session_variables():
    base = {"PATH": "p", "SystemRoot": "r", "USERPROFILE": "u", "ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "b",
            "OPENAI_BASE_URL": "c", "CODEX_HOME": "d", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "e",
            "GITHUB_TOKEN": "f", "DB_PASSWORD": "g", "AWS_SECRET_ACCESS_KEY": "h", "anthropic_auth_token": "i"}
    assert clean_env(base) == {"PATH": "p", "SystemRoot": "r", "USERPROFILE": "u"}
