"""Turns the output of a failed command into something that can be compared.

The rule everywhere: when in doubt, "uncertain". Calling two different failures the
same would make a wrong repair look right.
"""

import re
from collections.abc import Callable, Sequence

from newcomer.investigate.schemas import (
    Comparison,
    Difference,
    EvidenceRef,
    ExpectedMatch,
    Failure,
    Fingerprint,
    Location,
)
from newcomer.redact import HIDDEN
from newcomer.sandbox.session import REPO_DIR

MAX_COMPARED_LINES = 200
MAX_EVIDENCE_LINES = 20
MAX_MESSAGE_LINES = 40

# --- Values that change from run to run ---

_TIME = r"\d{4}-\d\d-\d\d[T ]\d\d[:_]\d\d[:_]\d\d(?:[.,_]\d+)?(?:Z|[+-]\d\d:?\d\d)?"

_ALWAYS = [
    (re.compile(r"(?<= at )0x[0-9a-fA-F]{6,}"), "<address>"),
    (
        re.compile(r"/tmp/(?:tmp[a-z0-9_]{8}|pytest-of-\w+/pytest-\d+|pip-[\w-]+-[a-z0-9_]{8})"),
        "/tmp/<random>",
    ),
    (re.compile(rf"(?<=/_logs/){_TIME}"), "<time>"),
    (re.compile(r"(?<=\(node:)\d+(?=\))"), "<pid>"),
]
_TIMESTAMP = (re.compile(rf"\b{_TIME}"), "<time>")

# These may be noise or may be the point, as in "timeout of 2000ms exceeded".
_MAYBE = [
    _TIMESTAMP,
    (re.compile(r"/tmp/[^\s'\"():,]+"), "/tmp/<path>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|seconds?)\b"), "<duration>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b(?=\d*[a-f])(?=[a-f]*\d)[0-9a-f]{12,}\b"), "<id>"),
]


def normalize(text: str, *, keep_times: bool = False) -> str:
    """Replaces only what is known to vary. Versions, ports, counts and compared values stay."""
    for pattern, name in [*_ALWAYS, *([] if keep_times else [_TIMESTAMP])]:
        text = pattern.sub(name, text)
    return "\n".join(line.rstrip() for line in text.split("\n"))


def _loosely(text: str) -> str:
    for pattern, name in _MAYBE:
        text = pattern.sub(name, text)
    return text


# --- Reading the output ---


def fingerprint(execution_id: str, output: str, exit_code: int | None, *, truncated: bool) -> Fingerprint:
    """`output` is the saved text, so that line numbers refer to what is saved."""
    lines = output.split("\n")
    if exit_code is None:
        return Fingerprint(
            execution_id=execution_id, kind="timeout", exit_code=None, failures=(), truncated=truncated
        )
    log = _Log(execution_id, lines)
    # Test runners first: their output also contains the errors that the others look for.
    readers: list[tuple[str, Callable[[_Log], list[Failure]]]] = [
        ("pytest", _pytest),
        ("unittest", _unittest),
        ("node_test", _node_spec),
        ("node_test", _node_tap),
        ("python_error", _python_error),
        ("node_error", _node_error),
        ("npm_error", _npm_error),
    ]
    if exit_code == 127:
        readers.insert(0, ("command_not_found", _not_found))
    for kind, read in readers:
        if failures := read(log):
            return Fingerprint.model_validate(
                {
                    "execution_id": execution_id,
                    "kind": kind,
                    "exit_code": exit_code,
                    "failures": tuple(_numbered(failures)),
                    "truncated": truncated,
                }
            )
    return Fingerprint(
        execution_id=execution_id,
        kind="unrecognized",
        exit_code=exit_code,
        failures=tuple(_last_lines(log)),
        truncated=truncated,
        output=_whole(lines) if not truncated else None,
    )


