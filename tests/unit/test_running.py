"""One investigation at a time for each database, from whichever program."""

import subprocess
import sys
from pathlib import Path

import pytest

from newcomer import cli
from newcomer.cli_common import EXIT_ERROR
from newcomer.errors import UserError
from newcomer.investigate.running import BusyError, only_one

HOLD = """
import sys, time
from pathlib import Path
from newcomer.investigate.running import only_one
with only_one(Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(60)
"""


def test_only_one_holds_it_and_then_it_is_free(tmp_path: Path) -> None:
    database = tmp_path / "db"
    with only_one(database):
        with pytest.raises(BusyError, match="Another investigation is running"), only_one(database):
            pass
        with only_one(tmp_path / "other"):
            pass
    with pytest.raises(ZeroDivisionError), only_one(database):
        _ = 1 / 0
    with only_one(database):
        assert (tmp_path / "db.lock").stat().st_mode & 0o777 == 0o600


def test_two_names_of_one_database_share_it(tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(tmp_path / "db")
    with only_one(tmp_path / "db"), pytest.raises(BusyError), only_one(tmp_path / "link"):
        pass


def test_it_never_follows_a_link_to_another_file(tmp_path: Path) -> None:
    (tmp_path / "db.lock").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(UserError, match="Can't open"), only_one(tmp_path / "db"):
        pass
    assert not (tmp_path / "elsewhere").exists()


def test_another_process_holds_it_until_it_is_killed(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "db"
    asked = ["investigate", str(tmp_path), "--command", "x", "--database", str(database)]
    with subprocess.Popen([sys.executable, "-c", HOLD, database], stdout=subprocess.PIPE) as other:
        try:
            assert other.stdout and other.stdout.readline() == b"held\n"
            assert cli.main(asked) == EXIT_ERROR
            assert "Another investigation is running" in capfd.readouterr().err
        finally:
            other.kill()
            other.wait()
    assert cli.main(asked) == EXIT_ERROR
    assert "not a git repository" in capfd.readouterr().err, "after kill -9 nothing blocks the next one"
