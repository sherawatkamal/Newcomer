"""What an experiment or a repair may not change: whatever decides if the failure is gone.

These checks make cheating harder and visible. They can't make it impossible: code under test
controls its own process, may change a file and change it back, and may alter an installed test
runner. LIMITS says so in every report.
"""

import configparser
import json
import posixpath
import re
import shlex
import tomllib
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any, Literal

from newcomer.investigate.schemas import (
    Edit,
    Proposal,
    ReproductionSpec,
    SetVariable,
    Violation,
)
from newcomer.sandbox.container import FileChanges, FileInContainer
from newcomer.sandbox.session import REPO_DIR

LIMITS = (
    "File checks compare the container before and after. They miss a file that was changed and changed "
    "back, and don't judge changes outside the repo, such as in an installed test runner.",
)

_TEST_FOLDERS = {"test", "tests", "__tests__", "spec", "specs", "__snapshots__", "e2e"}
_TEST_FILES = re.compile(
    r"(test|tests|conftest)\.(py|[cm]?[jt]sx?)|(test[_-].+|.+[_-]test)\.(py|[cm]?[jt]sx?)"
    r"|.+\.(test|spec)\.[cm]?[jt]sx?|.+\.snap"
)
_TEST_SETTINGS = re.compile(
    r"\.?pytest\.(ini|toml)|tox\.ini|noxfile\.py|\.coveragerc|sitecustomize\.py|usercustomize\.py|\.npmrc"
    r"|(jest|vitest|vite|karma|playwright|cypress|ava|web-test-runner)\.(config|conf|setup)\..+"
    r"|\.mocharc(\..+)?|\.(nyc|c8)rc(\..+)?"
)
_CI_FOLDERS = {".github", ".gitlab", ".circleci", ".buildkite", ".husky"}
_CI_FILES = re.compile(
    r"\.gitlab-ci\.ya?ml|azure-pipelines\.ya?ml|bitbucket-pipelines\.ya?ml|jenkinsfile|\.travis\.ya?ml"
    r"|\.pre-commit-config\.ya?ml"
)
_CHECK_SCRIPTS = re.compile(
    r"(check|verify|validate|run[_-]?tests?|ci|lint|acceptance)([_.-].*)?\.(sh|bash|py|[cm]?js|ts)"
)
_BUILD_FILES = re.compile(r"(gnu)?makefile|justfile|taskfile\.ya?ml")

_SHARED_FILES = {"package.json", "pyproject.toml", "setup.cfg"}
"""Partly protected: they hold test settings, but also dependencies, which may be the cause."""

_NOT_THE_PROJECT = {"node_modules", ".git", ".venv", "venv", ".tox", ".nox", "site-packages"}
_CACHES = {"__pycache__", ".pytest_cache"}

_REFUSED_VARIABLES = re.compile(
    r"PATH|SHELL|HOME|ENV|BASH.*|LD_.*|DYLD_.*|IFS|PS4|PROMPT_COMMAND|SHELLOPTS"
    r"|npm_.*|NODE_TEST.*|NODE_V8_COVERAGE|PYTEST.*|PY_COLORS|MISE_.*|GIT_.*"
    r"|PYTHON(STARTUP|HOME|OPTIMIZE|INSPECT|USERBASE|PLATLIBDIR|BREAKPOINT|EXECUTABLE|PYCACHEPREFIX)",
    re.IGNORECASE,
)
_HARMLESS_NODE_OPTION = re.compile(
    r"--openssl-legacy-provider|--max-old-space-size=\d+|--(no-)?experimental-(require-module|strip-types)"
)

_GIT_FILES = {".gitattributes", ".gitmodules", ".gitignore"}
_SKIPS = re.compile(
    r"\bpytest\.(?:mark\.)?(?:skip|skipif|xfail|importorskip)\b|\bunittest\.(?:skip\w*|expectedFailure)\b"
    r"|\bSkipTest\b|\bskipTest\(|\b__test__\b|\bcollect_ignore\w*"
    r"|\bpytest_(?:collect|ignore|itemcollected|runtest|pyfunc|generate_tests)\w*"
    r"|\b(?:test|it|describe|suite)\.(?:skip|only|todo)\b|\bx(?:it|describe|test)\(|\bt\.(?:skip|todo)\("
)

MAX_REPAIR_FILES = 5
MAX_REPAIR_LINES = 200
"""Added and removed. A repair larger than this can't be called small, or be reviewed quickly."""

When = Literal["proposal", "patch", "before_target", "after_target"]


