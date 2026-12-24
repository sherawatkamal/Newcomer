"""Decides whether the README tells the user to do what the agent wants to do.

This keeps the test fair. It isn't a security boundary: the container is.
"""

import posixpath
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Literal

from newcomer.agent.readme import Readme, ReadmeCommand, normalize_words
from newcomer.agent.shell import SimpleCommand, UnparsableError, normalize, split_command

Purpose = Literal["readme", "prerequisite", "look"]
Kind = Literal["exact", "interpreted", "prerequisite", "look", "refused"]


@dataclass
class Decision:
    kind: Kind
    reason: str = ""
    """Why it was refused. Shown to the agent."""
    source_files: list[str] = field(default_factory=list)
    """Project files it opens, or tried to open, that the README never mentions."""
    readme_command: ReadmeCommand | None = None
    new_files: list[str] = field(default_factory=list)
    """Files it creates in a folder the README names. Refuse to run it if one already exists."""

    @property
    def allowed(self) -> bool:
        return self.kind != "refused"

    @property
    def refused_read(self) -> bool:
        return self.kind == "refused" and bool(self.source_files)


class _RefusedError(Exception):
    pass


def check_command(
    command: str,
    purpose: Purpose,
    quote: str,
    readme: Readme,
    tracked: Collection[str],
    cwd: str = ".",
    *,
    readme_failed: bool = False,
) -> Decision:
    """`cwd` is relative to the project folder. `readme_failed`: one of its steps didn't work."""
    if match := _exact_match(command, readme):
        return Decision("exact", readme_command=match)
    try:
        parts = split_command(command)
    except UnparsableError as error:
        if _is_block(command, readme):
            return Decision("exact")
        return Decision(
            "refused",
            f"This command uses {error}, which can't be checked. Run simpler commands one at a time.",
        )

    kinds: list[Kind] = []
    files: list[str] = []
    readme_command: ReadmeCommand | None = None
    new_files: list[str] = []
    try:
        for part in parts:
            if _lists_scripts(part) and not _adjusted_match(part, readme):
                if not readme_failed:
                    raise _RefusedError(
                        'The README doesn\'t say to run "npm run", and no README step has failed.'
                        " Continue with the README's next step."
                    )
                kinds.append("look")
                continue
            kind, match = _check_part(part, purpose, quote, readme, cwd)
            if match is None:
                new_files += [path for path in _created(part, cwd) if not _mentions(quote, path)]
            if part.hides_failure and kind in ("exact", "interpreted") and part.program not in ("", "export"):
                raise _RefusedError(
                    f'The rest of the command would hide whether "{" ".join(part.words)}" worked.'
                    " Run it on its own, or join commands with &&."
                )
            kinds.append(kind)
            readme_command = readme_command or match
            if match is None:
                files += _source_files(part, readme, tracked, cwd)
            if part.program == "cd":
                cwd = posixpath.join(cwd, part.words[1] if len(part.words) > 1 else "/root")
    except _RefusedError as error:
        return Decision("refused", str(error))
    if files and not readme_failed:
        names = ", ".join(files[:3]) + (" and others" if len(files) > 3 else "")
        return Decision(
            "refused",
            f"The README doesn't mention {names}, and no README step has failed."
            " Continue with the README's next step.",
            files,
        )

    order: list[Kind] = ["interpreted", "prerequisite", "exact", "look"]
    kind = next(kind for kind in order if kind in kinds)
    return Decision(kind, source_files=files, readme_command=readme_command, new_files=new_files)


