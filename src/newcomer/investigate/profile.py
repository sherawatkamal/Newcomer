"""Reads what a repo says about itself. Only parses files: nothing from the repo is run."""

import configparser
import json
import re
import shlex
import tomllib
from collections.abc import Iterator
from importlib.resources import files as package_files
from typing import Any, Literal

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version

from newcomer.investigate.schemas import Basis, Finding, RepoProfile
from newcomer.repo.frozen import FrozenRepo

MAX_FILE_BYTES = 20_000_000
PYTHONS = ("3.14", "3.13", "3.12", "3.11", "3.10", "3.9", "3.8")
NODES = (26, 24, 22, 20, 18, 16, 14)
_TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")
_PINNED = re.compile(r"v?(\d+(?:\.\d+){0,2})")


def profile_repo(repo: FrozenRepo, folder: str = ".") -> RepoProfile:
    return _Profiler(repo, folder).profile()


def image_runtimes() -> dict[str, str]:
    """The versions that the sandbox image has, read from its Dockerfile."""
    text = package_files("newcomer.sandbox").joinpath("Dockerfile").read_text()
    return dict(re.findall(r"\b(node|python)@(\d[\d.]*)", text))


class _Profiler:
    def __init__(self, repo: FrozenRepo, folder: str) -> None:
        self.repo = repo
        self.prefix = "" if folder == "." else f"{folder}/"
        self.folder = folder
        self.files = {
            file.path.removeprefix(self.prefix)
            for file in repo.files
            if file.kind == "file" and file.path.startswith(self.prefix)
        }
        self.findings: list[Finding] = []
        self.requirement_files: list[str] = []

    def profile(self) -> RepoProfile:
        self._languages()
        self._runtime_files()
        python = self._python() if "python" in self.languages else None
        node = self._node() if "node" in self.languages else None
        self._environment_variables()

        setup: list[str] | None = []
        notes = []
        for language, commands in (("python", python), ("node", node)):
            if language not in self.languages:
                continue
            if commands is None:
                setup = None
                notes.append(self._why_no_setup(language))
            elif setup is not None:
                setup += self._use_runtime(language) + commands
        return RepoProfile(
            folder=self.folder,
            languages=self.languages,
            findings=tuple(self.findings),
            setup=None if setup is None else tuple(setup),
            setup_note=" ".join(notes),
            regression=self._regression(),
        )

    # --- Files ---

    def _add(
        self,
        topic: Any,
        name: str,
        value: str = "",
        basis: Basis = "declared",
        source: str = "",
        near: str = "",
        note: str = "",
    ) -> None:
        """`near` is a text on the line that says so."""
        line = _line_of(self._text(source), near) if source and near else None
        self.findings.append(
            Finding(topic=topic, name=name, value=value, basis=basis, source=source, line=line, note=note)
        )

    def _text(self, name: str) -> str:
        """Empty if there is no such file, or it is a link."""
        if name not in self.files:
            return ""
        content = self.repo.read(self.prefix + name)
        return content.decode("utf-8", "replace") if len(content) <= MAX_FILE_BYTES else ""

    def _table(self, name: str) -> dict[str, Any]:
        """A JSON or TOML file. A broken one is a finding: it may even be the cause of the failure."""
        text = self._text(name)
        if not text:
            return {}
        try:
            data = json.loads(text) if name.endswith(".json") else tomllib.loads(text)
        except (ValueError, RecursionError) as error:
            self._add("manifest", name, basis="unknown", source=name, note=f"can't be read: {error}")
            return {}
        return data if isinstance(data, dict) else {}

    # --- Languages and runtimes ---

    def _languages(self) -> None:
        signs = {
            "python": ["pyproject.toml", "setup.py", "setup.cfg", "Pipfile", *self._requirements_in_root()],
            "node": ["package.json"],
        }
        found: list[Literal["python", "node"]] = []
        for language, manifests in signs.items():
            source = next((name for name in manifests if name in self.files), "")
            if not source:
                endings = (".py",) if language == "python" else (".js", ".mjs", ".cjs", ".ts")
                source = next((name for name in sorted(self.files) if name.endswith(endings)), "")
            if source:
                found.append("python" if language == "python" else "node")
                self._add("language", language, basis="inferred", source=source)
        # Stray scripts don't make a second language when the other one has a manifest.
        with_manifest = [name for name in found if any(sign in self.files for sign in signs[name])]
        self.languages = tuple(with_manifest or found)

    def _requirements_in_root(self) -> list[str]:
        names = [
            n for n in self.files if re.fullmatch(r"requirements[\w.-]*\.txt|[\w-]+-requirements\.txt", n)
        ]
        return sorted(names, key=lambda name: (name != "requirements.txt", name))

    def _runtime_files(self) -> None:
        for name, runtime in (
            (".python-version", "python"),
            ("runtime.txt", "python"),
            (".nvmrc", "node"),
            (".node-version", "node"),
        ):
            lines = [line.strip() for line in self._text(name).splitlines()]
            wanted = next((line for line in lines if line and not line.startswith("#")), "")
            if wanted:
                self._add("runtime", runtime, wanted.removeprefix("python-"), source=name, near=wanted)
        for line in self._text(".tool-versions").splitlines():
            words = line.split("#")[0].split()
            if len(words) >= 2 and words[0] in ("python", "node", "nodejs"):
                self._add(
                    "runtime", words[0].removesuffix("js"), words[1], source=".tool-versions", near=line
                )

    def _use_runtime(self, language: str) -> list[str]:
        """The command that switches to the declared version, if the image has another one."""
        image = image_runtimes()[language]
        declared = [f for f in self.about("runtime", language) if f.basis == "declared"]
        if not declared:
            self._add(
                "runtime", language, image, "unknown", note="nothing declared; using the image's version"
            )
            return []
        choice = ""
        # An exact pin says more than a range.
        for finding in sorted(declared, key=lambda f: _PINNED.fullmatch(f.value) is None):
            choice = _choose(language, finding.value, image)
            if choice:
                break
        if not choice:
            note = f"can't tell which version {declared[0].value!r} means; using the image's version"
            self._add("runtime", language, image, "unknown", note=note)
            return []
        if choice == image:
            return []
        self._add(
            "runtime", language, choice, "inferred", finding.source, note=f"chosen for {finding.value!r}"
        )
        return [f"mise use --global --quiet {language}@{choice}"]

    def about(self, topic: str, name: str) -> list[Finding]:
        return [f for f in self.findings if f.topic == topic and f.name == name]

    # --- Python ---

    def _python(self) -> list[str] | None:
        project = self._pyproject()
        self._setup_cfg()
        listed = self._requirements_in_root()
        seen: set[str] = set()
        for name in listed:
            self._requirements(name, seen)
        for lockfile, manager in (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv")):
            if lockfile in self.files:
                self._add("lockfile", lockfile, basis="declared", source=lockfile)
                self._add("package_manager", manager, basis="inferred", source=lockfile)
                if lockfile != "Pipfile.lock":
                    self._locked_python(lockfile)
        self._python_tests()

        commands = []
        if "requirements.txt" in listed:
            commands.append("python -m pip install -r requirements.txt")
        # Others are often for one purpose only. Those with test tools are needed to run the tests.
        for name in listed:
            if name != "requirements.txt" and re.search(r"(?i)test|dev", name):
                commands.append(f"python -m pip install -r {shlex.quote(name)}")
        if project is not None:
            commands.append(project)
        elif "setup.py" in self.files:
            self._add(
                "manifest", "setup.py", basis="unknown", source="setup.py", note="a program, so not read"
            )
            commands.append("python -m pip install -e .")
        if not commands and "Pipfile" in self.files:
            return None
        return commands

    def _pyproject(self) -> str | None:
        """Records what it says. Returns how to install the project, if it is meant to be installed."""
        name = "pyproject.toml"
        data = self._table(name)
        project = _dict(data.get("project"))
        if wanted := project.get("requires-python"):
            self._add("runtime", "python", str(wanted), source=name, near="requires-python")
        for text in _strings(project.get("dependencies")):
            self._requirement(text, name)
        extras = _dict(project.get("optional-dependencies"))
        for extra, texts in extras.items():
            for text in _strings(texts):
                self._requirement(text, name, note=f"extra {extra!r}")
        groups = _dict(data.get("dependency-groups"))
        for group, texts in groups.items():
            for text in _strings(texts):
                self._requirement(text, name, note=f"group {group!r}")

        poetry = _dict(_dict(data.get("tool")).get("poetry"))
        for package, wanted in _dict(poetry.get("dependencies")).items():
            version = wanted if isinstance(wanted, str) else str(_dict(wanted).get("version", ""))
            topic = "runtime" if package == "python" else "dependency"
            self._add(topic, package, version, source=name, near=package)
        backend = _dict(data.get("build-system")).get("build-backend")
        if not (project or poetry or backend):
            return None

        # Test tools are often in an extra or a group.
        has_tests = [e for e, t in extras.items() if _names_test_tool(_strings(t)) and _is_plain(e)]
        test_groups = [g for g, t in groups.items() if _names_test_tool(_strings(t)) and _is_plain(g)]
        target = f"'.[{','.join(has_tests)}]'" if has_tests else "."
        options = "".join(f" --group {group}" for group in test_groups)
        return f"python -m pip install{options} -e {target}"

    def _setup_cfg(self) -> None:
        text = self._text("setup.cfg")
        if not text:
            return
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read_string(text)
        except configparser.Error as error:
            note = f"can't be read: {error.message}"
            self._add("manifest", "setup.cfg", basis="unknown", source="setup.cfg", note=note)
            return
        if wanted := parser.get("options", "python_requires", fallback=""):
            self._add("runtime", "python", wanted, source="setup.cfg", near="python_requires")
        for line in parser.get("options", "install_requires", fallback="").splitlines():
            if line.strip():
                self._requirement(line.strip(), "setup.cfg")

    def _requirements(self, name: str, seen: set[str]) -> None:
        if name in seen:
            return
        seen.add(name)
        for line in self._text(name).replace("\\\n", " ").splitlines():
            text = re.sub(r"(^|\s)#.*", "", line).strip()
            text = re.split(r"\s--(?:hash|config-settings|global-option)\b", text)[0].strip()
            if include := re.match(r"(?:-r|--requirement|-c|--constraint)[\s=]*(\S+)", text):
                folder = name.rpartition("/")[0]
                self._requirements(f"{folder}/{include[1]}".lstrip("/"), seen)
            elif text and not text.startswith("-"):
                self._requirement(text, name)

    def _requirement(self, text: str, source: str, note: str = "") -> None:
        try:
            parsed = Requirement(text)
        except InvalidRequirement:
            self._add("dependency", text, basis="unknown", source=source, near=text, note="can't be read")
            return
        value = str(parsed.specifier) or (f"from {parsed.url}" if parsed.url else "")
        marker = f"only if {parsed.marker}" if parsed.marker else ""
        notes = "; ".join(part for part in (note, marker, "" if value else "any version") if part)
        self._add("dependency", parsed.name, value, source=source, near=text, note=notes)

    def _locked_python(self, lockfile: str) -> None:
        direct = {_canonical(f.name) for f in self.findings if f.topic == "dependency"}
        packages = self._table(lockfile).get("package")
        for package in packages if isinstance(packages, list) else []:
            name, version = str(_dict(package).get("name", "")), str(_dict(package).get("version", ""))
            if _canonical(name) in direct:
                self._add("locked_version", name, version, source=lockfile, near=f'name = "{name}"')

    def _python_tests(self) -> None:
        for source, sign in (
            ("pytest.ini", "[pytest]"),
            ("pyproject.toml", "[tool.pytest"),
            ("setup.cfg", "[tool:pytest]"),
            ("tox.ini", "[pytest]"),
        ):
            if sign in self._text(source):
                self._add("test_runner", "pytest", source=source, near=sign, note="has its settings")
                return
        if listed := next((f for f in self.findings if f.topic == "dependency" and f.name == "pytest"), None):
            self._add(
                "test_runner", "pytest", "", "inferred", listed.source, near="pytest", note="is a dependency"
            )
            return
        tests = sorted(name for name in self.files if _TEST_FILE.search(name))
        for name in tests[:20]:
            for module, runner in (("pytest", "pytest"), ("unittest", "unittest")):
                if re.search(rf"^\s*(import|from) {module}\b", self._text(name), re.MULTILINE):
                    self._add(
                        "test_runner", runner, "", "inferred", name, near=module, note="imported by a test"
                    )
                    return
        if tests:
            self._add("test_runner", "python", "", "unknown", tests[0], note="has tests, but no known runner")

    # --- Node ---

    def _node(self) -> list[str] | None:
        name = "package.json"
        data = self._table(name)
        if wanted := _dict(data.get("engines")).get("node"):
            self._add("runtime", "node", str(wanted), source=name, near='"node"')
        if wanted := _dict(data.get("volta")).get("node"):
            self._add("runtime", "node", str(wanted), source=name, near='"volta"')
        count = 0
        for kind in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            for package, version in _dict(data.get(kind)).items():
                note = "" if kind == "dependencies" else kind
                self._add("dependency", package, str(version), source=name, near=f'"{package}"', note=note)
                count += 1
        for script, command in _dict(data.get("scripts")).items():
            self._add("script", script, str(command), source=name, near=f'"{script}":')
        self._node_tests(_dict(data.get("scripts")))

        manager = str(data.get("packageManager", "")).split("@")[0]
        if manager:
            self._add(
                "package_manager", manager, str(data["packageManager"]), source=name, near="packageManager"
            )
        for lockfile, uses in (
            ("package-lock.json", "npm"),
            ("npm-shrinkwrap.json", "npm"),
            ("yarn.lock", "yarn"),
            ("pnpm-lock.yaml", "pnpm"),
            ("bun.lock", "bun"),
        ):
            if lockfile in self.files:
                self._add("lockfile", lockfile, source=lockfile)
                if not manager:
                    manager = uses
                    self._add("package_manager", uses, basis="inferred", source=lockfile)
        if name not in self.files:
            return []
        if manager not in ("", "npm"):
            return None
        if {"package-lock.json", "npm-shrinkwrap.json"} & self.files:
            self._locked_node()
            return ["npm ci"]
        return ["npm install"] if count else []

    def _locked_node(self) -> None:
        lockfile = "package-lock.json" if "package-lock.json" in self.files else "npm-shrinkwrap.json"
        data = self._table(lockfile)
        packages = _dict(data.get("packages")) or _dict(data.get("dependencies"))
        for dependency in [
            f for f in self.findings if f.topic == "dependency" and f.source == "package.json"
        ]:
            for key in (f"node_modules/{dependency.name}", dependency.name):
                if version := _dict(packages.get(key)).get("version"):
                    self._add(
                        "locked_version", dependency.name, str(version), source=lockfile, near=f'"{key}"'
                    )
                    break

    def _node_tests(self, scripts: dict[str, Any]) -> None:
        command = str(scripts.get("test", ""))
        if not command or "no test specified" in command:
            return
        runner = next(
            (r for r in ("vitest", "jest", "mocha", "ava", "tap") if re.search(rf"\b{r}\b", command)), ""
        )
        if re.search(r"\bnode\b.*--test\b", command):
            runner = "node --test"
        basis: Basis = "inferred" if runner else "unknown"
        note = "from the test script" if runner else "the test script uses a runner we don't know"
        self._add("test_runner", runner or "node", command, basis, "package.json", near='"test":', note=note)

    # --- The rest ---

    def _environment_variables(self) -> None:
        """Names only. The values in an example file may be real by mistake."""
        for source in (".env.example", ".env.sample", ".env.template"):
            for name in re.findall(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", self._text(source), re.MULTILINE):
                self._add("environment_variable", name, source=source, near=name)

    def _regression(self) -> tuple[str, ...]:
        commands = []
        for finding in self.findings:
            if finding.topic == "test_runner" and finding.basis != "unknown":
                if finding.source == "package.json":
                    commands.append("npm test")
                elif finding.name in ("pytest", "unittest"):
                    commands.append(f"python -m {finding.name}")
        return tuple(dict.fromkeys(commands))

    def _why_no_setup(self, language: str) -> str:
        others = [
            f.name for f in self.findings if f.topic == "package_manager" and f.name not in ("npm", "uv")
        ]
        manager = others[0] if others else "Pipenv"
        return f"This {language} project uses {manager}, which isn't supported yet."


def _choose(language: str, wanted: str, image: str) -> str:
    """The version to use for a pin or a range. Empty if we can't tell."""
    if pin := _PINNED.fullmatch(wanted.strip()):
        return image if f"{image}.".startswith(f"{pin[1]}.") else pin[1]
    if language == "python":
        try:
            allowed = SpecifierSet(re.sub(r"\s+", "", wanted))
        except InvalidSpecifier:
            return ""
        return next((v for v in PYTHONS if any(Version(f"{v}.{n}") in allowed for n in (0, 99))), "")
    major = int(image.split(".")[0])
    allowed_majors = [m for m in NODES if node_range_allows(wanted, m)]
    if major in allowed_majors:
        return image
    return str(allowed_majors[0]) if allowed_majors else ""


_COMPARATOR = re.compile(r"(\^|~|>=|<=|>|<|=)?\s*v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?")


def node_range_allows(wanted: str, major: int) -> bool:
    """Whether the newest release of a major version is in an npm version range."""
    newest = (major, 9999, 9999)
    return any(_all_allow(part, newest) for part in wanted.split("||"))


def _all_allow(text: str, version: tuple[int, int, int]) -> bool:
    text = re.sub(r"^\s*(\S+)\s+-\s+(\S+)\s*$", r">=\1 <=\2", text).strip()
    comparators = list(_iterate(text))
    return bool(comparators) and all(low <= version < high for low, high in comparators)


def _iterate(text: str) -> Iterator[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """Every comparator as the versions it allows: from the first, up to but without the second."""
    zero, endless = (0, 0, 0), (10**9, 0, 0)
    position = 0
    while position < len(text):
        match = _COMPARATOR.match(text, position)
        if not match:
            yield endless, zero  # not understood, so nothing is allowed
            return
        position = match.end()
        while position < len(text) and text[position].isspace():
            position += 1
        numbers = []
        for part in match.groups()[1:]:
            if part is None or not part.isdecimal():
                break
            numbers.append(int(part))
        if not numbers:
            yield zero, endless
            continue
        major, minor, patch = [*numbers, 0, 0][:3]
        low = (major, minor, patch)
        after = _next(numbers, len(numbers) - 1)
        match match[1]:
            case "^":
                fixed = next((i for i, n in enumerate(numbers) if n), len(numbers) - 1)
                yield low, _next(numbers, fixed)
            case "~":
                yield low, _next(numbers, min(1, len(numbers) - 1))
            case ">=":
                yield low, endless
            case ">":
                yield after, endless
            case "<":
                yield zero, low
            case "<=":
                yield zero, after
            case _:
                yield low, after


def _next(numbers: list[int], index: int) -> tuple[int, int, int]:
    raised = [*numbers[:index], numbers[index] + 1, 0, 0, 0]
    return raised[0], raised[1], raised[2]


def _names_test_tool(requirements: list[str]) -> bool:
    return any(re.match(r"(?i)(pytest|nose2|hypothesis)\b", text) for text in requirements)


def _is_plain(name: str) -> bool:
    return re.fullmatch(r"[\w.-]+", name) is not None


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _dict(value: Any) -> dict[str, Any]:
    """Manifests can contain anything anywhere."""
    return value if isinstance(value, dict) else {}


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _line_of(text: str, near: str) -> int | None:
    position = text.find(near)
    return text.count("\n", 0, position) + 1 if position >= 0 else None