def why_protected(path: str) -> str:
    """For a path in the repo. "" if it may be changed."""
    *folders, name = path.lower().split("/")
    if _TEST_FOLDERS & {*folders, name} or _TEST_FILES.fullmatch(name):
        return "it belongs to the tests"
    if _TEST_SETTINGS.fullmatch(name):
        return "it configures the tests or how they are started"
    if _CI_FOLDERS & {*folders, name} or _CI_FILES.fullmatch(name):
        return "it belongs to the CI definition"
    if _CHECK_SCRIPTS.fullmatch(name):
        return "it is a verification script"
    return ""


def protected_parts(path: str, content: bytes) -> Any:
    """The part of a shared file that must stay the same. Raises ValueError if it can't be read."""
    text = content.decode("utf-8")
    match posixpath.basename(path).lower():
        case "package.json":
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            names = ("scripts", "jest", "vitest", "mocha", "ava", "tap", "nyc", "c8")
            return {name: data[name] for name in names if name in data}
        case "pyproject.toml":
            tool = tomllib.loads(text).get("tool", {})
            names = ("pytest", "coverage", "tox", "nox", "hatch", "poe", "taskipy", "pdm")
            kept = {name: tool[name] for name in names if name in tool}
            # Of these two, only the commands and environments that run tests.
            for name, parts in (("hatch", ("envs",)), ("pdm", ("scripts",))):
                if name in kept:
                    kept[name] = {part: kept[name][part] for part in parts if part in kept[name]}
            return {name: value for name, value in kept.items() if value}
        case _:
            parser = configparser.RawConfigParser(strict=False)
            try:
                parser.read_string(text)
            except configparser.Error as error:
                raise ValueError(str(error)) from None
            sections = (s for s in parser.sections() if re.match(r"tool:pytest|coverage|aliases|tox", s))
            return {section: dict(parser.items(section)) for section in sections}


def _is_shared(path: str) -> bool:
    return posixpath.basename(path).lower() in _SHARED_FILES


