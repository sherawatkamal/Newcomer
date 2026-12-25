"""Builds the package from a copy, offline. It must never leave out the dashboard's pages unnoticed."""

import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
PAGES = {
    "index.html": '<link rel="stylesheet" href="/assets/a.css"><script src="/assets/a.js"></script>',
    "assets/a.css": "@font-face { src: url(/assets/a.woff2) }",
    "assets/a.js": "1",
    "assets/a.woff2": "font",
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Without the pages that may have been built here."""
    root = tmp_path / "project"
    shutil.copytree(
        ROOT / "src", root / "src", ignore=lambda folder, _: ["static"] if Path(folder).name == "web" else []
    )
    for name in ("pyproject.toml", "hatch_build.py", "README.md", ".gitignore"):
        shutil.copy(ROOT / name, root / name)
    return root


def add_pages(root: Path, *without: str) -> None:
    for name, text in PAGES.items():
        if name not in without:
            path = root / "src/newcomer/web/static" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)


def build(root: Path, target: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "hatchling", "build", "-t", target]
    return subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("target", ["wheel", "sdist"])
@pytest.mark.parametrize("missing", ["everything", "index.html", "assets/a.js", "assets/a.woff2"])
def test_nothing_is_built_without_the_pages(project: Path, target: str, missing: str) -> None:
    if missing != "everything":
        add_pages(project, missing)
    done = build(project, target)
    assert done.returncode != 0 and "npm run build" in done.stderr
    assert not list(project.glob("dist/*"))


def test_the_pages_are_in_the_wheel_also_when_it_is_built_from_the_sdist(project: Path) -> None:
    add_pages(project)
    assert build(project, "sdist").returncode == 0
    with tarfile.open(next(project.glob("dist/*.tar.gz"))) as sdist:
        sdist.extractall(project / "again", filter="data")
    (unpacked,) = (project / "again").iterdir()
    for root in (project, unpacked):
        done = build(root, "wheel")
        assert done.returncode == 0, done.stderr
        with zipfile.ZipFile(next(root.glob("dist/*.whl"))) as wheel:
            assert {f"newcomer/web/static/{name}" for name in PAGES} <= set(wheel.namelist())