class _Log:
    def __init__(self, execution_id: str, lines: Sequence[str]) -> None:
        self.execution_id = execution_id
        self.lines = lines

    def evidence(self, first: int, last: int) -> EvidenceRef:
        """Takes positions in `lines`, both included."""
        shown = self.lines[first : last + 1]
        text = "\n".join(line[:500] for line in shown[:MAX_EVIDENCE_LINES])
        if len(shown) > MAX_EVIDENCE_LINES:
            text += f"\n[{len(shown) - MAX_EVIDENCE_LINES} more lines]"
        return EvidenceRef(
            execution_id=self.execution_id, first_line=first + 1, last_line=last + 1, text=text
        )

    def failure(
        self,
        first: int,
        last: int,
        *,
        test: str = "",
        error_type: str = "",
        message: str = "",
        location: Location | None = None,
    ) -> Failure:
        # In an assertion, a time may be the very value that is wrong.
        is_assertion = "assert" in f"{error_type} {message}".lower()
        return Failure(
            test=test,
            error_type=error_type,
            message=normalize(message, keep_times=is_assertion),
            raw_message=message,
            location=location,
            evidence=self.evidence(first, last),
        )


def _numbered(failures: list[Failure]) -> list[Failure]:
    """Tests can share a name. Sorted, because some runners use a random order."""
    seen: dict[str, int] = {}
    result = []
    for failure in failures:
        seen[failure.test] = count = seen.get(failure.test, 0) + 1
        renamed = {"test": f"{failure.test} #{count}"} if count > 1 else {}
        result.append(failure.model_copy(update=renamed))
    return sorted(result, key=lambda failure: failure.test)


def _whole(lines: Sequence[str]) -> tuple[str, ...] | None:
    text = normalize("\n".join(lines)).strip()
    whole = tuple(text.split("\n")) if text else ()
    return whole if len(whole) <= MAX_COMPARED_LINES else None


def _last_lines(log: _Log) -> list[Failure]:
    used = [n for n, line in enumerate(log.lines) if line.strip()]
    if not used:
        return []
    first = used[-5:][0]
    message = "\n".join(line for line in log.lines[first : used[-1] + 1] if line.strip())
    return [log.failure(first, used[-1], message=message)]


# --- Python ---

_ERROR_LINE = re.compile(r"(?P<type>[A-Za-z_][\w.]*)(?:: ?(?P<message>.*))?$")
_FRAME = re.compile(r'\s*File "(?P<path>.+)", line (?P<line>\d+)(?:, in (?P<function>.+))?$')
_SYNTAX_ERROR = re.compile(r"(?:SyntaxError|IndentationError|TabError): ")
_TRACEBACK = "Traceback (most recent call last):"


def _python_error(log: _Log) -> list[Failure]:
    found = _traceback(log, 0, len(log.lines))
    return [found] if found else []


def _traceback(log: _Log, start: int, end: int, test: str = "") -> Failure | None:
    """The last traceback. With a chain of exceptions, that is the one that ended the program."""
    first = next((n for n in range(end - 1, start - 1, -1) if log.lines[n] == _TRACEBACK), None)
    if first is None:
        at = next((n for n in range(end - 1, start - 1, -1) if _SYNTAX_ERROR.match(log.lines[n])), None)
        if at is None:
            return None
        first = next(
            (n for n in range(at - 1, max(at - 5, start) - 1, -1) if _FRAME.match(log.lines[n])), None
        )
        if first is None:
            return None
    else:
        at = next((n for n in range(first + 1, end) if not log.lines[n].startswith(" ")), None)
    match = _ERROR_LINE.match(log.lines[at]) if at is not None else None
    if at is None or match is None:
        return None
    last = at
    while last + 1 < min(end, at + MAX_MESSAGE_LINES) and log.lines[last + 1].strip():
        last += 1
    message = "\n".join([match["message"] or "", *log.lines[at + 1 : last + 1]])
    frames = [
        (frame["path"], int(frame["line"]), frame["function"] or "")
        for line in log.lines[first:at]
        if (frame := _FRAME.match(line))
    ]
    return log.failure(
        first, last, test=test, error_type=match["type"], message=message, location=_own_code(frames)
    )


def _own_code(frames: Sequence[tuple[str, int, str]]) -> Location | None:
    """The last frame in the project's own files."""
    for path, line, function in reversed(frames):
        path = path.removeprefix("file://")
        if path.startswith("/") and not path.startswith(f"{REPO_DIR}/"):
            continue
        path = path.removeprefix(f"{REPO_DIR}/")
        if re.search(r"(^|/)(site-packages|node_modules|\.?venv)/|^(node:|<)", path):
            continue
        return Location(path=path, line=line, function="" if function == "<module>" else function)
    return None