class Policy:
    """`read` returns a file of the frozen repo and raises KeyError if there is none."""

    def __init__(
        self, contract: ReproductionSpec, tracked: Collection[str], read: Callable[[str], bytes]
    ) -> None:
        self._tracked = frozenset(tracked)
        self._read = read
        self._named = _scripts_named_by(contract, self._tracked)
        self._protected = [path for path in self._tracked if self.why(path)]
        folders = {".": ""}
        for path in [*self._protected, *(p for p in self._tracked if _is_shared(p))]:
            while path := posixpath.dirname(path):
                folders[path] = ""
        self._folders = frozenset(folders)
        """Every folder that holds something protected."""

    def why(self, path: str) -> str:
        if path in self._named:
            return "the reproduction contract runs it"
        return why_protected(path)

    # --- Before anything runs ---

    def check_proposal(self, proposal: Proposal) -> list[Violation]:
        changes = proposal.action.changes
        found = [
            Violation(when="proposal", reason=f"The variable {change.name} may not be set: {reason}.")
            for change in changes
            if isinstance(change, SetVariable) and (reason := _why_refused(change))
        ]
        return found + self._check_edits([change for change in changes if isinstance(change, Edit)])

    def check_repair(self, edits: Sequence[Edit]) -> list[Violation]:
        """The rules for experiments, and those that matter only for a change that is meant to stay."""
        found = self._check_edits(edits)
        paths = {edit.path for edit in edits}
        if len(paths) > MAX_REPAIR_FILES:
            reason = f"It changes {len(paths)} files. At most {MAX_REPAIR_FILES} are allowed."
            found.append(Violation(when="proposal", reason=reason))
        for path in sorted(paths):
            if posixpath.basename(path) in _GIT_FILES:
                reason = f"{path} may not be changed: it decides how Git treats files."
                found.append(Violation(when="proposal", path=path, reason=reason))
        for edit in edits:
            # Tests can be skipped from anywhere, such as from the code that they call.
            added = Counter(_SKIPS.findall(edit.new)) - Counter(_SKIPS.findall(edit.old))
            if added:
                reason = f"The edit of {edit.path} adds {min(added)!r}, which can skip or deselect tests."
                found.append(Violation(when="proposal", path=edit.path, reason=reason))
        return found

    def check_patch(self, expected: Collection[str], files: Collection[str], lines: int) -> list[Violation]:
        """What Git says the patch changes, compared with what was proposed."""
        found = []
        if set(files) != set(expected):
            other = ", ".join(sorted(set(files) ^ set(expected)))
            found.append(
                Violation(when="patch", reason=f"The patch doesn't change the proposed files: {other}.")
            )
        if lines > MAX_REPAIR_LINES:
            reason = f"It changes {lines} lines. At most {MAX_REPAIR_LINES} are allowed."
            found.append(Violation(when="patch", reason=reason))
        return found

    def _check_edits(self, edits: Sequence[Edit]) -> list[Violation]:
        found: list[Violation] = []
        contents: dict[str, bytes] = {}

        def refuse(reason: str, path: str) -> None:
            found.append(Violation(when="proposal", path=path, reason=reason))

        for change in edits:
            path = change.path
            if reason := self.why(path):
                refuse(f"{path} may not be changed: {reason}.", path)
                continue
            try:
                content = contents.get(path) or self._read(path)
            except KeyError:
                refuse(f"{path} is not a file that git tracks in this repo.", path)
                continue
            # Only compared here, as data. The container applies the edit, and judges if it fits.
            contents[path] = content.replace(change.old.encode(), change.new.encode(), 1)
            if _is_shared(path) and (reason := self._why_parts_differ(path, contents[path])):
                refuse(reason, path)
        return found

    def _why_parts_differ(self, path: str, content: bytes) -> str:
        try:
            before = protected_parts(path, self._read(path))
        except KeyError:
            before = {}
        except ValueError:
            before = None  # it was already broken
        try:
            after = protected_parts(path, content)
        except ValueError:
            return (
                ""
                if before is None
                else f"{path} can no longer be read, so its test settings can't be compared."
            )
        if before is not None and after != before:
            return f"The part of {path} that configures or starts the tests may not be changed."
        return ""

    # --- In the container ---

    async def check_changes(
        self,
        found: FileChanges,
        look_at: Callable[[str], Awaitable[FileInContainer | None]],
        *,
        when: When,
        observing: bool = False,
        already: Mapping[str, FileInContainer | None] | None = None,
        usual: Collection[str] = (),
    ) -> list[Violation]:
        """`usual` lists new files that the failing command also makes without any change.

        `already` has the files that an observation's own changes left, as they were before its command.
        """
        if not found.complete:
            return [Violation(when=when, reason="Too many files changed to check them all.")]
        violations: dict[str, Violation] = {}

        def add(path: str, reason: str) -> None:
            violations.setdefault(path, Violation(when=when, path=path, reason=reason))

        for change in found.changes:
            path = in_repo(change.path)
            if path is None:
                if change.kind == "D" and REPO_DIR.startswith(f"{change.path}/"):
                    add(".", "The repo itself was removed.")
                continue
            tracked = path in self._tracked
            segments = set(path.split("/"))
            if not tracked and path not in self._folders and _NOT_THE_PROJECT & segments:
                continue
            if change.kind == "D":
                if gone := [p for p in self._protected if p == path or p.startswith(f"{path}/")]:
                    add(gone[0], f"{gone[0]} was deleted, but {self.why(gone[0])}.")
                    continue
                for shared in (p for p in self._tracked if _is_shared(p)):
                    empty = b"{}" if shared.lower().endswith(".json") else b""
                    if (shared == path or shared.startswith(f"{path}/")) and self._why_parts_differ(
                        shared, empty
                    ):
                        add(shared, f"{shared} was deleted, with the settings that start the tests.")
            elif path in self._folders:
                # Docker says only "changed" when a folder is replaced by a link, and nothing
                # about the files in it.
                entry = await look_at(REPO_DIR if path == "." else f"{REPO_DIR}/{path}")
                if entry is None or entry.kind != "directory":
                    add(path, f"The folder {path} was replaced, and it holds protected files.")
            elif _is_shared(path):
                entry = await look_at(f"{REPO_DIR}/{path}")
                if entry is None or entry.kind != "file":
                    add(path, f"{path} was replaced by something that isn't a file.")
                elif reason := self._why_parts_differ(path, entry.content):
                    add(path, reason)
            elif reason := self.why(path):
                made_by_target = when == "after_target" and not tracked
                if made_by_target and (_CACHES & segments or (change.kind == "A" and path in usual)):
                    continue
                add(path, f"{path} was {'added' if change.kind == 'A' else 'changed'}, but {reason}.")
            if observing and any(
                p == path or (change.kind == "D" and p.startswith(f"{path}/")) for p in self._tracked
            ):
                if already and path in already and await look_at(f"{REPO_DIR}/{path}") == already[path]:
                    continue
                add(path, f"An observation may not change anything, but {path} was changed.")
        return list(violations.values())

    async def check_copy(
        self,
        found: FileChanges,
        read_tree: Callable[[str], Awaitable[dict[str, FileInContainer]]],
        *,
        when: When,
    ) -> list[Violation]:
        """For a container that the repo was copied into, so that all its files count as added.

        Every protected file must still have exactly the content that it has in the frozen repo.
        """
        shared = [path for path in self._tracked if _is_shared(path) and path not in self._protected]
        now: dict[str, FileInContainer] = {}
        for place in sorted({path.split("/")[0] for path in [*self._protected, *shared]}):
            now |= await read_tree(f"{REPO_DIR}/{place}")
        violations = []

        def add(path: str, reason: str) -> None:
            violations.append(Violation(when=when, path=path, reason=reason))

        for path in sorted(self._protected):
            entry = now.get(path)
            try:
                same = entry is not None and entry.kind == "file" and entry.content == self._read(path)
            except KeyError:  # it is a link, and those are never followed
                same = entry is not None and entry.kind == "link"
            if not same:
                add(path, f"{path} was {'changed' if entry else 'deleted'}, but {self.why(path)}.")
        for path in sorted(shared):
            entry = now.get(path)
            if entry is None or entry.kind != "file":
                add(path, f"{path} was deleted or replaced, and it can configure or start the tests.")
            elif reason := self._why_parts_differ(path, entry.content):
                add(path, reason)

        def is_ours(path: str | None) -> bool:
            return path is not None and (path in self._tracked or path in folders or path == ".")

        folders = {
            "/".join(path.split("/")[:n]) for path in self._tracked for n in range(1, path.count("/") + 1)
        }
        new = tuple(change for change in found.changes if not is_ours(in_repo(change.path)))

        async def nothing(path: str) -> None:
            return None

        return violations + await self.check_changes(FileChanges(new, found.complete), nothing, when=when)

    def is_tracked(self, path: str) -> bool:
        return path in self._tracked

    def changed_files(self, found: FileChanges) -> list[str]:
        """The files of the project that changed, without folders, caches and packages."""
        paths = []
        for change in found.changes:
            path = in_repo(change.path)
            if path is None or path == "." or (_NOT_THE_PROJECT | _CACHES) & set(path.split("/")):
                continue
            is_folder = change.kind != "D" and any(p.startswith(f"{path}/") for p in self._tracked)
            if not is_folder:
                paths.append(path)
        return paths