def _check_part(
    part: SimpleCommand, purpose: Purpose, quote: str, readme: Readme, cwd: str
) -> tuple[Kind, ReadmeCommand | None]:
    if match := _adjusted_match(part, readme):
        return "exact", match

    _check_settings(part, quote, readme)
    for path in _created(part, cwd):
        if readme.find(quote) is None or not (_mentions(quote, path) or _asks_for_file(quote, path)):
            raise _RefusedError(
                f"Quote the README words that ask for a file named {posixpath.basename(path)},"
                " or for a file of that type in that folder."
            )
    if part.program == "touch":
        return "interpreted", None
    if part.program in ("", "export"):
        return "interpreted", None
    if part.program == "cd":
        return "look", None
    if _is_look(part) or (part.program == "yes" and len(part.words) == 1):
        return ("interpreted" if set(part.writes) - {"/dev/null"} else "look"), None

    if purpose == "look":
        raise _RefusedError(
            f'"{part.program}" is not a read-only command. '
            "To do something, give the README words that ask for it."
        )
    position = readme.find(quote)
    if position is None:
        raise _RefusedError(
            "Those words are not in the README. Copy them exactly, or finish if it doesn't say this."
        )
    if purpose == "prerequisite":
        _check_prerequisite(part, quote, position, readme)
        return "prerequisite", None
    _check_interpretation(part, quote, position, readme)
    return "interpreted", None


# --- Creating files ---

_ASKS_FOR_FILE = re.compile(r"\b(put|place|add|create|save|write|drop|make|store)\b", re.IGNORECASE)


def _created(part: SimpleCommand, cwd: str) -> list[str]:
    """Full paths of the files this command writes to."""
    names = [name for name in part.writes if name != "/dev/null"]
    if part.program == "touch":
        if any(word.startswith("-") or re.search(r"[$`{*?\[~]", word) for word in part.words[1:]):
            raise _RefusedError("Use touch with plain file names only.")
        names += part.words[1:]
    if any(re.search(r"[{*?\[~]", name) for name in names):
        raise _RefusedError("Write out the names of the files to create.")
    return [posixpath.normpath(posixpath.join(_REPO, cwd, name)) for name in names]


def _asks_for_file(quote: str, path: str) -> bool:
    """True for "Put a .md file in the notes folder" and /work/repo/notes/any.md."""
    folder = posixpath.dirname(path).removeprefix(f"{_REPO}/")
    if not path.startswith(f"{_REPO}/{folder}/"):
        return False  # outside the project, or not in a folder
    text = re.sub(r"[`*\"']", "", quote)
    kinds = re.findall(r"(?<![\w/])\.(\w+)\b", text)
    return (
        _ASKS_FOR_FILE.search(text) is not None
        and (bool(kinds) or re.search(r"\bfiles?\b", text, re.IGNORECASE) is not None)
        and (not kinds or posixpath.splitext(path)[1].removeprefix(".") in kinds)
        and re.search(
            rf"\b(in|into|inside|to|under)\s+(the\s+|your\s+|a\s+)?((folder|directory)\s+)?(\./)?"
            rf"{re.escape(folder)}(?![\w/-]*\w)",
            text,
        )
        is not None
    )


# --- Commands written in the README ---


def _exact_match(command: str, readme: Readme) -> ReadmeCommand | None:
    wanted = normalize(command)
    return next((c for c in readme.commands if normalize(c.command) == wanted), None)


def _is_block(command: str, readme: Readme) -> bool:
    """True for several whole lines of a code block, such as a here-document."""
    lines = [line.strip() for line in command.splitlines() if line.strip()]
    return len(lines) > 1 and any(
        block[start : start + len(lines)] == lines for block in readme.blocks for start in range(len(block))
    )


_YES = {"-y", "--yes", "--assume-yes", "--no-input", "--non-interactive"}


def _adjusted_match(part: SimpleCommand, readme: Readme) -> ReadmeCommand | None:
    """Matches a README command after filling in placeholders or adding "--yes"."""
    if part.program == "yes" and len(part.words) == 1:
        return None
    for candidate in readme.commands:
        try:
            written = split_command(_mark_placeholders(candidate.command))
        except UnparsableError:
            continue
        if any(_same(part, other) for other in written):
            return candidate
    return None