_PYTEST_HEADING = re.compile(r"=+ (?:FAILURES|ERRORS|short test summary info) =+$")
_PYTEST_SUMMARY = re.compile(r"(?:FAILED|ERROR) (?P<rest>.+)$")
_PYTEST_SECTION = re.compile(r"_{3,} (?P<title>.+) _{3,}$")
_PYTEST_FRAME = re.compile(r"(?P<path>[^\s:][^:]*\.py):(?P<line>\d+): (?:in (?P<function>.+)|[\w.]+)$")


def _pytest(log: _Log) -> list[Failure]:
    headings = [n for n, line in enumerate(log.lines) if _PYTEST_HEADING.match(line)]
    if not headings:
        return []
    sections = _pytest_sections(log, headings[0])
    summary = next((n for n in reversed(headings) if "short test summary" in log.lines[n]), None)
    if summary is None:
        return [failure for same_title in sections.values() for failure in same_title if failure]

    failures = []
    for number in range(summary + 1, len(log.lines)):
        line = log.lines[number]
        if line.startswith("="):
            break
        if not (match := _PYTEST_SUMMARY.match(line)):
            continue
        test, message, section = _pytest_summary(match["rest"], line.startswith("ERROR"), sections)
        # Without a section, the summary may have cut the message, so it goes in without a type.
        failures.append(
            section.model_copy(update={"test": test})
            if section
            else log.failure(number, number, test=test, message=message)
        )
    return failures


def _pytest_summary(
    text: str, is_error: bool, sections: dict[str, list[Failure | None]]
) -> tuple[str, str, Failure | None]:
    """Splits "test - message". The test's own name may contain " - ", so its section decides."""
    parts = text.split(" - ")
    for count in range(1, len(parts) + 1):
        test = " - ".join(parts[:count])
        path, _, name = test.partition("::")
        dotted = name.replace("::", ".")
        errors = [
            f"ERROR at setup of {dotted}",
            f"ERROR at teardown of {dotted}",
            f"ERROR collecting {path}",
        ]
        for title in errors if is_error else [dotted]:
            if sections.get(title):
                # Two files may have a test with the same name. Both lists are in the same order.
                return test, "", sections[title].pop(0)
    return parts[0], " - ".join(parts[1:]), None


def _pytest_sections(log: _Log, start: int) -> dict[str, list[Failure | None]]:
    """By title. None stands for a section whose error we can't read."""
    starts = [n for n in range(start, len(log.lines)) if _PYTEST_SECTION.match(log.lines[n])]
    sections: dict[str, list[Failure | None]] = {}
    for first, following in zip(starts, [*starts[1:], len(log.lines)], strict=True):
        last = next((n for n in range(first + 1, following) if log.lines[n].startswith("=====")), following)
        title = _PYTEST_SECTION.match(log.lines[first])
        errors = [n for n in range(first, last) if re.match(r"E(\s|$)", log.lines[n])]
        if not title:
            continue
        same_title = sections.setdefault(title["title"], [])
        if not errors:
            same_title.append(None)
            continue
        message = [re.sub(r"^E {0,3}", "", log.lines[n]).rstrip() for n in errors]
        base = min((len(line) - len(line.lstrip()) for line in message if line), default=0)
        text = "\n".join(line[base:] for line in message[:MAX_MESSAGE_LINES]).strip()
        kind = re.match(
            r"(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failed)): ?", text
        )
        frames = [
            (frame["path"], int(frame["line"]), frame["function"] or "")
            for n in range(first, last)
            if (frame := _PYTEST_FRAME.match(log.lines[n]))
        ]
        same_title.append(
            log.failure(
                first,
                last - 1,
                test=title["title"],
                error_type=kind["type"] if kind else "AssertionError" if text.startswith("assert ") else "",
                message=text[kind.end() :] if kind else text,
                location=_own_code(frames),
            )
        )
    return sections


