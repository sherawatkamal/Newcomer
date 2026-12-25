import errno
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from newcomer.errors import UserError
from newcomer.investigate.store import EventStore, new_id, read_investigation

START = {"repo": "demo", "snapshot_sha256": "abc", "notes": []}
WRITER = """
import sys
from pathlib import Path
from newcomer.investigate.store import EventStore
with EventStore(Path(sys.argv[1])) as store:
    for number in range(int(sys.argv[2])):
        store.append("inv-1", "note", {"text": f"{sys.argv[3]}-{number}"})
        print(number, flush=True)
"""


def test_events_are_numbered_for_each_investigation(tmp_path: Path) -> None:
    with EventStore(tmp_path / "db") as store:
        assert [store.append("one", "note", {"n": n}) for n in range(3)] == [1, 2, 3]
        assert store.append("two", "note", {}) == 1
        assert [(event.seq, event.data["n"]) for event in store.events("one", after=1)] == [(2, 1), (3, 2)]


def test_old_names_are_never_read_as_verified(tmp_path: Path) -> None:
    """Before stage 5.2, two names of target_resolved had "verified" in them."""
    old = "verified_without_regression_tests"
    path = tmp_path / "db"
    with EventStore(path) as store:
        for name, verdict in (("fix1", old), ("fix2", "verified")):
            store.append(
                "one", "verification_finished", {"result": {"candidate_id": name, "verdict": verdict}}
            )
            change = {"hypothesis": "H1", "status": "repair_verified", "because_of": name}
            store.append("one", "hypothesis_status_updated", change)
        first, status, second, still = store.events("one")
        assert first.data["result"] == {"candidate_id": "fix1", "verdict": "target_resolved"}
        assert status.data["status"] == "target_resolved"
        assert second.data["result"] == {"candidate_id": "fix2", "verdict": "verified"}
        assert still.data["status"] == "repair_verified"
        assert store.events("one", after=1)[0].data["status"] == "target_resolved", "also without the verdict"
    with closing(sqlite3.connect(path)) as raw:
        assert old in str(raw.execute("SELECT data FROM events WHERE seq = 1").fetchone()), (
            "nothing is rewritten"
        )


def test_writers_in_several_processes_and_threads_never_share_a_number(tmp_path: Path) -> None:
    """They also create the database at the same moment."""
    path = tmp_path / "db"
    processes = [
        subprocess.Popen([sys.executable, "-c", WRITER, str(path), "40", f"p{n}"], stdout=subprocess.DEVNULL)
        for n in range(4)
    ]

    def write(name: str) -> None:
        with EventStore(path) as store:
            for number in range(40):
                store.append("inv-1", "note", {"text": f"{name}-{number}"})

    threads = [threading.Thread(target=write, args=(f"t{n}",)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [process.wait(30) for process in processes] == [0] * 4

    with EventStore(path) as store:
        events = store.events("inv-1")
    assert [event.seq for event in events] == list(range(1, 321))
    texts = [str(event.data["text"]) for event in events]
    assert len(set(texts)) == 320
    for name in ("p0", "t3"):  # each writer's own events stay in order
        assert [text for text in texts if text.startswith(name)] == [f"{name}-{n}" for n in range(40)]
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_opening_it_again_does_not_drop_the_lock_of_a_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing any descriptor of a file drops all locks that the process has on it, also those of SQLite."""
    path = tmp_path / "db"
    other = "import sqlite3, sys; sqlite3.connect(sys.argv[1], timeout=0).execute('BEGIN IMMEDIATE')"
    with EventStore(path) as writer, writer._transaction():
        monkeypatch.setattr("newcomer.investigate.store.WAIT_SECONDS", 0)
        with pytest.raises(UserError, match="locked"):
            EventStore(path)
        process = subprocess.run([sys.executable, "-c", other, str(path)], capture_output=True, text=True)
        assert "database is locked" in process.stderr, "another process must be kept out"
    assert [file.name for file in tmp_path.iterdir()] == ["db"], "nothing else is left behind"


def test_a_drive_without_hard_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def link(*_: object) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(os, "link", link)
    path = tmp_path / "db"
    for number in (1, 2):
        with EventStore(path) as store:
            assert store.append("one", "note", {}) == number
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [file.name for file in tmp_path.iterdir()] == ["db"]


def test_events_survive_kill_9(tmp_path: Path) -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", WRITER, str(tmp_path / "db"), "1000000", "x"], stdout=subprocess.PIPE
    )
    assert process.stdout
    printed = [process.stdout.readline() for _ in range(20)]
    os.kill(process.pid, signal.SIGKILL)
    process.wait()
    process.stdout.close()
    with EventStore(tmp_path / "db") as store:
        events = store.events("inv-1")
        assert len(events) >= len(printed) == 20
        assert store.append("inv-1", "note", {}) == len(events) + 1


def test_a_writer_waits_while_another_one_is_busy(tmp_path: Path) -> None:
    with EventStore(tmp_path / "db") as store:
        other = sqlite3.connect(tmp_path / "db", isolation_level=None, check_same_thread=False)
        other.execute("BEGIN IMMEDIATE")
        threading.Timer(0.5, lambda: other.execute("COMMIT")).start()
        started = time.monotonic()
        assert store.append("one", "note", {}) == 1
        assert time.monotonic() - started > 0.3
        other.close()


def test_secrets_and_control_codes_are_never_saved(tmp_path: Path) -> None:
    secret = "hunter2-hunter2"
    with EventStore(tmp_path / "db") as store:
        store.append(
            "one", "note", {"command": f"API_KEY={secret} run", "deep": [{"x": f"password: {secret}"}]}
        )
        saved = store.save_output("one", "run1", f"\x1b[31mred\x1b[0m\r\ntoken={secret}\r\nend")
        assert saved == store.output("one", "run1") == "red\ntoken=[hidden]\nend"
        assert "[hidden]" in str(store.events("one")[0].data)
    for file in tmp_path.iterdir():
        assert secret.encode() not in file.read_bytes()


def test_only_the_user_can_read_the_database(tmp_path: Path) -> None:
    path = tmp_path / "new" / "db"
    with EventStore(path) as store:
        store.append("one", "note", {})
        assert [stat.S_IMODE(file.stat().st_mode) for file in path.parent.iterdir()] == [0o600]
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_refuses_files_it_cannot_use(tmp_path: Path) -> None:
    (tmp_path / "text").write_text("hello " * 100)
    with pytest.raises(UserError, match="Can't use"):
        EventStore(tmp_path / "text")
    assert (tmp_path / "text").read_text() == "hello " * 100
    newer = sqlite3.connect(tmp_path / "newer")
    newer.execute("PRAGMA user_version = 99")
    newer.close()
    with pytest.raises(UserError, match="newer version"):
        EventStore(tmp_path / "newer")


def test_an_unfinished_investigation_can_be_read(tmp_path: Path) -> None:
    name = new_id()
    with EventStore(tmp_path / "db") as store:
        store.append(name, "investigation_started", START)
        store.append(name, "run_started", {"run": 1, "container": "newcomer-1"})
        found = read_investigation(store, name)
        assert (found.repo, found.conclusion) == ("demo", None)
        assert [(run.number, run.status, run.container) for run in found.runs] == [
            (1, "unfinished", "newcomer-1")
        ]
        with pytest.raises(UserError, match="There is no investigation"):
            read_investigation(store, "inv-none")
