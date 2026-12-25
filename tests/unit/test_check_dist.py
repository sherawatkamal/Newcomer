"""What tools/ checks before a release."""

import json
from pathlib import Path

import pytest

from tools.check_dist import NEEDED, STATIC, find_problems, metadata_problems
from tools.web_licenses import collect

CODE = dict.fromkeys(NEEDED, b"x")
PAGES = {
    STATIC + "index.html": b'<link href="/assets/a.css"><script src="/assets/a.js"></script>',
    STATIC + "assets/a.css": b"@font-face { src: url(/assets/a.woff2) }",
    STATIC + "assets/a.js": b"1",
    STATIC + "assets/a.woff2": b"font",
    STATIC + "THIRD_PARTY_LICENSES.txt": b"MIT",
}


def test_a_complete_package_has_no_problems() -> None:
    assert find_problems(CODE | PAGES, pages=True) == []
    assert find_problems(CODE, pages=False) == []


@pytest.mark.parametrize("missing", [*CODE, *PAGES])
def test_every_missing_file_is_noticed(missing: str) -> None:
    files = {name: data for name, data in (CODE | PAGES).items() if name != missing}
    assert find_problems(files, pages=True)


@pytest.mark.parametrize(
    "name", [".env", "newcomer/.env.local", "newcomer/a.db", "tests/x.py", "newcomer/web/static/a.js.map"]
)
def test_what_does_not_belong_there_is_noticed(name: str) -> None:
    assert find_problems(CODE | {name: b""}, pages=False) == [f"{name} doesn't belong in a package"]


def test_paths_of_a_computer_are_noticed() -> None:
    assert find_problems(CODE | {"newcomer/a.py": b"'/Users/someone/project'"}, pages=False)
    assert not find_problems(CODE | {"newcomer/a.py": b"'~/.newcomer' '/home/newcomer/x'"}, pages=False)


def test_the_tag_must_be_the_version() -> None:
    about = "Name: newcomer\nVersion: 0.1.0a0\nLicense-Expression: Apache-2.0\n"
    licenses = ["LICENSE", "NOTICE"]
    assert metadata_problems(about, licenses, "v0.1.0-alpha") == []
    assert metadata_problems(about, licenses, "v0.1.0") == [
        "The tag v0.1.0 doesn't match the version 0.1.0a0"
    ]
    assert metadata_problems(about, licenses, "latest") == ["The tag latest isn't a version"]
    assert metadata_problems(about, ["LICENSE"], None) == ["The license or the notice is missing"]


def test_licenses_of_what_the_pages_contain(tmp_path: Path) -> None:
    packages = {
        "": {},
        "node_modules/react": {"version": "19.0.0", "license": "MIT"},
        "node_modules/vite": {"version": "8.0.0", "license": "MIT", "dev": True},
        "node_modules/tailwindcss": {"version": "4.0.0", "license": "MIT", "dev": True},
    }
    (tmp_path / "package-lock.json").write_text(json.dumps({"packages": packages}))
    for name in ("react", "tailwindcss"):
        (tmp_path / "node_modules" / name).mkdir(parents=True)
        (tmp_path / "node_modules" / name / "LICENSE").write_text(f"Copyright of {name}")
    text = collect(tmp_path)
    assert "react 19.0.0 (MIT)\n\nCopyright of react" in text and "Copyright of tailwindcss" in text
    assert "vite" not in text
    (tmp_path / "node_modules/react/LICENSE").unlink()
    with pytest.raises(SystemExit, match="react has no license file"):
        collect(tmp_path)