_UNITTEST_TITLE = re.compile(r"(?:FAIL|ERROR): (?P<test>.+)$")


def _unittest(log: _Log) -> list[Failure]:
    rule, line = "=" * 70, "-" * 70
    starts = [
        n + 1
        for n in range(len(log.lines) - 2)
        if log.lines[n] == rule and log.lines[n + 2] == line and _UNITTEST_TITLE.match(log.lines[n + 1])
    ]
    failures = []
    for first in starts:
        last = next(
            (n for n in range(first + 2, len(log.lines)) if log.lines[n] in (rule, line)), len(log.lines)
        )
        title = _UNITTEST_TITLE.match(log.lines[first])
        assert title
        found = _traceback(log, first, last, title["test"])
        failures.append(found or log.failure(first, last - 1, test=title["test"]))
    return failures


# --- Node ---

_NODE_HEADER = re.compile(
    r"(?:Uncaught )?(?P<type>(?:\w+\.)*\w*(?:Error|Exception)(?: \[\w+\])?)(?:: (?P<message>.*))?$"
)
_NODE_FRAME = re.compile(
    r"\s*at (?:async )?(?:(?P<function>.+) \()?(?P<path>(?:file://)?/[^()]+?|node:[^()]+?)"
    r":(?P<line>\d+):\d+\)?(?: \{)?$"
)


def _node_error(log: _Log) -> list[Failure]:
    found = None
    for number in range(len(log.lines)):
        found = _node_stack(log, number, len(log.lines)) or found
    return [found] if found else []


def _node_stack(log: _Log, first: int, end: int, test: str = "", indent: str = "") -> Failure | None:
    """An error with its stack, if it starts on this line."""
    if not log.lines[first].startswith(indent):
        return None
    header = _NODE_HEADER.match(log.lines[first][len(indent) :])
    if not header:
        return None
    stack = next(
        (
            n
            for n in range(first + 1, min(end, first + 1 + MAX_MESSAGE_LINES))
            if re.match(rf"{indent}    at ", log.lines[n])
        ),
        None,
    )
    if stack is None:
        return None
    last = stack
    while last + 1 < end and re.match(rf"{indent}    at ", log.lines[last + 1]):
        last += 1
    message = [header["message"] or "", *(line[len(indent) :] for line in log.lines[first + 1 : stack])]
    frames = [
        (frame["path"], int(frame["line"]), frame["function"] or "")
        for n in range(stack, last + 1)
        if (frame := _NODE_FRAME.match(log.lines[n]))
    ]
    location = _own_code(frames[::-1])
    if location is None:
        # For a syntax error, Node names the file a few lines earlier.
        for n in range(first - 1, max(first - 8, -1), -1):
            if place := re.fullmatch(rf"(?:file://)?{REPO_DIR}/(\S+):(\d+)", log.lines[n]):
                location = Location(path=place[1], line=int(place[2]))
                break
    return log.failure(
        first,
        last,
        test=test,
        error_type=header["type"],
        message="\n".join(message).strip(),
        location=location,
    )


def _node_spec(log: _Log) -> list[Failure]:
    start = next((n for n, line in enumerate(log.lines) if line.endswith("✖ failing tests:")), None)
    if start is None:
        return []
    places = [n for n in range(start, len(log.lines)) if re.match(r"test at .+:\d+:\d+$", log.lines[n])]
    failures = []
    for first, end in zip(places, [*places[1:], len(log.lines)], strict=True):
        place = re.match(r"test at (.+):(\d+):\d+$", log.lines[first])
        title = re.match(r"✖ (.+?)(?: \([\d.]+m?s\))?$", log.lines[first + 1]) if first + 1 < end else None
        if not place or not title:
            continue
        test = f"{place[1]} > {title[1]}"
        error = _node_stack(log, first + 2, end, test, "  ") if first + 2 < end else None
        if error is None:
            # Such as "'test failed'", when the file itself crashed. That says nothing about why.
            text = "\n".join(line.strip() for line in log.lines[first + 2 : end] if line.strip())
            last = min(end, len(log.lines)) - 1
            error = log.failure(first, last, test=test, message=text)
        failures.append(
            error.model_copy(update={"evidence": log.evidence(first, error.evidence.last_line - 1)})
        )
    return failures