_PLACEHOLDER = re.compile(
    r"<[A-Za-z][^<>\n|&;]*>|\{\{?[a-z][\w -]*\}?\}|\byour[-_][\w-]+|\bYOUR_\w+"
    r"|\bpath/to/[\w./-]+|\b[A-Z]+_HERE\b"
)
_MARK = "PLACEHOLDER0"


def _mark_placeholders(command: str) -> str:
    return _PLACEHOLDER.sub(_MARK, command)


def _same(part: SimpleCommand, written: SimpleCommand) -> bool:
    if part.writes != written.writes or part.reads != written.reads:
        return False
    if part.assignments.keys() != written.assignments.keys():
        return False
    pairs = [(value, written.assignments[name]) for name, value in part.assignments.items()]
    extra = [word for word in part.words if word not in _YES or word in written.words]
    if len(extra) != len(written.words) or not (part.words or part.assignments):
        return False
    return all(_word_matches(have, want) for have, want in [*zip(extra, written.words, strict=True), *pairs])


def _word_matches(have: str, want: str) -> bool:
    if _MARK not in want:
        return have == want
    pattern = r".+".join(re.escape(piece) for piece in want.split(_MARK))
    return re.fullmatch(pattern, have) is not None and not _PLACEHOLDER.search(have)


# --- Settings such as NAME=value ---


def _check_settings(part: SimpleCommand, quote: str, readme: Readme) -> None:
    names = dict(part.assignments)
    if part.program == "export":
        for word in part.words[1:]:
            name, _, value = word.partition("=")
            names[name] = value
    for name, value in names.items():
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", readme.text):
            raise _RefusedError(f"The README never mentions the setting {name}.")
        if readme.find(quote) is None or not _mentions(quote, name):
            raise _RefusedError(f"Quote the README words that say how to set {name}.")
        shown = re.findall(rf"(?<!\w){re.escape(name)}=[\"']?([^\s`'\"]+)", readme.text)
        if shown and not any(_word_matches(value, _mark_placeholders(v)) for v in shown):
            raise _RefusedError(f"The README gives a different value for {name}: {shown[0]}")


# --- Looking around ---

_LOOK = {
    "ls", "pwd", "cat", "head", "tail", "grep", "wc", "file", "stat", "which", "type", "env", "printenv",
    "echo", "ps", "df", "du", "uname", "whoami", "id", "date", "tree", "sort", "uniq", "cut", "find", "true",
    "ss", "netstat", "basename", "dirname", "realpath", "readlink", "diff", "less", "more", "printf",
    "sleep",
}  # fmt: skip
_LOOK_SUBCOMMANDS = {
    ("pip", "list"), ("pip", "show"), ("npm", "ls"), ("npm", "list"), ("mise", "ls"), ("mise", "list"),
    ("git", "status"),
}  # fmt: skip
# Which versions of a language runtime there are, or are in use.
_VERSION_CHECK = re.compile(
    r"mise (which [\w.-]+|where [\w.-]+(@[\w.-]+)?|current( [\w.-]+)?"
    r"|latest [\w.-]+(@[\w.-]+)?|ls-remote [\w.-]+)"
)
_PATCH_FLAG = re.compile(
    r"-[a-zA-Z0-9]*[puULc]|--patch|--cc|--unified|--word-diff"
    r"|--color-words|--function-context"
)
_REPO = "/work/repo"
_READERS = {"cat", "head", "tail", "grep", "less", "more", "sort", "uniq", "cut", "diff", "wc"}


def _lists_scripts(part: SimpleCommand) -> bool:
    """Without a script name, "npm run" only lists the names. npm suggests it for a wrong name."""
    return part.words == ["npm", "run"] and not part.assignments and not set(part.writes) - {"/dev/null"}


