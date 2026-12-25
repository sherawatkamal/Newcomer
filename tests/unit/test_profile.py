from pathlib import Path

import pytest

from newcomer.investigate.profile import image_runtimes, node_range_allows, profile_repo
from newcomer.investigate.schemas import Finding, RepoProfile
from newcomer.repo.frozen import freeze_repo
from tests.helpers import git, make_repo


def profile(tmp_path: Path, files: dict[str, str], folder: str = ".") -> RepoProfile:
    with freeze_repo(make_repo(tmp_path / "repo", files)) as repo:
        return profile_repo(repo, folder)


def find(found: RepoProfile, topic: str, name: str) -> Finding:
    (finding,) = [f for f in found.about(topic) if f.name == name]
    return finding


def test_python_project_with_requirements(tmp_path: Path) -> None:
    found = profile(
        tmp_path,
        {
            "requirements.txt": "# web\nFlask==2.0.3  # pinned\n-r more/base.txt\nodd @@ line\n--index-url https://x\n",
            "more/base.txt": "requests>=2.31; python_version < '4'\nsix\n-r ../requirements.txt\n",
            "requirements-dev.txt": "pytest==9.0.2\n",
            "app.py": "",
        },
    )
    flask = find(found, "dependency", "Flask")
    assert (flask.value, flask.basis, flask.source, flask.line) == (
        "==2.0.3",
        "declared",
        "requirements.txt",
        2,
    )
    requests = find(found, "dependency", "requests")
    assert (requests.value, requests.source, requests.line) == (">=2.31", "more/base.txt", 1)
    assert "python_version" in requests.note
    assert find(found, "dependency", "six").note == "any version"
    assert find(found, "dependency", "odd @@ line").basis == "unknown"
    runner = find(found, "test_runner", "pytest")
    assert (runner.basis, runner.source) == ("inferred", "requirements-dev.txt")
    runtime = find(found, "runtime", "python")
    assert (runtime.basis, runtime.value, runtime.source) == ("unknown", image_runtimes()["python"], "")
    assert found.setup == (
        "python -m pip install -r requirements.txt",
        "python -m pip install -r requirements-dev.txt",
    )
    assert found.regression == ("python -m pytest",)


def test_python_project_with_pyproject_and_lockfile(tmp_path: Path) -> None:
    pyproject = """[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "x"
requires-python = ">=3.10,<3.13"
dependencies = ["Typing_Extensions>=4"]

[project.optional-dependencies]
test = ["pytest"]
docs = ["sphinx"]

[tool.pytest.ini_options]
addopts = "-q"
"""
    lock = (
        '[[package]]\nname = "typing-extensions"\nversion = "4.12.2"\n\n'
        '[[package]]\nname = "other"\nversion = "1"\n'
    )
    found = profile(tmp_path, {"pyproject.toml": pyproject, "uv.lock": lock})
    declared, chosen = found.about("runtime")
    assert (declared.value, declared.basis, declared.line) == (">=3.10,<3.13", "declared", 7)
    assert (chosen.value, chosen.basis) == ("3.12", "inferred")
    assert find(found, "locked_version", "typing-extensions").value == "4.12.2"
    assert [f.name for f in found.about("locked_version")] == ["typing-extensions"]
    assert find(found, "package_manager", "uv").basis == "inferred"
    assert find(found, "test_runner", "pytest").basis == "declared"
    assert found.setup == (
        "mise use --global --quiet python@3.12",
        "python -m pip install -e '.[test]'",
    )


def test_node_project(tmp_path: Path) -> None:
    package = """{
  "engines": { "node": ">=18 <23" },
  "scripts": { "test": "node --test", "build": "tsc" },
  "dependencies": { "csv-parse": "^7.0.0" },
  "devDependencies": { "typescript": "5.9.2" }
}
"""
    lock = '{"packages": {"": {}, "node_modules/csv-parse": {"version": "7.0.3"}}}'
    found = profile(
        tmp_path, {"package.json": package, "package-lock.json": lock, ".env.example": "API_KEY=real-value\n"}
    )
    assert find(found, "dependency", "csv-parse").line == 4
    assert find(found, "dependency", "typescript").note == "devDependencies"
    assert find(found, "locked_version", "csv-parse").value == "7.0.3"
    assert find(found, "script", "build").value == "tsc"
    assert find(found, "test_runner", "node --test").basis == "inferred"
    assert find(found, "environment_variable", "API_KEY").value == ""
    assert "real-value" not in found.model_dump_json()
    assert found.setup == ("mise use --global --quiet node@22", "npm ci")
    assert found.regression == ("npm test",)


