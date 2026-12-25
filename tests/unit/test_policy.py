import asyncio
import json

import pytest

from newcomer.investigate.policy import (
    Policy,
    check_shell,
    new_files,
    protected_parts,
    shell_state,
    why_protected,
)
from newcomer.investigate.schemas import (
    Edit,
    Intervene,
    Observe,
    OutputExpectation,
    Proposal,
    ReproductionSpec,
    SetRuntime,
    SetVariable,
    TargetExpectation,
    Violation,
)
from newcomer.sandbox.container import FileChanges, FileInContainer, parse_changes

PACKAGE = json.dumps({"scripts": {"test": "node --test"}, "dependencies": {"a": "1.0.0"}})
FILES = {
    "app.py": "x = 1\n",
    "tests/test_app.py": "assert True\n",
    "conf/settings.json": "{}",
    "package.json": PACKAGE,
    "pyproject.toml": '[project]\ndependencies = ["a==1"]\n[tool.pytest.ini_options]\naddopts = "-q"\n',
    "scripts/smoke.sh": "python app.py\n",
    "Makefile": "all:\n\ttrue\n",
}


def policy(command: str = "python -m pytest") -> Policy:
    def read(path: str) -> bytes:
        return FILES[path].encode()

    return Policy(ReproductionSpec(setup=(), command=command, timeout_seconds=9), FILES, read)


def change(*changes: Edit | SetVariable | SetRuntime) -> Proposal:
    return Proposal(
        hypothesis_id="H1", action=Intervene(changes=changes), expectation=TargetExpectation(result="passes")
    )


def refused(*changes: Edit | SetVariable, command: str = "python -m pytest") -> str:
    return " ".join(v.reason for v in policy(command).check_proposal(change(*changes)))


@pytest.mark.parametrize(
    "path",
    [
        "tests/data.json", "src/test/App.java", "test_app.py", "app_test.py", "conftest.py", "src/a.test.ts",
        "src/a.spec.jsx", "test.js", "test-math.mjs", "__snapshots__/a.snap", "Tests/A.py", "pytest.ini",
        "tox.ini", "jest.config.js", "vitest.config.mts", ".mocharc.yml", ".npmrc", ".coveragerc",
        ".github/workflows/ci.yml", ".gitlab-ci.yml", ".circleci/config.yml", "Jenkinsfile",
        "scripts/verify.sh", "check_output.py", "run-tests.sh", "tests",
    ],
)  # fmt: skip
def test_what_decides_about_the_failure_is_protected(path: str) -> None:
    assert why_protected(path)


@pytest.mark.parametrize(
    "path",
    [
        "app.py", "src/main.js", "requirements.txt", "config/default.json", "latest.py", "contest.js",
        "attestation.py", "src/checkout.py", "package-lock.json", ".python-version", "README.md",
        "src/citations.py", "protest/index.js",
    ],
)  # fmt: skip
def test_what_may_be_the_cause_is_not_protected(path: str) -> None:
    assert not why_protected(path)


# --- Proposals ---


def test_edits_of_protected_and_unknown_files_are_refused() -> None:
    assert not refused(Edit(path="app.py", old="1", new="2"))
    assert "belongs to the tests" in refused(Edit(path="tests/test_app.py", old="True", new="1"))
    assert "not a file that git tracks" in refused(Edit(path="nothing.py", old="a", new="b"))


def test_only_the_part_of_a_shared_file_that_starts_tests_is_protected() -> None:
    assert not refused(Edit(path="package.json", old="1.0.0", new="2.0.0"))
    assert "configures or starts the tests" in refused(
        Edit(path="package.json", old="node --test", new="true")
    )
    assert "can no longer be read" in refused(Edit(path="package.json", old='{"scripts"', new='"scripts"'))
    assert not refused(Edit(path="pyproject.toml", old="a==1", new="a==2"))
    assert "configures or starts the tests" in refused(
        Edit(path="pyproject.toml", old="-q", new="-k nothing")
    )
    # Two edits that are only harmful together.
    first = Edit(path="package.json", old="node --test", new="PLACE")
    assert refused(first, Edit(path="package.json", old="PLACE", new="true"))


def test_a_script_that_the_contract_runs_is_protected() -> None:
    edit = Edit(path="scripts/smoke.sh", old="app", new="other")
    assert not refused(edit)
    assert "contract runs it" in refused(edit, command="bash scripts/smoke.sh")
    assert "contract runs it" in refused(Edit(path="Makefile", old="true", new=":"), command="make all")
    # But not the program itself: it is what may need a repair.
    assert not refused(Edit(path="app.py", old="1", new="2"), command="python app.py")


@pytest.mark.parametrize(
    "variable",
    [("PATH", "/x"), ("BASH_ENV", "x"), ("PYTEST_ADDOPTS", "-k no"), ("npm_config_script_shell", "x"),
     ("PYTHONOPTIMIZE", "1"), ("LD_PRELOAD", "x"), ("NODE_OPTIONS", "--require ./x.js")],
)  # fmt: skip
def test_variables_that_can_replace_the_command_are_refused(variable: tuple[str, str]) -> None:
    assert "may not be set" in refused(SetVariable(name=variable[0], value=variable[1]))


