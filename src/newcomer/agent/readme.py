"""What the README says: its text, its commands, and the output it promises."""

import re
from dataclasses import dataclass, field

_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+-]*)")
_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*$")
_SHELL_LANGUAGES = {"sh", "bash", "shell", "zsh", "console", "shell-session", "shellsession", "terminal"}
_OUTPUT_LANGUAGES = {"", "text", "txt", "output", "plain", "plaintext", "json", "console"}
_PROGRAMS = {
    "npm", "npx", "node", "yarn", "pnpm", "bun", "corepack", "pip", "pip3", "python", "python3", "pipx",
    "uv", "uvx", "poetry", "pipenv", "conda", "flask", "uvicorn", "gunicorn", "django-admin", "pytest",
    "git", "cd", "cp", "mv", "mkdir", "touch", "export", "source", "make", "curl", "wget", "docker",
    "docker-compose", "sudo", "apt", "apt-get", "brew", "mise", "nvm", "cat", "echo", "chmod", "createdb",
}  # fmt: skip
_OUTPUT_CUE = re.compile(
    r"\b(prints?|printed|outputs?|displays?|returns?|responds?|see|looks? like|results?|produces?|gives?)\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?[^\s<>\"'`)\]]*")


@dataclass(frozen=True)
class ReadmeCommand:
    command: str
    section: str
    position: int
    """Where it is in the README, to compare with where a quote is."""
    in_block: bool


@dataclass(frozen=True)
class ExpectedOutput:
    text: str
    command: ReadmeCommand


@dataclass
class Readme:
    text: str
    commands: list[ReadmeCommand] = field(default_factory=list)
    expected_outputs: list[ExpectedOutput] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    prose: str = ""
    """Everything outside code blocks."""
    headings: list[tuple[int, str]] = field(default_factory=list)
    blocks: list[list[str]] = field(default_factory=list)
    """The lines of each code block."""

    def find(self, quote: str) -> int | None:
        """Position of a quote, ignoring Markdown marks, letter case and line breaks."""
        words = _plain(quote).split()
        if not words:
            return None
        pattern = r"[\W_]+".join(re.escape(word) for word in words)
        match = re.search(rf"(?<!\w){pattern}(?!\w)", self.text, re.IGNORECASE)
        return match.start() if match else None

    def section_at(self, position: int) -> str:
        return next((name for start, name in reversed(self.headings) if start <= position), "")


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text).strip()


def parse_readme(text: str) -> Readme:
    readme = Readme(text)
    section, prose, last_paragraph = "", [], ""
    lines = text.splitlines(keepends=True)
    position = index = 0
    while index < len(lines):
        line = lines[index]
        fence = _FENCE.match(line)
        if fence is None:
            if heading := _HEADING.match(line.rstrip()):
                section = heading[1]
                readme.headings.append((position, section))
                last_paragraph = ""
            elif line.strip():
                last_paragraph = line.strip()
            prose.append(line)
            for code in re.finditer(r"(?<!`)`([^`\n]+)`(?!`)", line):
                if _looks_like_command(code[1]):
                    readme.commands.append(
                        ReadmeCommand(code[1].strip(), section, position + code.start(), in_block=False)
                    )
            position += len(line)
            index += 1
            continue

        start = position
        position += len(line)
        index += 1
        body: list[str] = []
        while index < len(lines) and not lines[index].strip().startswith(fence[2]):
            body.append(lines[index].removeprefix(fence[1]))
            position += len(lines[index])
            index += 1
        if index < len(lines):
            position += len(lines[index])
            index += 1
        readme.blocks.append([line.strip().removeprefix("$ ") for line in body if line.strip()])
        _add_block(readme, "".join(body), fence[3].lower(), section, start, last_paragraph)

    readme.prose = "".join(prose)
    readme.urls = [match[0].rstrip(".,;:!?") for match in _URL.finditer(text)]
    return readme


def _add_block(readme: Readme, body: str, language: str, section: str, start: int, before: str) -> None:
    commands, output = _split_block(body, language)
    for offset, command in commands:
        readme.commands.append(ReadmeCommand(command, section, start + 1 + offset, in_block=True))
    earlier = [command for command in readme.commands if command.in_block]
    promised = output.strip("\n") if commands else body.strip("\n")
    is_output = bool(commands and output) or (
        not commands and language in _OUTPUT_LANGUAGES and bool(_OUTPUT_CUE.search(before))
    )
    if is_output and promised.strip() and earlier:
        readme.expected_outputs.append(ExpectedOutput(promised, earlier[-1]))


def _split_block(body: str, language: str) -> tuple[list[tuple[int, str]], str]:
    """Separates commands from output shown in the same block."""
    joined = body.replace("\\\n", "\\\0")
    lines = joined.split("\n")
    has_prompts = any(re.match(r"\s*\$ ", line) for line in lines)
    if not has_prompts:
        code = [line for line in lines if line.strip() and not line.strip().startswith("#")]
        shell = language in _SHELL_LANGUAGES
        if not shell and not (language == "" and code and all(map(_looks_like_command, code))):
            return [], ""
    commands, output, offset = [], [], 0
    for line in lines:
        text = line.strip()
        if has_prompts:
            if text.startswith("$ "):
                commands.append((offset, text[2:].strip()))
            elif commands:
                output.append(line)
        elif text and not text.startswith("#"):
            commands.append((offset, text))
        offset += len(line) + 1
    return [(at, re.sub(r"\\\0\s*", "", text)) for at, text in commands], "\n".join(output)


def _looks_like_command(text: str) -> bool:
    words = text.strip().split()
    while words and re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]):
        words = words[1:]
        if not words:
            return True
    return bool(words) and ((words[0] in _PROGRAMS and len(words) > 1) or words[0].startswith("./"))


def output_matches(expected: str, actual: str) -> bool:
    """Compares output with what the README shows.

    Spacing doesn't matter, and neither do dates, times, durations and version
    numbers. "..." in the README stands for anything.
    """
    want, got = _lines(expected), _lines(actual)
    if _contains(want, got):
        return True
    volatile = re.compile(
        r"\d{4}-\d\d-\d\d|\d\d?:\d\d(:\d\d)?|\d+(\.\d+)?\s?(ms|s|seconds?)\b|\bv?\d+\.\d+\.\d+"
    )
    return _contains([volatile.sub("#", line) for line in want], [volatile.sub("#", line) for line in got])


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _contains(want: list[str], got: list[str]) -> bool:
    pattern = (
        "\n".join(re.escape(line) for line in want)
        .replace(re.escape("..."), "[\\s\\S]*")
        .replace("…", "[\\s\\S]*")
    )
    return re.search(rf"^{pattern}$", "\n".join(got), re.MULTILINE) is not None


def normalize_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())