@pytest.mark.parametrize(
    ("files", "setup"),
    [
        ({"package.json": "{}"}, ()),
        ({"package.json": '{"dependencies": {"a": "1"}}'}, ("npm install",)),
        ({"package.json": "{}", ".nvmrc": "v20.11.1\n"}, ("mise use --global --quiet node@20.11.1",)),
        ({"package.json": "{}", ".nvmrc": "26\n"}, ()),
        ({"package.json": "{}", ".nvmrc": "lts/iron\n"}, ()),
        ({"a.py": "", ".python-version": "3.12\n"}, ("mise use --global --quiet python@3.12",)),
        ({"a.py": "", ".tool-versions": "python 3.11.9\n"}, ("mise use --global --quiet python@3.11.9",)),
        ({"a.py": "", ".python-version": "3.12; rm -rf /\n"}, ()),
        ({"README.md": "hi"}, ()),
        ({"package.json": "{}", "yarn.lock": ""}, None),
        ({"package.json": '{"packageManager": "pnpm@9.1.0"}'}, None),
        ({"Pipfile": ""}, None),
        # Both languages are used for real only if both have a manifest.
        ({"package.json": '{"dependencies": {"a": "1"}}', "tools/x.py": ""}, ("npm install",)),
    ],
)
def test_setup_commands(tmp_path: Path, files: dict[str, str], setup: tuple[str, ...] | None) -> None:
    found = profile(tmp_path, files)
    assert found.setup == setup
    if setup is None:
        assert "isn't supported yet" in found.setup_note


def test_what_cannot_be_read_is_unknown_and_not_guessed(tmp_path: Path) -> None:
    found = profile(
        tmp_path,
        {
            "package.json": '{"dependencies": {"a": "1",}}',
            "pyproject.toml": "[project\n",
            "setup.cfg": "no section\n",
            "setup.py": "import os; os.system('touch PWNED')\n",
        },
    )
    assert {(f.name, f.basis) for f in found.about("manifest")} == {
        ("package.json", "unknown"),
        ("pyproject.toml", "unknown"),
        ("setup.cfg", "unknown"),
        ("setup.py", "unknown"),
    }
    assert found.about("dependency") == []
    assert not list(tmp_path.rglob("PWNED"))


def test_strange_manifests_do_no_harm(tmp_path: Path) -> None:
    found = profile(
        tmp_path,
        {
            "package.json": '{"dependencies": ["a"], "scripts": "x", "engines": 5, "volta": null}',
            "pyproject.toml": 'project = 3\ntool = "x"\n[dependency-groups]\n"a; rm" = ["pytest"]\n',
            "package-lock.json": "[]",
        },
    )
    assert found.setup == ("npm ci",)


def test_profiles_only_the_chosen_folder(tmp_path: Path) -> None:
    files = {"package.json": "{}", "api/requirements.txt": "six\n", "api/main.py": ""}
    found = profile(tmp_path, files, "api")
    assert found.languages == ("python",)
    assert find(found, "dependency", "six").source == "requirements.txt"


def test_links_are_not_followed(tmp_path: Path) -> None:
    (tmp_path / "outside.txt").write_text("secret-package==1\n")
    root = make_repo(tmp_path / "repo", {"a.py": ""})
    (root / "requirements.txt").symlink_to(tmp_path / "outside.txt")
    git(root, "add", "-A")
    with freeze_repo(root) as repo:
        assert "secret-package" not in profile_repo(repo).model_dump_json()


@pytest.mark.parametrize(
    ("wanted", "allowed"),
    [
        (">=18", {18, 20, 22}), ("^20.1.0", {20}), ("~20.1", set()), ("20", {20}), ("20.x", {20}),
        ("*", {18, 20, 22}),
        (">=18 <21", {18, 20}), ("^18 || >=22", {18, 22}), ("18 - 20", {18, 20}), ("<20", {18}),
        (">20", {22}),
        ("<=20", {18, 20}), ("lts/*", set()), ("", set()), (">= 20", {20, 22}),
    ],
)  # fmt: skip
def test_npm_version_ranges(wanted: str, allowed: set[int]) -> None:
    assert {major for major in (18, 20, 22) if node_range_allows(wanted, major)} == allowed