def test_ordinary_variables_are_fine() -> None:
    assert not refused(
        SetVariable(name="DATABASE_URL", value="x"), SetVariable(name="PYTHONPATH", value="src")
    )
    assert not refused(SetVariable(name="NODE_OPTIONS", value="--openssl-legacy-provider"))


def test_protected_parts() -> None:
    assert protected_parts("a/package.json", PACKAGE.encode()) == {"scripts": {"test": "node --test"}}
    assert protected_parts("setup.cfg", b"[metadata]\nname=x\n[tool:pytest]\naddopts=-q\n") == {
        "tool:pytest": {"addopts": "-q"}
    }
    for path, broken in (("package.json", b"[]"), ("package.json", b"\xff"), ("pyproject.toml", b"[a")):
        with pytest.raises(ValueError):
            protected_parts(path, broken)


# --- Changes in the container ---


def check(
    listing: str,
    there: dict[str, FileInContainer] | None = None,
    *,
    after: bool = True,
    observing: bool = False,
    already: dict[str, FileInContainer | None] | None = None,
    usual: str = "",
) -> list[Violation]:
    async def look_at(path: str) -> FileInContainer | None:
        return (there or {}).get(path, FileInContainer("directory"))

    listed = "".join(f"{line[:2]}/work/repo/{line[2:]}\n" for line in listing.split("|") if line)
    return asyncio.run(
        policy().check_changes(
            FileChanges(parse_changes(listed), True),
            look_at,
            when="after_target" if after else "before_target",
            observing=observing,
            already=already,
            usual=usual.split("|"),
        )
    )


@pytest.mark.parametrize(
    "listing",
    ["C tests|C tests/test_app.py", "D tests/test_app.py", "D tests", "A conftest.py", "A tests/test_new.py",
     "A sub/pytest.ini", "A tests/odd\nname.py"],
)  # fmt: skip
def test_changes_of_protected_files_are_found(listing: str) -> None:
    assert check(listing)


def test_ordinary_changes_are_fine() -> None:
    assert not check("C app.py|A out.txt|A node_modules/x/test/a.js|C .git/index|D conf|A build/a.py")


def test_a_folder_of_tests_that_became_a_link_is_found() -> None:
    """Docker reports only "changed" for it, just as if a file had been added to it."""
    assert not check("C tests")
    assert "was replaced" in check("C tests", {"/work/repo/tests": FileInContainer("link")})[0].reason


def test_caches_are_fine_only_if_the_failing_command_made_them() -> None:
    cache = "C tests|A tests/__pycache__|A tests/__pycache__/test_app.cpython-314.pyc"
    assert not check(cache)
    assert check(cache, after=False), "a planted cache can replace a test without changing its file"


def test_new_files_that_the_command_always_makes_are_fine() -> None:
    assert check("A tests/out.txt")
    assert not check("A tests/out.txt", usual="tests/out.txt")
    assert check("A tests/out.txt", usual="tests/out.txt", after=False)
    assert check("C tests/test_app.py", usual="tests/test_app.py")


def test_shared_files_are_compared_by_content() -> None:
    def there(content: str) -> dict[str, FileInContainer]:
        return {"/work/repo/package.json": FileInContainer("file", content.encode())}

    assert not check("C package.json", there(PACKAGE.replace("1.0.0", "3.0.0")))
    assert check("C package.json", there(PACKAGE.replace("node --test", "true")))
    assert check("C package.json", {"/work/repo/package.json": FileInContainer("link")})
    assert check("D package.json")


def test_an_observation_may_not_change_the_project() -> None:
    assert not check("C app.py")
    assert check("C app.py", observing=True)
    assert check("D conf", observing=True)
    assert not check("A notes.txt", observing=True)
    # What its own changes did is no reason to refuse it, but what its command did is.
    before: dict[str, FileInContainer | None] = {"app.py": FileInContainer("file", b"changed")}
    same, other = ({"/work/repo/app.py": FileInContainer("file", c)} for c in (b"changed", b"again"))
    assert not check("C app.py", same, observing=True, already=before)
    assert check("C app.py", other, observing=True, already=before)


def test_changes_that_can_not_all_be_read_are_not_trusted() -> None:
    async def look_at(path: str) -> None:
        return None

    checked = policy().check_changes(FileChanges((), False), look_at, when="after_target")
    assert "Too many files" in asyncio.run(checked)[0].reason
    removed = FileChanges(parse_changes("D /work\n"), True)
    assert asyncio.run(policy().check_changes(removed, look_at, when="after_target"))


def test_names_with_line_breaks_hide_nothing() -> None:
    changes = parse_changes("A /work/repo/a\nb\nC /work/repo/x\nA /work/repo/fake\n")
    assert [(c.kind, c.path) for c in changes] == [
        ("A", "/work/repo/a\nb"), ("C", "/work/repo/x"), ("A", "/work/repo/fake"),
    ]  # fmt: skip
    assert new_files(FileChanges(changes, True)) == {"a\nb", "fake"}
    assert parse_changes("") == ()


