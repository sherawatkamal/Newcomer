"""Finds the part of a file that belongs together: a function, a class, or one entry of a lock file.

It goes by indentation, so it works for Python, JavaScript and JSON alike. It is only about what is shown:
the line numbers are always those of the file, and any other lines can still be asked for.
"""

import re
from collections.abc import Sequence

LOCK_FILES = re.compile(
    r"uv\.lock|poetry\.lock|pdm\.lock|Pipfile\.lock|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock"
    r"|pnpm-lock\.yaml|bun\.lock"
)

_JS_FUNCTION = r"(?:async *)?(?:function\b|\(.*=> *[{(]?$|[\w$]+ *=>|\($)"
_HEADER = re.compile(
    r"\s*(?:"
    # def f, class C, export default async function f
    r"(?:(?:export|default|public|private|protected|static|abstract|async|declare) +)*"
    r"(?:def|class|function\*?|interface|enum|namespace)\b"
    # const f = (a) => {, let f = function
    rf"|(?:export +)?(?:const|let|var) +[\w$]+ *(?::[^=]+)?= *{_JS_FUNCTION}"
    # module.exports.f = function, f: function
    r"|[\w$.\[\]]+ *[=:] *(?:async *)?function\b"
    # a method: f(a, b) {
    r"|(?!(?:if|for|while|switch|catch|with|return|else|do)\b)"
    r"(?:(?:static|async|get|set) +)*[\w$#]+ *\([^()]*\) *\{$"
    r")"
)
_CLOSES = re.compile(r"\s*[)\]}]")
_ABOVE = re.compile(r"\s*(?:@|#|//|/?\*)")


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def is_header(line: str) -> bool:
    return _HEADER.match(line) is not None


def _block(lines: Sequence[str], header: int) -> tuple[int, int]:
    """First and last line of what the line `header` starts. All numbers here count from 0."""
    indent = _indent(lines[header])
    end = header
    for n in range(header + 1, len(lines)):
        line = lines[n]
        if not line.strip():
            continue
        if _indent(line) > indent:
            end = n
        elif _indent(line) == indent and _CLOSES.match(line):
            end = n
            if not line.rstrip().endswith((":", "{", "(", "[")):
                break  # else it was only the end of a list of parameters
        elif _indent(line) == indent and line.strip() == "{" and n == header + 1:
            end = n
        else:
            break
    start = header
    while start and _indent(lines[start - 1]) == indent and _ABOVE.match(lines[start - 1]):
        start -= 1
    return start, end


def _size(lines: Sequence[str], first: int, last: int) -> int:
    return sum(len(line) + 1 for line in lines[first : last + 1])


def enclosing(lines: Sequence[str], first: int, last: int, limit: int) -> tuple[int, int] | None:
    """The largest function or class around these lines that fits into `limit` characters."""
    best = None
    lowest = 10_000
    for n in range(min(first, len(lines) - 1), -1, -1):
        line = lines[n]
        if not line.strip() or _indent(line) >= lowest:
            continue
        if n < first or is_header(line):
            lowest = _indent(line)
        if is_header(line):
            start, end = _block(lines, n)
            if end >= last and start <= first and _size(lines, start, end) <= limit:
                best = (start, end)
        if lowest == 0:
            break
    return best


def widened(lines: Sequence[str], first: int, last: int, limit: int, least: int) -> tuple[int, int]:
    """The function or class around these lines, or else at least `least` lines around them."""
    start, end = enclosing(lines, first, last, limit) or (first, last)
    while end - start + 1 < least and (start > 0 or end < len(lines) - 1):
        wider = max(0, start - 1), min(len(lines) - 1, end + 1)
        if _size(lines, *wider) > limit:
            break
        start, end = wider
    return start, end


def outline(lines: Sequence[str], most: int) -> list[str]:
    """Where each function and class begins, the outermost first if there are too many."""
    found = [(n, line) for n, line in enumerate(lines, 1) if is_header(line)]
    while len(found) > most:
        deepest = max(_indent(line) for _, line in found)
        fewer = [(n, line) for n, line in found if _indent(line) < deepest]
        found = fewer or found[:most]
    return [f"{n}: {line.rstrip()[:100]}" for n, line in found]


def lock_entries(lines: Sequence[str], text: str) -> list[tuple[int, int]]:
    """The entries of a lock file that contain the text. Those of the package with that name first."""
    entries: dict[tuple[int, int], int] = {}
    json_like = any(line.strip() == "{" for line in lines[:3])
    name = re.compile(
        rf"(?:name = [\"']{re.escape(text)}[\"']|\"(?:.*node_modules/)?{re.escape(text)}\": [{{\[]"
        rf"|[\"']?/?{re.escape(text)}@[^ ]*:?)"
    )
    for n, line in enumerate(lines):
        if text not in line:
            continue
        start = end = n
        if json_like:
            while start and not (lines[start].rstrip().endswith("{") and _indent(lines[start]) <= 4):
                start -= 1
            if start == 0:
                start = n
            else:
                _, end = _block(lines, start)
        else:
            while start and lines[start - 1].strip():
                start -= 1
            while end < len(lines) - 1 and lines[end + 1].strip():
                end += 1
        rank = 0 if name.match(line.strip()) else 1
        entries[start, end] = min(rank, entries.get((start, end), 1))
    return sorted(entries, key=lambda entry: (entries[entry], entry))
