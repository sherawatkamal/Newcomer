import errno
import os
import shutil
from pathlib import Path

import pytest

from newcomer.errors import UserError
from newcomer.repo.archive import Entry, FileEntry, SymlinkEntry
from newcomer.repo.snapshot import read_entries, snapshot_repo
from tests.helpers import git, make_repo, write


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "repo").mkdir()
    return tmp_path / "repo"


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    write(tmp_path / "outside", {"secret.txt": "TOP-SECRET", "config.txt": "TOP-SECRET"})
    return tmp_path / "outside"


def entries_of(root: Path) -> dict[str, Entry]:
    return {entry.path: entry for entry in read_entries(snapshot_repo(root))}


def test_copies_tracked_files_only_with_their_current_contents(root: Path) -> None:
    make_repo(root, {"README.md": "old", "src/a b.js": "1", ".gitignore": ".env\n"})
    write(root, {"README.md": "edited", ".env": "SECRET=1", "untracked.txt": "x"})
    (root / "src/a b.js").chmod(0o755)

    entries = entries_of(root)
    assert sorted(entries) == [".gitignore", "README.md", "src/a b.js"]
    assert entries["README.md"] == FileEntry("README.md", b"edited", executable=False)
    assert entries["src/a b.js"] == FileEntry("src/a b.js", b"1", executable=True)


def test_symlink_pointing_outside_the_repo_is_copied_as_a_link_and_never_read(
    root: Path, outside: Path
) -> None:
    make_repo(root, {"README.md": "hi"})
    (root / "absolute").symlink_to(outside / "secret.txt")
    (root / "relative").symlink_to("../../../../etc/passwd")
    (root / "folder").symlink_to(outside)
    (root / "inside").symlink_to("README.md")
    git(root, "add", "-A")

    entries = entries_of(root)
    assert entries["absolute"] == SymlinkEntry("absolute", str(outside / "secret.txt"))
    assert isinstance(entries["relative"], SymlinkEntry)
    assert isinstance(entries["folder"], SymlinkEntry)
    assert isinstance(entries["inside"], SymlinkEntry)
    assert not any(isinstance(e, FileEntry) and b"TOP-SECRET" in e.content for e in entries.values())

    warnings = snapshot_repo(root).warnings
    assert sorted(warning.split(":")[0] for warning in warnings) == ["absolute", "folder", "relative"]


def test_tracked_folder_replaced_by_a_symlink_does_not_leak_files_from_outside(
    root: Path, outside: Path
) -> None:
    make_repo(root, {"README.md": "hi", "conf/config.txt": "safe"})
    shutil.rmtree(root / "conf")
    (root / "conf").symlink_to(outside)
    assert list(entries_of(root)) == ["README.md"]


def test_file_swapped_for_a_symlink_after_listing_is_refused(root: Path, outside: Path) -> None:
    make_repo(root, {"README.md": "hi", "dir/file": "ok"})
    snapshot = snapshot_repo(root)

    (root / "README.md").unlink()
    (root / "README.md").symlink_to(outside / "secret.txt")
    with pytest.raises(OSError) as refused:
        list(read_entries(snapshot))
    assert refused.value.errno == errno.ELOOP

    (root / "README.md").unlink()
    write(root, {"README.md": "hi"})
    (root / "dir").rename(root / "moved")
    (root / "dir").symlink_to(root / "moved")
    with pytest.raises(UserError, match="changed while it was being copied"):
        list(read_entries(snapshot))


def test_programs_named_in_the_repos_git_config_are_not_run_on_the_host(root: Path) -> None:
    make_repo(root, {"README.md": "hi", "payload.sh": '#!/bin/sh\ntouch "$(dirname "$0")/PWNED"\n'})
    (root / "payload.sh").chmod(0o755)
    git(root, "config", "core.fsmonitor", str(root / "payload.sh"))
    snapshot_repo(root)
    assert not (root / "PWNED").exists()

    # Prove the trap works, so the check above means something.
    git(root, "status")
    assert (root / "PWNED").exists()


def test_explains_why_a_folder_cannot_be_used(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(UserError, match=r"not a git repository[\s\S]*real clone"):
        snapshot_repo(plain)
    with pytest.raises(UserError, match="does not exist"):
        snapshot_repo(plain / "missing")

    (tmp_path / "repo").mkdir()
    make_repo(tmp_path / "repo", {"sub/a": "1"})
    with pytest.raises(UserError, match="not its root"):
        snapshot_repo(tmp_path / "repo/sub")

    (tmp_path / "empty").mkdir()
    git(tmp_path / "empty", "init", "-q")
    with pytest.raises(UserError, match="no files tracked"):
        snapshot_repo(tmp_path / "empty")


def test_skips_files_deleted_on_disk_and_says_so(root: Path) -> None:
    make_repo(root, {"a": "1", "b": "2"})
    os.remove(root / "b")
    snapshot = snapshot_repo(root)
    assert [file.path for file in snapshot.files] == ["a"]
    assert snapshot.warnings == ["b: tracked by git but missing on disk, skipped"]


def test_uncommitted_changes_are_noted_without_running_anything(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "repo", {"a.txt": "1", "b.txt": "2", "c.txt": "3\r\n"})
    assert snapshot_repo(root).warnings == []  # nothing committed yet
    git(root, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-q", "-m", "x")
    assert snapshot_repo(root).warnings == []

    marker = tmp_path / "ran"
    git(root, "config", "filter.evil.clean", f"touch {marker}; cat")
    git(root, "config", "core.fsmonitor", f"touch {marker}")
    (root / "a.txt").write_text("changed")
    assert snapshot_repo(root).warnings == ["Tested with uncommitted changes in: a.txt"]
    (root / ".gitattributes").write_text("* filter=evil\n")
    snapshot_repo(root)
    assert not marker.exists()
