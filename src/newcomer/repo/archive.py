import io
import tarfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class FileEntry:
    path: str
    content: bytes
    executable: bool


@dataclass(frozen=True)
class SymlinkEntry:
    path: str
    target: str


@dataclass(frozen=True)
class DirectoryEntry:
    path: str


Entry = FileEntry | SymlinkEntry | DirectoryEntry


def tar_stream(entries: Iterable[Entry]) -> Iterator[bytes]:
    """Writes a tar archive piece by piece, so only one file is in memory at a time."""
    buffer = io.BytesIO()

    def drain() -> bytes:
        data = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
        return data

    with tarfile.open(fileobj=buffer, mode="w|", format=tarfile.PAX_FORMAT) as tar:
        for entry in entries:
            # Built by hand: nothing about the host's users or permissions leaks in.
            info = tarfile.TarInfo(entry.path)
            info.mtime = int(time.time())
            match entry:
                case FileEntry():
                    info.size = len(entry.content)
                    info.mode = 0o755 if entry.executable else 0o644
                    tar.addfile(info, io.BytesIO(entry.content))
                case SymlinkEntry():
                    info.type = tarfile.SYMTYPE
                    info.linkname = entry.target
                    info.mode = 0o777
                    tar.addfile(info)
                case DirectoryEntry():
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    tar.addfile(info)
            yield drain()
    yield drain()
