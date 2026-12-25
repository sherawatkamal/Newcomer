import errno
import io
import tarfile
from collections.abc import Iterable
from pathlib import Path

import pytest

from newcomer.repo.frozen import FrozenRepo, freeze_repo
from newcomer.repo.snapshot import snapshot_repo
from tests.helpers import git, make_repo, write

FILES = {"README.md": "hello", "src/a b.py": "print(1)\n"}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "repo").mkdir()
    return make_repo(tmp_path / "repo", FILES)


def contents(chunks: Iterable[bytes]) -> dict[str, str]:
    with tarfile.open(fileobj=io.BytesIO(b"".join(chunks))) as tar:
        files = {member.name: tar.extractfile(member) for member in tar if member.isreg()}
        return {name: file.read().decode() for name, file in files.items() if file}


def sha256(root: Path) -> str:
    with freeze_repo(root) as repo:
        return repo.sha256


def test_later_changes_on_disk_do_not_reach_a_frozen_repo(root: Path) -> None:
    with freeze_repo(root) as repo:
        before = b"".join(repo.tar())
        write(root, {"README.md": "changed", "new.txt": "new"})
        (root / "src/a b.py").unlink()
        git(root, "add", "-A")

        assert b"".join(repo.tar()) == before
        assert contents(repo.tar()) == FILES
        assert repo.read("README.md") == b"hello"
        assert [file.path for file in repo.files] == sorted(FILES)
        assert sha256(root) != repo.sha256


def test_two_containers_can_be_filled_at_the_same_time(root: Path) -> None:
    write(root, {"big.bin": "0123456789" * 500_000})
    git(root, "add", "-A")
    with freeze_repo(root) as repo:
        one: list[bytes] = []
        two: list[bytes] = []
        first, second = repo.tar(), repo.tar()
        one.append(next(first))
        assert repo.read("README.md") == b"hello"  # moves the file's own position
        two.extend(second)
        one.extend(first)
        assert len(one) > 1
        assert b"".join(one) == b"".join(two)


def test_the_hash_depends_on_the_files_and_nothing_else(root: Path, tmp_path: Path) -> None:
    original = sha256(root)
    (tmp_path / "copy").mkdir()
    assert sha256(make_repo(tmp_path / "copy", FILES)) == original
    write(root, {"untracked.txt": "x"})
    assert sha256(root) == original

    (root / "README.md").chmod(0o755)
    executable = sha256(root)
    (root / "README.md").chmod(0o644)
    write(root, {"README.md": "hello!"})
    edited = sha256(root)
    (root / "README.md").unlink()
    (root / "README.md").symlink_to("hello")
    assert len({original, executable, edited, sha256(root)}) == 4


def test_reads_only_regular_files(root: Path, tmp_path: Path) -> None:
    write(tmp_path, {"secret.txt": "TOP-SECRET"})
    (root / "leak").symlink_to(tmp_path / "secret.txt")
    git(root, "add", "-A")
    with freeze_repo(root) as repo:
        assert repo.read("src/a b.py") == b"print(1)\n"
        assert b"TOP-SECRET" not in b"".join(repo.tar())
        assert repo.warnings == ("leak: symlink points outside the repo; copied as a link, target not read",)
        for path in ("leak", "src", "missing"):
            with pytest.raises(KeyError):
                repo.read(path)


def test_a_file_swapped_for_a_link_while_freezing_is_refused(root: Path, tmp_path: Path) -> None:
    write(tmp_path, {"secret.txt": "TOP-SECRET"})
    snapshot = snapshot_repo(root)
    (root / "README.md").unlink()
    (root / "README.md").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(OSError) as refused:
        FrozenRepo(snapshot)
    assert refused.value.errno == errno.ELOOP