def _node_tap(log: _Log) -> list[Failure]:
    if "TAP version 13" not in log.lines and "TAP version 14" not in log.lines:
        return []
    failures = []
    for first, line in enumerate(log.lines):
        title = re.match(r"(\s*)not ok \d+ - (.*)$", line)
        if not title or first + 1 >= len(log.lines) or log.lines[first + 1] != f"{title[1]}  ---":
            continue
        end = next((n for n in range(first, len(log.lines)) if log.lines[n] == f"{title[1]}  ..."), None)
        if end is None:
            continue
        fields = _yaml_fields(log.lines[first + 2 : end], len(title[1]) + 2)
        if fields.get("failureType") == "subtestsFailed":
            continue
        place = re.fullmatch(r"(.+):(\d+):\d+", fields.get("location", ""))
        path = place[1].removeprefix(f"{REPO_DIR}/") if place else ""
        frames = [
            (frame["path"], int(frame["line"]), frame["function"] or "")
            for text in fields.get("stack", "").split("\n")
            if (frame := _NODE_FRAME.match(f"at {text}"))
        ]
        kind = fields.get("name", "")
        if kind and fields.get("code", "").startswith("ERR_") and fields["code"] != "ERR_TEST_FAILURE":
            kind += f" [{fields['code']}]"
        failures.append(
            log.failure(
                first,
                end,
                test=f"{path} > {title[2]}" if path else title[2],
                error_type=kind,
                message=fields.get("error", "").strip(),
                location=_own_code(frames[::-1]),
            )
        )
    return failures


def _yaml_fields(lines: Sequence[str], indent: int) -> dict[str, str]:
    """The simple YAML that Node writes: one name per line, or a name with an indented block."""
    fields: dict[str, str] = {}
    name = ""
    for line in lines:
        text = line[indent:]
        if match := re.match(r"(\w+):(?: (.*))?$", text):
            name = match[1]
            value = match[2] or ""
            fields[name] = (
                "" if value in ("|-", "|", ">-") else re.sub(r"^'(.*)'$", r"\1", value).replace("''", "'")
            )
        elif name:
            fields[name] = f"{fields[name]}\n{text[2:]}".removeprefix("\n")
    return fields


_NPM = re.compile(r"npm (?:error|ERR!) ?(.*)$")


def _npm_error(log: _Log) -> list[Failure]:
    found = [(n, match[1]) for n, line in enumerate(log.lines) if (match := _NPM.match(line))]
    if not found:
        return []
    code = next((text.removeprefix("code ") for _, text in found if text.startswith("code ")), "")
    skip = re.compile(r"code |A complete log|For a full report|/.*/_logs/|\s*$")
    message = [text for _, text in found if not skip.match(text)][:MAX_MESSAGE_LINES]
    return [
        log.failure(found[0][0], found[-1][0], error_type=f"npm {code}".strip(), message="\n".join(message))
    ]


def _not_found(log: _Log) -> list[Failure]:
    pattern = re.compile(r"\S*sh: (?:line )?(?:\d+: )?(?P<name>[^\s:]+): (?:command )?not found$")
    for number in range(len(log.lines) - 1, -1, -1):
        if match := pattern.match(log.lines[number]):
            return [log.failure(number, number, error_type="command not found", message=match["name"])]
    return []


# --- Comparing ---


def compare(first: Fingerprint, second: Fingerprint) -> Comparison:
    """Field by field. "same" needs enough detail on both sides, and nothing that differs."""
    found = _differences(first, second)
    if serious := [difference for difference in found if difference.weight == "different"]:
        return Comparison(
            result="different", reason=f"The {serious[0].what} differs.", differences=tuple(found)
        )
    reasons = [f"The {difference.what} differs, but that may not matter." for difference in found]
    reasons += _doubts(first, second)
    if reasons:
        return Comparison(result="uncertain", reason=reasons[0], differences=tuple(found))
    if first.kind == "unrecognized":
        return Comparison(result="same", reason="The exit code and the whole output are the same.")
    return Comparison(
        result="same", reason="The exit code, the errors, their messages and places are the same."
    )


