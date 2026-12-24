"""Splits a shell command into the simple commands it would run.

This is deliberately not a full shell parser. Anything it doesn't fully
understand raises UnparsableError, and the caller then refuses to run it.
"""

import re
import shlex
from dataclasses import dataclass, field

_KEYWORDS = {
    "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac",
    "function", "select", "coproc", "{", "}", "!", "[[", "]]", "eval", "exec", "trap", "alias",
}  # fmt: skip
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)\+?=(.*)", re.DOTALL)
_WRAPPERS = {"sudo", "time", "nohup", "command", "env"}


class UnparsableError(Exception):
    """The command uses shell features that we can't check."""


@dataclass
class SimpleCommand:
    words: list[str] = field(default_factory=list)
    assignments: dict[str, str] = field(default_factory=dict)
    writes: list[str] = field(default_factory=list)
    """Files that redirects write to."""
    reads: list[str] = field(default_factory=list)
    hides_failure: bool = False
    """True if the whole command can succeed even though this part failed."""

    @property
    def program(self) -> str:
        return self.words[0] if self.words else ""


def split_command(text: str) -> list[SimpleCommand]:
    """All simple commands in `text`, including those inside $(...), `...` and (...)."""
    parser = _Parser(text)
    commands = parser.parse()
    result: list[SimpleCommand] = []
    for command in commands:
        result += _unwrap(command)
    if not result:
        raise UnparsableError("empty command")
    return result