def _is_look(part: SimpleCommand) -> bool:
    words = part.words
    if part.program == "find":
        return not any(word.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for word in words)
    if part.program == "sort":
        return not any(word.startswith(("-o", "--output")) for word in words)
    if part.program in _LOOK or (part.program == "command" and words[1:2] in (["-v"], ["-V"])):
        return True
    if words[:2] == ["git", "log"]:
        return not any(_PATCH_FLAG.match(word) for word in words[2:])  # these print the code
    if tuple(words[:2]) in _LOOK_SUBCOMMANDS or _VERSION_CHECK.fullmatch(" ".join(words)):
        return True
    if part.program == "curl":
        return _is_local_get(words[1:])
    return len(words) == 2 and words[1] in ("--version", "-v", "-V", "-version", "version", "--help", "-h")


def _is_local_get(arguments: list[str]) -> bool:
    urls = [word for word in arguments if not word.startswith("-")]
    flags = [word for word in arguments if word.startswith("-")]
    return (
        len(urls) == 1
        and re.match(r"(https?://)?(localhost|127\.0\.0\.1)([:/?]|$)", urls[0]) is not None
        and all(
            flag in ("-s", "-S", "-sS", "-i", "-I", "-v", "-f", "-L", "--silent", "--fail") for flag in flags
        )
    )


def _source_files(part: SimpleCommand, readme: Readme, tracked: Collection[str], cwd: str) -> list[str]:
    """Tracked files this command prints, unless the README mentions them."""
    names = list(part.reads)
    if part.program in _READERS:
        arguments = [word for word in part.words[1:] if not word.startswith("-")]
        if part.program == "grep":
            if not any(re.match(r"-[a-zA-Z]*[ef]|--(regexp|file)", word) for word in part.words[1:]):
                arguments = arguments[1:]  # the text to search for
            if not arguments and any(re.match(r"-[a-zA-Z]*[rR]|--.*recursive", w) for w in part.words[1:]):
                arguments = ["."]
        names += arguments
    found = set()
    for name in names:
        if re.search(r"[$`{]", name):
            raise _RefusedError("Write out the names of the files to read.")
        path = posixpath.normpath(posixpath.join(_REPO, cwd, name))
        for file in tracked:
            full = f"{_REPO}/{file}"
            if (
                full == path
                or full.startswith(path.rstrip("/") + "/")
                or (full.count("/") == path.count("/") and fnmatchcase(full, path))
            ) and not _is_documented(file, readme):
                found.add(file)
    return sorted(found)


def _is_documented(file: str, readme: Readme) -> bool:
    name = posixpath.basename(file)
    if re.match(r"(readme|license|licence|changelog|contributing)\b", name, re.IGNORECASE):
        return True
    return (
        file in readme.text or re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w-])", readme.text) is not None
    )


# --- Commands the README asks for in words ---

_ACTIONS: dict[str, str] = {
    "install": r"install(ing|s)?"
    r"|(add|download|fetch|get|restore|sync)\b.{0,40}\b(dependenc(y|ies)|packages?|requirements|modules|librar(y|ies))",
    "build": r"build(ing|s)?|compil(e|es|ing)|bundl(e|es|ing)|generat(e|es|ing)",
    "test": r"test(s|ing)?",
    "environment": r"virtual ?env(ironment)?s?|venv",
    "files": r"copy(ing)?|creat(e|es|ing)|renam(e|ing)|mak(e|ing)|mov(e|ing)",
    "run": r"run(s|ning)?|start(s|ing)?|launch(es|ing)?|serv(e|es|ing)|execut(e|es|ing)|try|use",
}
_INSTALLERS = {
    "npm",
    "yarn",
    "pnpm",
    "bun",
    "pip",
    "pip3",
    "uv",
    "poetry",
    "pipenv",
    "pdm",
    "apt",
    "apt-get",
    "gem",
}
_INSTALL_WORDS = {"install", "i", "ci", "add", "sync"}