def _differences(first: Fingerprint, second: Fingerprint) -> list[Difference]:
    if "timeout" in (first.kind, second.kind) and first.kind != second.kind:
        return [_different("way it ended", first.kind, second.kind)]
    found = []
    if first.exit_code != second.exit_code:
        found.append(_different("exit code", str(first.exit_code), str(second.exit_code)))
    if first.kind != second.kind:
        # If one was not understood, it may still be the same failure.
        sure = "unrecognized" not in (first.kind, second.kind)
        found.append(_different("kind of failure", first.kind, second.kind, sure=sure))
        return found
    if first.kind == "unrecognized":
        if first.output != second.output:
            left, right = first.output or ("(too long)",), second.output or ("(too long)",)
            found.append(_different("output", "\n".join(left[-5:]), "\n".join(right[-5:]), sure=False))
        return found

    one = {failure.test: failure for failure in first.failures}
    two = {failure.test: failure for failure in second.failures}
    if one.keys() != two.keys():
        # Some may only be missing because the middle of the output is.
        sure = not (first.truncated or second.truncated)
        only = [", ".join(sorted(a.keys() - b.keys())) or "(none)" for a, b in ((one, two), (two, one))]
        found.append(_different("set of failing tests", *only, sure=sure))
    for name in sorted(one.keys() & two.keys()):
        found += _failure_differences(one[name], two[name], f" of {name}" if name else "")
    return found


def _failure_differences(first: Failure, second: Failure, whose: str) -> list[Difference]:
    found = []
    if first.error_type != second.error_type:
        found.append(_different(f"error type{whose}", first.error_type, second.error_type))
    if first.message != second.message:
        sure = _loosely(first.message) != _loosely(second.message)
        found.append(_different(f"message{whose}", first.raw_message, second.raw_message, sure=sure))
    one, two = first.location, second.location
    if one != two:
        same_function = one and two and (one.path, one.function) == (two.path, two.function)
        found.append(_different(f"place{whose}", _place(one), _place(two), sure=not same_function))
    return found


def _different(what: str, first: str, second: str, *, sure: bool = True) -> Difference:
    return Difference(what=what, first=first, second=second, weight="different" if sure else "uncertain")


def _place(location: Location | None) -> str:
    return f"{location.path}:{location.line} {location.function}".rstrip() if location else "(unknown)"


def _doubts(first: Fingerprint, second: Fingerprint) -> list[str]:
    """Why two fingerprints without differences still might not be the same failure."""
    if first.kind == "timeout":
        return ["Both timed out, which says nothing about the cause."]
    if first.truncated or second.truncated:
        return ["The output was too long to keep, so part of it could not be compared."]
    if first.kind == "unrecognized":
        if first.output is None:
            return ["The output has no error that we recognize, and is too long to compare."]
        if not first.output:
            return ["The command printed nothing."]
    elif any(not failure.error_type for failure in first.failures):
        return ["At least one failure is reported without its error."]
    if any(HIDDEN in f.raw_message for f in (*first.failures, *second.failures)):
        return ["Part of a message was hidden because it looks like a secret, so it could not be compared."]
    return []


# --- The error that the user expects ---


def find_expected(expected: str, output: str, found: Fingerprint) -> ExpectedMatch:
    """Looks for the text, ignoring only how it is wrapped and spaced."""
    wanted = " ".join(expected.split())
    lines = output.split("\n")
    log = _Log(found.execution_id, lines)
    at = next((n for n in range(len(lines) - 1, -1, -1) if wanted in " ".join(lines[n].split())), None)
    evidence = None if at is None else log.evidence(at, at)
    for failure in found.failures if found.kind != "unrecognized" else ():
        parts = (f"{failure.test} {failure.error_type}: {failure.raw_message}", failure.evidence.text)
        if any(wanted in " ".join(part.split()) for part in parts):
            return ExpectedMatch(found="in_failure", evidence=evidence or failure.evidence)
    if evidence or wanted in " ".join(output.split()):
        return ExpectedMatch(found="in_output", evidence=evidence)
    return ExpectedMatch(found="absent")
