import os
import subprocess
from pathlib import Path

from newcomer.repo.archive import DirectoryEntry, Entry, FileEntry, SymlinkEntry, tar_stream


def test_archives_unpack_correctly_with_a_standard_tar(tmp_path: Path) -> None:
    long_target = "x" * 150
    entries: list[Entry] = [
        FileEntry("empty", b"", executable=False),
        FileEntry("exact-block", b"\7" * 512, executable=False),
        FileEntry("run.sh", b"hi", executable=True),
        FileEntry("caf\u00e9 \u65e5\u672c.txt", b"unicode", executable=False),
        FileEntry("deep/" * 40 + "file.txt", b"long", executable=False),
        SymlinkEntry("link", "run.sh"),
        SymlinkEntry("long-link", long_target),
        DirectoryEntry("submodule"),
    ]
    archive = b"".join(tar_stream(entries))
    subprocess.run(["tar", "-x", "-f", "-", "-C", str(tmp_path)], input=archive, check=True)

    for entry in entries:
        if isinstance(entry, FileEntry):
            assert (tmp_path / entry.path).read_bytes() == entry.content
    assert (tmp_path / "run.sh").stat().st_mode & 0o111 == 0o111
    assert os.readlink(tmp_path / "link") == "run.sh"
    assert os.readlink(tmp_path / "long-link") == long_target
    assert (tmp_path / "submodule").is_dir()