def action_of(part: SimpleCommand) -> str:
    """What a command does, in the broad terms a README would use."""
    words = [word for word in part.words if not word.startswith("-")]
    program, second = posixpath.basename(part.program), words[1] if len(words) > 1 else ""
    if program in ("python", "python3") and "-m" in part.words[1:2] and len(part.words) > 2:
        if part.words[2] in ("venv", "virtualenv"):
            return "environment"
        if part.words[2] == "build":
            return "build"
        if part.words[2] in ("pytest", "unittest"):
            return "test"
        if part.words[2] == "pip":
            return action_of(SimpleCommand(part.words[2:]))
    if program in _INSTALLERS and (second in _INSTALL_WORDS or (program == "yarn" and not second)):
        return "install"
    if program in ("mise", "corepack", "pipx", "nvm", "brew", "cargo", "go") and second in (
        "install", "use", "enable", "prepare", "get",
    ):  # fmt: skip
        return "install"
    if program in ("virtualenv",) or (program == "uv" and second == "venv"):
        return "environment"
    if program in ("make", "tsc", "webpack", "vite") or (program in _INSTALLERS and "build" in words[1:3]):
        return "build"
    if program in ("pytest", "tox", "jest") or (program in _INSTALLERS and "test" in words[1:3]):
        return "test"
    if program in ("cp", "mv", "mkdir", "touch", "ln"):
        return "files"
    if program in ("rm", "kill", "pkill", "chmod", "chown", "wget", "curl", "git", "sed", "tee", "xargs"):
        return "other"
    return "run"


def _check_interpretation(part: SimpleCommand, quote: str, position: int, readme: Readme) -> None:
    action = action_of(part)
    text = " ".join(part.words)
    if len(normalize_words(quote)) < 2:
        raise _RefusedError("Quote the whole README sentence that asks for this, not a single word.")
    if action == "other":
        if not _mentions(quote, part.program):
            raise _RefusedError(f"The README words you quoted don't ask for {part.program}.")
    elif not re.search(rf"\b({_ACTIONS[action]})\b", quote, re.IGNORECASE):
        raise _RefusedError(
            f"The README words you quoted don't ask for \"{text}\". Don't do more than they say."
        )

    if given := _command_given_for(action, position, readme):
        raise _RefusedError(
            f'The README gives its own command for this: "{given.command}". Use that one as written.'
        )


def _command_given_for(action: str, position: int, readme: Readme) -> ReadmeCommand | None:
    """The README's own command for an action, in the section the quote is from."""
    starts = [start for start, _ in readme.headings]
    begin = max((start for start in starts if start <= position), default=0)
    end = min((start for start in starts if start > position), default=len(readme.text))
    for command in readme.commands:
        if begin <= command.position < end:
            try:
                parts = split_command(_mark_placeholders(command.command))
            except UnparsableError:
                continue
            if any(part.words and action_of(part) == action for part in parts):
                return command
    return None


# --- Prerequisites ---

_NEED_HEADING = re.compile(
    r"requirement|prerequisite|need|before you (begin|start)|system dependencies", re.IGNORECASE
)
_NEED_SENTENCE = re.compile(
    r"\b(requires?|required|requirements?|prerequisites?|needs?|needed|must have|must be installed"
    r"|make sure|ensure|depends on|have .{1,40} installed)\b",
    re.IGNORECASE,
)
_TOOLS_FROM_PIP = {"poetry", "pipenv", "uv", "pdm", "hatch", "tox", "virtualenv", "pipx"}
_OTHER_NAMES = {
    "node": {"nodejs"}, "nodejs": {"node"}, "golang": {"go"}, "go": {"golang"}, "postgresql": {"postgres"},
    "postgres": {"postgresql"}, "jre": {"java"}, "jdk": {"java"}, "openjdk": {"java"}, "mysql": {"mariadb"},
    "mariadb": {"mysql"}, "rustc": {"rust"}, "cargo": {"rust"}, "sqlite3": {"sqlite"},
    "imagemagick": {"magick"},
}  # fmt: skip


