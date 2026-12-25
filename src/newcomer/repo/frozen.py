"""A copy of a repo that can't change, so that every container gets exactly the same files."""

import hashlib
import os
import tarfile
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path

from newcomer.repo.archive import DirectoryEntry, Entry, FileEntry, SymlinkEntry, tar_stream
from newcomer.repo.snapshot import RepoSnapshot, TrackedFile, read_entries, snapshot_repo

_CHUNK = 1024 * 1024


class FrozenRepo:
    """Reads the repo once, into one tar archive that every container is filled from.

    The archive is a temporary file without a name: nothing else can open it, and the
    system deletes it even if Newcomer is killed. Close it when done.
    """

    def __init__(self, snapshot: RepoSnapshot) -> None:
        self.root = snapshot.root
        self.files: tuple[TrackedFile, ...] = tuple(snapshot.files)
        self.warnings: tuple[str, ...] = tuple(snapshot.warnings)
        self._places: dict[str, tuple[int, int]] | None = None
        """Where each file is in the archive. Filled when a file is read for the first time."""
        digest = hashlib.sha256()
        self._archive = tempfile.TemporaryFile()  # noqa: SIM115 (closed by close)
        try:
            for chunk in tar_stream(_hashed(read_entries(snapshot), digest)):
                self._archive.write(chunk)
            self._archive.flush()
        except BaseException:
            self.close()
            raise
        self.sha256 = digest.hexdigest()
        """Identifies the paths, kinds, contents and executable bits. The same for the same files."""

    def tar(self) -> Iterator[bytes]:
        """The archive, piece by piece. Several containers can be filled at the same time."""
        # pread doesn't move the file's position, so readers can't disturb each other.
        offset = 0
        while chunk := os.pread(self._archive.fileno(), _CHUNK, offset):
            yield chunk
            offset += len(chunk)

    def read(self, path: str) -> bytes:
        """The contents of one file. Raises KeyError if there is no such file, or it is a link."""
        if self._places is None:
            self._archive.seek(0)
            with tarfile.open(fileobj=self._archive, mode="r:") as tar:
                self._places = {file.name: (file.offset_data, file.size) for file in tar if file.isreg()}
        offset, size = self._places[path]
        return os.pread(self._archive.fileno(), size, offset)

    def close(self) -> None:
        self._archive.close()

    def __enter__(self) -> "FrozenRepo":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def freeze_repo(path: str | Path) -> FrozenRepo:
    """Like snapshot_repo(), with the same checks, but keeps the contents too."""
    return FrozenRepo(snapshot_repo(path))


def _hashed(entries: Iterable[Entry], digest: "hashlib._Hash") -> Iterator[Entry]:
    for entry in entries:
        match entry:
            case FileEntry():
                kind, content = "executable" if entry.executable else "file", entry.content
            case SymlinkEntry():
                kind, content = "symlink", os.fsencode(entry.target)
            case DirectoryEntry():
                kind, content = "directory", b""
        # Lengths keep "ab" + "c" and "a" + "bc" apart.
        for part in (kind.encode(), os.fsencode(entry.path), content):
            digest.update(b"%d:" % len(part) + part)
        yield entry