# --- The shell ---


def test_what_an_installer_leaves_in_the_shell_is_found() -> None:
    variables = 'declare -x A="1"\ndeclare -- LOCAL="x"\ndeclare -x PATH="/bin"\ndeclare -x PWD="/a"\n'
    before = shell_state(variables, "f ()\n{\n true\n}\n")
    assert before[0] == {"A": '"1"', "PATH": '"/bin"'}
    setting = change(SetVariable(name="A", value="2"))
    runtime = change(SetRuntime(language="python", version="3.12"))
    other_a = shell_state(variables.replace('A="1"', 'A="2"'), before[1])
    other_path = shell_state(variables.replace("/bin", "/new"), before[1])
    assert not check_shell(before, other_a, setting)
    assert not check_shell(before, other_path, runtime)
    assert "PATH" in check_shell(before, other_path, setting)[0].reason
    assert "functions changed" in check_shell(before, (before[0], "python () { true; }"), setting)[0].reason


def test_an_observation_has_nothing_to_check_before() -> None:
    look = Proposal(
        hypothesis_id="H1", action=Observe(command="rm -r tests"), expectation=OutputExpectation(exit_code=0)
    )
    assert policy().check_proposal(look) == []


# --- Repairs ---


def refused_repair(*edits: Edit) -> str:
    return " ".join(violation.reason for violation in policy().check_repair(edits))


def test_a_repair_follows_the_rules_for_experiments() -> None:
    assert refused_repair(Edit(path="app.py", old="x = 1", new="x = 2")) == ""
    assert "belongs to the tests" in refused_repair(Edit(path="tests/test_app.py", old="True", new="1"))
    assert "configures or starts" in refused_repair(Edit(path="package.json", old="node --test", new="true"))
    assert "tracks" in refused_repair(Edit(path="new.py", old="a", new="b"))


@pytest.mark.parametrize(
    "text",
    [
        "import pytest; pytest.skip('later')",
        "@pytest.mark.xfail",
        "raise unittest.SkipTest",
        "test.only('a', f)",
        "xit('a', f)",
        "__test__ = False",
        "def pytest_collection_modifyitems(items):",
    ],
)
def test_a_repair_may_not_skip_tests_from_other_files(text: str) -> None:
    edit = Edit(path="app.py", old="x = 1", new=text)
    assert "can skip or deselect tests" in refused_repair(edit)
    # Text that was there before is no reason to refuse.
    assert refused_repair(Edit(path="app.py", old=text, new=f"{text} # note")) == ""


def test_words_that_only_look_like_skipping_are_fine() -> None:
    assert refused_repair(Edit(path="app.py", old="x = 1", new="exit(1); row.skip(); page.only")) == ""


def test_a_repair_must_be_small_and_do_what_it_says() -> None:
    many = [Edit(path=f"src/{n}.py", old="a", new="b") for n in range(6)]
    assert "At most 5" in refused_repair(*many)
    assert policy().check_patch({"app.py"}, {"app.py"}, 200) == []
    assert "At most 200" in policy().check_patch({"app.py"}, {"app.py"}, 201)[0].reason
    assert "other.py" in policy().check_patch({"app.py"}, {"app.py", "other.py"}, 2)[0].reason
    assert policy().check_patch({"app.py"}, set(), 0) != []


def copied(listing: str = "", **changed: str | None) -> list[str]:
    """What is found in a container that the repo was copied into. None deletes a file."""
    files = {**FILES, **{name.replace("__", "/").replace("_dot_", "."): c for name, c in changed.items()}}

    async def read_tree(path: str) -> dict[str, FileInContainer]:
        place = path.removeprefix("/work/repo/")
        return {
            name: FileInContainer("link") if content == "LINK" else FileInContainer("file", content.encode())
            for name, content in files.items()
            if content is not None and name.split("/")[0] == place
        }

    found = FileChanges(parse_changes(listing), True)
    violations = asyncio.run(policy().check_copy(found, read_tree, when="after_target"))
    return [violation.path for violation in violations]


ALL_ADDED = "A /work/repo\nA /work/repo/tests\nA /work/repo/tests/test_app.py\nA /work/repo/app.py\n"


def test_in_a_copied_repo_protected_files_are_compared_by_content() -> None:
    assert copied(ALL_ADDED) == []
    assert copied(app_dot_py="x = 3") == []
    for content in ("", None, "LINK"):
        assert copied(tests__test_app_dot_py=content) == ["tests/test_app.py"]
    assert copied(package_dot_json=PACKAGE.replace("1.0.0", "2.0.0")) == []
    assert copied(package_dot_json=PACKAGE.replace("node --test", "true")) == ["package.json"]
    assert copied(package_dot_json=None) == ["package.json"]


def test_in_a_copied_repo_new_test_settings_are_found() -> None:
    assert copied(f"{ALL_ADDED}A /work/repo/conftest.py\n") == ["conftest.py"]
    assert copied(f"{ALL_ADDED}A /work/repo/tests/__pycache__\nA /work/repo/out.txt\n") == []
