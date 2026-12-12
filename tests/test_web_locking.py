"""The worker lock: atomic acquisition, verified identity, safe takeover."""
import json
import os
import subprocess
import sys
import threading

import psutil
import pytest

from duet_web import locking

SID = "20261201-101010-abcdef"


@pytest.fixture
def folder(tmp_path):
    directory = tmp_path / SID
    directory.mkdir()
    return directory


@pytest.fixture
def decoy():
    """A running process whose command line looks like this session's worker."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "duet_web.worker", SID],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    yield proc
    proc.kill()
    proc.wait()


def write_lock(folder, pid, create_time, session=SID, token="old"):
    (folder / locking.LOCK).write_text(json.dumps(
        {"pid": pid, "create_time": create_time, "token": token, "session": session}), encoding="utf-8")


def test_no_lock_means_none_and_acquiring_creates_it(folder):
    assert locking.status(folder, SID) == ("none", None)
    token = locking.acquire(folder, SID)
    assert token and locking.read_holder(folder).token == token


def test_a_verified_live_worker_blocks_acquisition(folder, decoy):
    write_lock(folder, decoy.pid, psutil.Process(decoy.pid).create_time())
    assert locking.status(folder, SID)[0] == "live"
    assert locking.acquire(folder, SID) is None
    assert locking.read_holder(folder).token == "old"  # untouched


def test_a_dead_holder_is_stale_and_is_taken_over(folder):
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    write_lock(folder, gone.pid, 1.0)
    assert locking.status(folder, SID)[0] == "stale"
    token = locking.acquire(folder, SID)
    assert token and locking.read_holder(folder).token == token


def test_a_recycled_pid_does_not_count_as_the_worker(folder, decoy):
    write_lock(folder, decoy.pid, psutil.Process(decoy.pid).create_time() - 500)  # same pid, different process
    assert locking.status(folder, SID)[0] == "stale"


def test_a_process_that_is_not_this_sessions_worker_does_not_count(folder, decoy):
    write_lock(folder, decoy.pid, psutil.Process(decoy.pid).create_time(), session="20261201-101010-000000")
    assert locking.status(folder, SID)[0] == "stale"
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "something_else"])
    try:
        write_lock(folder, other.pid, psutil.Process(other.pid).create_time())
        assert locking.status(folder, SID)[0] == "stale"  # right pid and time, but not a duet worker
    finally:
        other.kill()
        other.wait()


def test_a_lock_still_being_written_counts_as_live_but_a_garbled_old_one_is_stale(folder):
    (folder / locking.LOCK).write_text("", encoding="utf-8")
    assert locking.status(folder, SID)[0] == "live"
    old = os.path.getmtime(folder / locking.LOCK) - 60
    os.utime(folder / locking.LOCK, (old, old))
    assert locking.status(folder, SID)[0] == "stale"


def test_racing_contenders_for_a_stale_lock_produce_exactly_one_owner(folder, monkeypatch):
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    write_lock(folder, gone.pid, 1.0)
    me = os.getpid()
    monkeypatch.setattr(locking, "is_worker", lambda holder, sid: holder.pid == me)  # these threads are the "workers"
    winners, barrier = [], threading.Barrier(8)

    def contend():
        barrier.wait()
        if locking.acquire(folder, SID):
            winners.append(1)

    threads = [threading.Thread(target=contend) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert len(winners) == 1


def test_racing_contenders_for_a_missing_lock_produce_exactly_one_owner(folder, monkeypatch):
    me = os.getpid()
    monkeypatch.setattr(locking, "is_worker", lambda holder, sid: holder.pid == me)
    winners, barrier = [], threading.Barrier(8)

    def contend():
        barrier.wait()
        if locking.acquire(folder, SID):
            winners.append(1)

    threads = [threading.Thread(target=contend) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert len(winners) == 1


def test_release_removes_only_our_own_lock(folder):
    token = locking.acquire(folder, SID)
    locking.release(folder, "someone-elses-token")
    assert (folder / locking.LOCK).exists()
    locking.release(folder, token)
    assert not (folder / locking.LOCK).exists()


def test_clear_stale_never_removes_a_live_workers_lock(folder, decoy):
    write_lock(folder, decoy.pid, psutil.Process(decoy.pid).create_time())
    assert locking.clear_stale(folder, SID) is False and (folder / locking.LOCK).exists()
    decoy.kill()
    decoy.wait()
    assert locking.clear_stale(folder, SID) is True and not (folder / locking.LOCK).exists()


def test_a_crashed_takeover_mutex_does_not_block_for_ever(folder):
    (folder / locking.TAKEOVER).write_text("", encoding="utf-8")
    old = os.path.getmtime(folder / locking.TAKEOVER) - 120
    os.utime(folder / locking.TAKEOVER, (old, old))
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    write_lock(folder, gone.pid, 1.0)
    assert locking.acquire(folder, SID)
