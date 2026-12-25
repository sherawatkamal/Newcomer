"""Checks the built packages before anyone gets them. It reads them and runs nothing in them.

python -m tools.check_dist dist --tag v0.1.0-alpha
python -m tools.check_dist dist --without-pages     # while the dashboard isn't in this branch
"""

import argparse
import re
import sys
import tarfile
import zipfile
from collections.abc import Mapping, Sequence
from email.parser import Parser
from pathlib import Path

from packaging.version import InvalidVersion, Version

from tools.web_licenses import NAME as WEB_LICENSES

STATIC = "newcomer/web/static/"
NEEDED = (
    "newcomer/cli.py",
    "newcomer/py.typed",
    "newcomer/sandbox/Dockerfile",
    "newcomer/sandbox/firewall.Dockerfile",
)
UNWANTED = re.compile(
    r"(^|/)(\.env(\..*)?|\.git|\.claude|\.DS_Store|node_modules|__pycache__|tests?|docs|fixtures[^/]*)(/|$)"
    r"|\.(db|sqlite3?|log|pem|key|zip|map)$",
    re.IGNORECASE,
)
PERSONAL = re.compile(rb"/(?:Users|home)/(?!newcomer\b)[a-z][\w.-]*/", re.IGNORECASE)
"""A path on somebody's computer."""


def find_problems(files: Mapping[str, bytes], *, pages: bool) -> list[str]:
    """`files` as they are in a wheel: newcomer/cli.py."""
    problems = [f"{name} is missing" for name in NEEDED if name not in files]
    problems += [f"{name} doesn't belong in a package" for name in files if UNWANTED.search(name)]
    problems += [
        f"{name} contains a path of somebody's computer" for name in files if PERSONAL.search(files[name])
    ]
    return problems + (_page_problems(files) if pages else [])


def _page_problems(files: Mapping[str, bytes]) -> list[str]:
    index = files.get(f"{STATIC}index.html", b"").decode("utf-8")
    needed = re.findall(r'(?:src|href)="/([^"]+)"', index)
    if not {".js", ".css"} <= {Path(name).suffix for name in needed}:
        return ["The dashboard's page is missing, or names no script or no styles"]
    for name in [name for name in needed if name.endswith(".css")]:
        needed += re.findall(r"url\([\"']?/([^)\"']+)", files.get(STATIC + name, b"").decode("utf-8"))
    return [
        f"The dashboard needs {name}, which is missing or empty"
        for name in (*needed, WEB_LICENSES)
        if not files.get(STATIC + name)
    ]


def metadata_problems(text: str, licenses: Sequence[str], tag: str | None) -> list[str]:
    about = Parser().parsestr(text)
    problems = []
    if about["Name"] != "newcomer":
        problems.append(f"The package is called {about['Name']}")
    if about["License-Expression"] != "Apache-2.0" or not {"LICENSE", "NOTICE"} <= set(licenses):
        problems.append("The license or the notice is missing")
    if tag is not None:
        try:
            if Version(tag) != Version(about["Version"]):
                problems.append(f"The tag {tag} doesn't match the version {about['Version']}")
        except InvalidVersion:
            problems.append(f"The tag {tag} isn't a version")
    return problems


def check_wheel(path: Path, *, pages: bool, tag: str | None) -> list[str]:
    with zipfile.ZipFile(path) as wheel:
        files = {name: wheel.read(name) for name in wheel.namelist()}
    info = next(name.partition("/")[0] for name in files if name.endswith(".dist-info/METADATA"))
    licenses = [name.rpartition("/")[2] for name in files if name.startswith(f"{info}/licenses/")]
    return find_problems(files, pages=pages) + metadata_problems(
        files[f"{info}/METADATA"].decode("utf-8"), licenses, tag
    )


def check_sdist(path: Path, *, pages: bool, tag: str | None) -> list[str]:
    files = {}
    with tarfile.open(path) as sdist:
        for member in sdist.getmembers():
            opened = sdist.extractfile(member) if member.isfile() else None
            if opened:
                files[member.name.partition("/")[2].removeprefix("src/")] = opened.read()
    return find_problems(files, pages=pages) + metadata_problems(
        files["PKG-INFO"].decode("utf-8"), [*files], tag
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Checks the built packages.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--tag", help="must be the same version as the packages")
    parser.add_argument("--without-pages", action="store_true", help="the dashboard isn't part of it")
    args = parser.parse_args(argv)
    wheels, sdists = sorted(args.folder.glob("*.whl")), sorted(args.folder.glob("*.tar.gz"))
    problems = []
    if len(wheels) != 1 or len(sdists) != 1:
        problems.append(f"Expected one wheel and one sdist, found {len(wheels)} and {len(sdists)}")
    pages = not args.without_pages
    for path in wheels:
        problems += [f"{path.name}: {text}" for text in check_wheel(path, pages=pages, tag=args.tag)]
    for path in sdists:
        problems += [f"{path.name}: {text}" for text in check_sdist(path, pages=pages, tag=args.tag)]
    print("\n".join(problems) if problems else f"{wheels[0].name} and {sdists[0].name} are complete.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