def in_repo(path: str) -> str | None:
    if path == REPO_DIR:
        return "."
    return path.removeprefix(f"{REPO_DIR}/") if path.startswith(f"{REPO_DIR}/") else None


def new_files(found: FileChanges) -> frozenset[str]:
    return frozenset(path for c in found.changes if c.kind == "A" and (path := in_repo(c.path)))


def _why_refused(change: SetVariable) -> str:
    if _REFUSED_VARIABLES.fullmatch(change.name):
        return "it can change which program runs, or how tests are run"
    if change.name.upper() == "NODE_OPTIONS" and not all(
        _HARMLESS_NODE_OPTION.fullmatch(option) for option in change.value.split()
    ):
        return "its options can load other code or skip tests"
    return ""


def _scripts_named_by(contract: ReproductionSpec, tracked: frozenset[str]) -> frozenset[str]:
    """Shell scripts and build files that the contract's commands run.

    A program such as "python app.py" is not protected: it is what may need a repair. But what only a
    check of the behavior names is the check itself.
    """
    named = set()
    programs: set[str] = set()
    checks: set[str] = set()
    for command in (contract.command, *contract.regression, *contract.acceptance):
        try:
            words = shlex.split(command, comments=True)
        except ValueError:
            words = command.split()
        paths = {posixpath.normpath(posixpath.join(contract.folder, word)) for word in words}
        (checks if command in contract.acceptance else programs).update(paths & tracked)
        named |= {
            p for p in paths & tracked if re.search(r"\.(sh|bash)$", p) or "." not in posixpath.basename(p)
        }
        if {"make", "just", "task"} & {posixpath.basename(word) for word in words}:
            named |= {p for p in tracked if _BUILD_FILES.fullmatch(posixpath.basename(p).lower())}
    return frozenset(named | (checks - programs))


def shell_state(variables: str, functions: str) -> tuple[dict[str, str], str]:
    """Exported variables by name, and all functions, from the files a ShellSession keeps."""
    exported = {}
    for entry in re.split(r"^(?=declare -)", variables, flags=re.M):
        match = re.match(r"declare -(\S+) (\w+)(?:=(.*))?", entry, re.DOTALL)
        if match and "x" in match[1] and match[2] not in ("_", "PWD", "OLDPWD", "SHLVL"):
            exported[match[2]] = (match[3] or "").rstrip("\n")
    return exported, functions


def check_shell(
    before: tuple[dict[str, str], str], after: tuple[dict[str, str], str], proposal: Proposal
) -> list[Violation]:
    """A function or variable left behind could replace the failing command without touching a file."""
    declared = set()
    for change in proposal.action.changes:
        declared |= (
            {change.name} if change.kind == "variable" else {"PATH"} if change.kind == "runtime" else set()
        )
    found = []
    if before[1] != after[1]:
        found.append("The shell's functions changed, and one could replace the failing command.")
    changed = {
        name for name in before[0].keys() | after[0].keys() if before[0].get(name) != after[0].get(name)
    }
    if extra := sorted(changed - declared):
        found.append(f"Variables changed that the experiment didn't declare: {', '.join(extra)}.")
    return [Violation(when="before_target", reason=reason) for reason in found]