def _unwrap(command: SimpleCommand) -> list[SimpleCommand]:
    """Looks through sudo, env and similar, and into "bash -c '...'"."""
    while command.words and command.program in _WRAPPERS:
        rest = command.words[1:]
        if command.program == "command" and rest[:1] in (["-v"], ["-V"]):
            break
        if command.program == "env" and not rest:
            break
        while rest and (match := _ASSIGNMENT.fullmatch(rest[0])):
            command.assignments[match[1]] = match[2]
            rest = rest[1:]
        if rest and rest[0].startswith("-"):
            raise UnparsableError(f"options for {command.program}")
        command.words = rest
    if command.program in _KEYWORDS:
        raise UnparsableError(f'"{command.program}"')
    if command.program in ("bash", "sh", "zsh", "dash") and len(command.words) > 1:
        if command.words[1] in ("-c", "-lc") and len(command.words) == 3:
            inner = split_command(command.words[2])
            for part in inner:
                part.hides_failure |= command.hides_failure
            return inner
        if command.words[1].startswith("-"):
            raise UnparsableError(f"options for {command.program}")
    if "$" in command.program or "`" in command.program:
        raise UnparsableError("a program name that isn't written out")
    return [command]


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text.replace("\\\n", " ")
        self.position = 0
        self.nested: list[SimpleCommand] = []

    def parse(self, closing: str = "") -> list[SimpleCommand]:
        """Parses up to `closing`, or to the end of the text."""
        commands: list[SimpleCommand] = []
        current = SimpleCommand()
        closed = closing == ""

        def finish(separator: str = "") -> None:
            nonlocal current
            if current.words or current.assignments or current.writes or current.reads:
                commands.append(current)
            current = SimpleCommand()
            if separator not in ("", "&&"):
                # In "a && b | c", a failure of a or b goes unnoticed.
                for command in commands:
                    command.hides_failure = True

        while self.position < len(self.text):
            char = self.text[self.position]
            rest = self.text[self.position :]
            if closing and char == closing:
                self.position += 1
                closed = True
                break
            if char in " \t\r":
                self.position += 1
            elif char == "#":
                end = rest.find("\n")
                self.position = len(self.text) if end == -1 else self.position + end
            elif rest.startswith("<<"):
                raise UnparsableError("a here-document")
            elif rest.startswith(("<(", ">(")):
                raise UnparsableError("process substitution")
            elif match := re.match(r"(\d*|&)(>>|>\||>|<)(&(\d+|-))?", rest):
                self._redirect(match, current)
            elif match := re.match(r"&&|\|\||\|&|;;|[;|&\n]", rest):
                if match[0] == ";;":
                    raise UnparsableError('";;"')
                if match[0] == "&":
                    raise UnparsableError('"&": use start_background_process instead')
                self.position += len(match[0])
                more = self.text[self.position :].strip()
                finish(match[0] if more and not more.startswith("#") else "")
            elif char == "(":
                if current.words or current.assignments:
                    raise UnparsableError("parentheses")
                self.position += 1
                if self.text[self.position : self.position + 1] == "(":
                    raise UnparsableError("arithmetic")
                commands += self.parse(")")
            elif char == ")":
                raise UnparsableError("parentheses")
            else:
                word = self._word()
                match = _ASSIGNMENT.fullmatch(word)
                if match and not current.words:
                    current.assignments[match[1]] = match[2]
                else:
                    current.words.append(word)
        if not closed:
            raise UnparsableError("parentheses that never close")
        finish()
        if closing == "":
            for command in self.nested:
                command.hides_failure = True
            commands += self.nested
        return commands

    def _redirect(self, match: re.Match[str], current: SimpleCommand) -> None:
        self.position += len(match[0])
        if match[3]:  # such as 2>&1
            return
        while self.text[self.position : self.position + 1] in (" ", "\t"):
            self.position += 1
        target = self._word()
        if not target or "$" in target or "`" in target:
            raise UnparsableError("a redirect target that isn't written out")
        (current.reads if match[2] == "<" else current.writes).append(target)

    def _word(self) -> str:
        """Reads one word and removes its quotes."""
        word = ""
        while self.position < len(self.text):
            char = self.text[self.position]
            if char in " \t\r\n;|&()<>":
                break
            if char == "'":
                end = self.text.find("'", self.position + 1)
                if end == -1:
                    raise UnparsableError("a quote that never closes")
                word += self.text[self.position + 1 : end]
                self.position = end + 1
            elif char == '"':
                self.position += 1
                word += self._double_quoted()
            elif char == "\\":
                word += self.text[self.position + 1 : self.position + 2]
                self.position += 2
            elif char in "$`":
                word += self._expansion()
            else:
                word += char
                self.position += 1
        return word

    def _double_quoted(self) -> str:
        text = ""
        while self.position < len(self.text):
            char = self.text[self.position]
            if char == '"':
                self.position += 1
                return text
            if char == "\\":
                text += self.text[self.position + 1 : self.position + 2]
                self.position += 2
            elif char in "$`":
                text += self._expansion()
            else:
                text += char
                self.position += 1
        raise UnparsableError("a quote that never closes")

    def _expansion(self) -> str:
        """Handles $NAME, ${NAME}, $(...) and `...`. Commands inside are collected."""
        start = self.position
        rest = self.text[start:]
        if rest.startswith("$(("):
            raise UnparsableError("arithmetic")
        if rest.startswith("$("):
            self.position += 2
            outer, self.nested = self.nested, []
            inner = self.parse(")")
            self.nested = outer + self.nested + inner
        elif rest.startswith("`"):
            end = rest.find("`", 1)
            if end == -1:
                raise UnparsableError("a backquote that never closes")
            self.nested += _Parser(rest[1:end]).parse()
            self.position += end + 1
        elif match := re.match(r"\$(\w+|\{\w+\}|[?$!#@*])", rest):
            self.position += len(match[0])
        elif rest.startswith(("${", "$'", '$"')):
            raise UnparsableError("an unusual expansion")
        else:
            self.position += 1
        return self.text[start : self.position]


def normalize(command: str) -> str:
    """The same command written with different spacing or quotes compares equal."""
    text = command.replace("\\\n", " ").strip()
    try:
        return shlex.join(shlex.split(text)) if "\n" not in text else text
    except ValueError:
        return " ".join(text.split())