def _check_prerequisite(part: SimpleCommand, quote: str, position: int, readme: Readme) -> None:
    packages = _prerequisite_packages(part)
    section = readme.section_at(position)
    if not (_NEED_HEADING.search(section) or _NEED_SENTENCE.search(_line_at(readme.text, position))):
        raise _RefusedError("The README mentions this, but doesn't say that the user needs it first.")
    for package in packages:
        name, _, version = package.partition("@")
        if not _names_match(name, quote):
            raise _RefusedError(f"The README words you quoted don't say that {name} is needed.")
        _check_version(name, version, quote)


def _prerequisite_packages(part: SimpleCommand) -> list[str]:
    words = [word for word in part.words[1:] if not word.startswith("-")]
    program = part.program
    is_global = any(word in ("-g", "--global") for word in part.words)
    if program in ("apt", "apt-get") and words[:1] == ["update"]:
        return []
    if program in ("apt", "apt-get") and words[:1] == ["install"]:
        return [word.replace("=", "@") for word in words[1:]]
    if program == "mise" and words[:1] in (["install"], ["use"]) and len(words) > 1:
        return words[1:]
    if program == "corepack" and words[:1] in (["enable"], ["prepare"]):
        return words[1:]
    if program == "npm" and words[:1] in (["install"], ["i"]) and is_global and len(words) > 1:
        return words[1:]
    if program == "pipx" and words[:1] == ["install"] and len(words) > 1:
        return words[1:]
    if program in ("pip", "pip3") and words[:1] == ["install"] and len(words) > 1:
        names = [re.split(r"[=<>~!]", word)[0] for word in words[1:]]
        if all(name in _TOOLS_FROM_PIP for name in names) and "-r" not in part.words:
            return names
    if action_of(part) == "install":
        raise _RefusedError(
            "The project's own dependencies are not a prerequisite. Install them only if the README says to."
        )
    raise _RefusedError(f'"{" ".join(part.words)}" does not install a prerequisite.')


def _names_match(package: str, quote: str) -> bool:
    words = {re.sub(r"\d+$", "", word) or word for word in normalize_words(re.sub(r"\.js\b", "", quote))}
    core = re.sub(r"[-_]?\d[\d.]*$", "", package.lower().split("/")[-1])
    pieces = [
        piece for piece in re.split(r"[-_]", core) if piece not in ("server", "dev", "client", "default", "")
    ]
    return any(piece in words or _OTHER_NAMES.get(piece, set()) & words for piece in pieces)


def _check_version(name: str, version: str, quote: str) -> None:
    """If the README names a version, the one being installed has to satisfy it."""
    named = re.search(r"\bv?(\d+(?:\.\d+)*)(\.x)?\s*(\+|or (?:newer|later|higher|above|greater))?", quote)
    if named is None or not (version or re.search(r"\d", name)):
        return
    at_least = bool(named[3]) or re.search(r">=|at least|minimum|newer than", quote) is not None
    chosen = re.search(r"\d+(?:\.\d+)*", version)
    if chosen is None:
        if at_least or not version:
            return
        raise _RefusedError(f"The README names version {named[1]}. Install that version.")
    want = [int(piece) for piece in named[1].split(".")]
    have = [int(piece) for piece in chosen[0].split(".")]
    if have[: len(want)] == want or want[: len(have)] == have or (at_least and have >= want):
        return
    raise _RefusedError(f"The README asks for version {named[1]}, not {chosen[0]}.")


def _mentions(text: str, name: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(posixpath.basename(name))}(?!\w)", text, re.IGNORECASE) is not None


def _line_at(text: str, position: int) -> str:
    start = text.rfind("\n\n", 0, position) + 1
    end = text.find("\n\n", position)
    return text[start : end if end != -1 else len(text)]
