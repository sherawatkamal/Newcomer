import hashlib
import os
import re
import stat
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from newcomer.errors import UserError
from newcomer.repo.archive import DirectoryEntry, Entry, FileEntry, SymlinkEntry


@dataclass(frozen=True)
class TrackedFile:
    path: str
    kind: Literal["file", "symlink", "directory"]


@dataclass(frozen=True)
class RepoSnapshot:
    root: Path
    files: list[TrackedFile]
    warnings: list[str]
    """Things the user should know, such as tracked files that were skipped."""


def snapshot_repo(path: str | Path) -> RepoSnapshot:
    """Lists the files a clone would have, using their current contents on disk."""
    root = _require_git_root(Path(path))
    listing = _git(root, "ls-files", "--cached", "--stage", "-z")

    files: dict[str, TrackedFile] = {}
    warnings: list[str] = []
    for record in listing.split("\0"):
        match = re.fullmatch(r"(\d+) [0-9a-f]+ \d\t(.+)", record, re.DOTALL)
        if match is None or match[2] in files:
            continue
        mode, file = match[1], match[2]
        _check_safe_path(file)

        if mode == "160000":
            warnings.append(f"{file}: submodule left empty, as in a plain git clone")
            files[file] = TrackedFile(file, "directory")
            continue
        kind = _kind_on_disk(root, file)
        if kind is None:
            warnings.append(f"{file}: tracked by git but missing on disk, skipped")
            continue
        if kind == "symlink" and _points_outside(root, file):
            warnings.append(f"{file}: symlink points outside the repo; copied as a link, target not read")
        files[file] = TrackedFile(file, kind)

    if not files:
        raise UserError(f'{root} has no files tracked by git. Run "git add" first.')
    snapshot = RepoSnapshot(root, list(files.values()), warnings)
    if changed := _changed_since_commit(snapshot):
        names = ", ".join(changed[:3]) + (f" and {len(changed) - 3} more" if len(changed) > 3 else "")
        warnings.append(f"Tested with uncommitted changes in: {names}")
    return snapshot


def _changed_since_commit(snapshot: RepoSnapshot) -> list[str]:
    """Compares contents ourselves: "git status" can run programs named in the repo's config."""
    try:
        listing = _git(snapshot.root, "ls-tree", "-r", "-z", "HEAD")
    except subprocess.CalledProcessError:
        return []  # no commit yet
    committed = {}
    for record in listing.split("\0"):
        if match := re.fullmatch(r"\d+ blob ([0-9a-f]+)\t(.+)", record, re.DOTALL):
            committed[match[2]] = match[1]
    attributes = snapshot.root / ".gitattributes"
    if attributes.is_file() and not attributes.is_symlink() and b"filter=" in attributes.read_bytes():
        return []  # such as Git LFS: files on disk always differ from what git stores
    changed = []
    for entry in read_entries(snapshot):
        if isinstance(entry, FileEntry):
            versions = (entry.content, entry.content.replace(b"\r\n", b"\n"))
            stored = committed.get(entry.path, "")
            if stored not in [_blob_hash(content, len(stored)) for content in versions]:
                changed.append(entry.path)
    return changed


def _blob_hash(content: bytes, length: int) -> str:
    algorithm = "sha256" if length == 64 else "sha1"
    data = b"blob %d\0" % len(content) + content
    return hashlib.new(algorithm, data, usedforsecurity=False).hexdigest()


def read_entries(snapshot: RepoSnapshot) -> Iterator[Entry]:
    """Reads the snapshot's files one at a time, never following a symlink."""
    for file in snapshot.files:
        absolute = snapshot.root / file.path
        match file.kind:
            case "directory":
                yield DirectoryEntry(file.path)
            case "symlink":
                yield SymlinkEntry(file.path, os.readlink(absolute))
            case "file":
                if not _has_real_parent(snapshot.root, file.path):
                    raise UserError(f"{file.path} changed while it was being copied. Try again.")
                # O_NOFOLLOW: fail if the file was swapped for a link since we listed it.
                descriptor = os.open(absolute, os.O_RDONLY | os.O_NOFOLLOW)
                with open(descriptor, "rb") as opened:
                    mode = os.fstat(descriptor).st_mode
                    yield FileEntry(file.path, opened.read(), executable=mode & 0o111 != 0)


def _require_git_root(path: Path) -> Path:
    requested = Path(os.path.abspath(path))
    if not requested.exists():
        raise UserError(f"{requested} does not exist.")
    if not requested.is_dir():
        raise UserError(f"{requested} is not a folder.")
    try:
        top = _git(requested, "rev-parse", "--show-toplevel").removesuffix("\n")
    except subprocess.CalledProcessError as error:
        detail = str(error.stderr).strip()
        if "not a git repository" not in detail:
            raise UserError(f"git failed: {detail}") from None
        raise UserError(
            f"{requested} is not a git repository.\n"
            "Newcomer copies only files tracked by git, so that it tests what a real clone would contain.\n"
            'Run "git init" and "git add" there first.'
        ) from None
    root = Path(top).resolve(strict=True)
    if not root.samefile(requested):
        raise UserError(f"{requested} is inside a git repository but is not its root.\nTry: newcomer {root}")
    return root


def _git(cwd: Path, *args: str) -> str:
    """Runs git on a repo we don't trust.

    Repo config can name programs for git to run, so those are switched off.
    Avoid commands that run filters (status, diff).
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=cwd,
            env={**env, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            check=True,
        )
    except FileNotFoundError:
        raise UserError("Could not run git. Check that it is installed.") from None
    return result.stdout


def _check_safe_path(path: str) -> None:
    """A crafted git index could name paths that escape the repo."""
    if any(part in ("", ".", "..") or part.lower() == ".git" for part in path.split("/")):
        raise UserError(f"Refusing to copy a tracked file with an unsafe path: {path!r}")


def _kind_on_disk(root: Path, path: str) -> Literal["file", "symlink"] | None:
    if not _has_real_parent(root, path):
        return None
    try:
        mode = os.lstat(root / path).st_mode
    except OSError:
        return None
    if stat.S_ISLNK(mode):
        return "symlink"
    return "file" if stat.S_ISREG(mode) else None


def _has_real_parent(root: Path, path: str) -> bool:
    """False if any parent folder is a symlink. Git treats such files as deleted."""
    parent = (root / path).parent
    try:
        return parent.resolve(strict=True) == parent
    except (OSError, RuntimeError):
        return False


def _points_outside(root: Path, path: str) -> bool:
    absolute = root / path
    direct = Path(os.path.normpath(absolute.parent / os.readlink(absolute)))
    final = Path(os.path.realpath(absolute))
    return not (direct.is_relative_to(root) and final.is_relative_to(root))
