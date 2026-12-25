"""What the agents of an investigation share: the conversation, and tools that only look.

Whatever a model asks for is checked here before anything happens. A refused call says why.
"""

import contextlib
import inspect
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from newcomer.investigate.commands import Recorder
from newcomer.investigate.experiments import MANIFESTS, Baseline
from newcomer.investigate.regions import LOCK_FILES, is_header, lock_entries, outline, widened
from newcomer.investigate.schemas import AgentUsage, Edit, Environment, Run
from newcomer.investigate.store import find_output, output_names
from newcomer.models.types import (
    ContextFullError,
    ModelError,
    Provider,
    Retry,
    ToolCall,
    ToolReply,
    ToolSpec,
    TransientModelError,
)
from newcomer.repo.frozen import FrozenRepo

MAX_FILE_BYTES = 1_000_000
MAX_SHOWN = 6000
"""Characters of the original failure's output, at the start."""
MAX_PART = 4000
"""Characters of a file or an output in one reply. Every later request carries them again."""
MAX_SHOWN_AT_START = 3000
MAX_LINE = 300
MAX_MATCHES = 20
MAX_LISTED = 80
MAX_LISTED_ALIKE = 12
MAX_BAD_TURNS = 4
MAX_SAME_CALL = 2
FEW_LINES = 40
"""A shorter part of a file is widened to the function or class around it, or to MIN_LINES."""
MIN_LINES = 80
MAX_RESENT = 2
OUTLINE_AT = 3
"""From this part of the same file on, the reply says where its functions and classes begin."""
MAX_PARTS_IN_A_ROW = 6
MAX_LOCK_PARTS = 2
MAX_OUTLINE = 30
HISTORY_TOKENS = 12_000
"""From this size on, old replies are replaced by their summaries, and can be asked for again."""


COUNTED = (
    "turns", "retries", "tool_calls", "rounds", "interventions", "observations", "repeated", "files_read",
    "refused_calls", "input_tokens", "output_tokens", "shortened",
)  # fmt: skip


@dataclass
class Usage:
    turns: int = 0
    retries: int = 0
    tool_calls: int = 0
    rounds: int = 0
    interventions: int = 0
    observations: int = 0
    repeated: int = 0
    files_read: int = 0
    refused_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    shortened: int = 0
    model_seconds: float = 0
    started: float = field(default_factory=time.monotonic)

    def record(self, provider: Provider) -> AgentUsage:
        return AgentUsage(
            model=provider.settings,
            seconds=round(time.monotonic() - self.started, 1),
            model_seconds=round(self.model_seconds, 1),
            **{name: getattr(self, name) for name in COUNTED},
        )


class Stopped(Exception):
    def __init__(self, outcome: Literal["budget_exhausted", "inconclusive", "error"], reason: str) -> None:
        super().__init__(reason)
        self.outcome = outcome


class Refused(Exception):
    """The call was not carried out. The text tells the model why, and what to do instead."""


@dataclass(kw_only=True)
class ToolLoop:
    """One conversation with a model that works with tools. Each tool is a method: _read_file, ..."""

    who: ClassVar[str]
    system: ClassVar[str]
    tools: ClassVar[Sequence[ToolSpec]]
    last_tool: ClassVar[str]

    provider: Provider
    baseline: Baseline
    run: Run
    recorder: Recorder
    max_turns: int
    max_tokens: int
    max_tool_calls: int
    usage: Usage
    log: Callable[[str], None]
    calls: Counter[str] = field(default_factory=Counter)
    answered: dict[str, str] = field(default_factory=dict)
    """What each call asked for, by its id."""
    call_id: str = ""
    """The call that is being answered. Empty for what the first message shows."""
    visible: dict[str, dict[str, range]] = field(default_factory=dict)
    """Lines of each file that the model can still see, by the call that asked for them."""
    parts_read: Counter[str] = field(default_factory=Counter)
    """Parts of each file read since the last search or experiment."""
    resent: Counter[str] = field(default_factory=Counter)
    ended: bool = False

    def _first_message(self) -> str:
        raise NotImplementedError

    async def converse(self) -> None:
        """Until a tool sets `ended`, or a limit stops it."""
        conversation = self.provider.start(
            self.system, self.tools, history_tokens=HISTORY_TOKENS, on_retry=self._retrying
        )
        message: str | list[ToolReply] = self._first_message()
        bad_turns = 0
        while not self.ended:
            self._check_limits()
            self.usage.turns += 1
            turn_number = self.usage.turns
            sent = message if isinstance(message, str) else [reply.content for reply in message]
            self.recorder.record("model_requested", agent=self.who, turn=turn_number, message=sent)
            started, retries = time.monotonic(), self.usage.retries
            try:
                turn = await conversation.send(message)
            except ContextFullError:
                raise
            except ModelError as error:
                self.recorder.record(
                    "model_failed",
                    agent=self.who,
                    turn=turn_number,
                    reason=str(error),
                    transient=isinstance(error, TransientModelError),
                    attempts=1 + self.usage.retries - retries,
                )
                raise
            finally:
                seconds = time.monotonic() - started
                self.usage.model_seconds += seconds
            self.usage.input_tokens += turn.input_tokens
            self.usage.output_tokens += turn.output_tokens
            self.usage.shortened += turn.shortened
            self._forget(turn.forgotten)
            self.recorder.record(
                "model_replied",
                agent=self.who,
                turn=turn_number,
                text=turn.text,
                calls=[{"name": call.name, "arguments": call.arguments} for call in turn.tool_calls],
                stop=turn.stop,
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                estimated_tokens=turn.estimated_tokens,
                shortened=turn.shortened,
                seconds=round(seconds, 1),
            )
            if turn.stop == "refusal":
                raise Stopped("error", "The model refused to continue.")
            if not turn.tool_calls:
                cut = "Your reply was cut off because it was too long. " if turn.stop == "length" else ""
                message = f"{cut}Continue with a tool call. If you are done, call {self.last_tool}."
                bad_turns += 1
            else:
                refused = self.usage.refused_calls
                message = await self._answer_all(turn.tool_calls)
                all_refused = self.usage.refused_calls - refused == len(turn.tool_calls)
                bad_turns = bad_turns + 1 if all_refused else 0
            if not self.ended and bad_turns >= MAX_BAD_TURNS:
                raise Stopped("error", f"The model made no usable tool call in {bad_turns} replies in a row.")

    def _retrying(self, retry: Retry) -> None:
        """Before a failed request is sent again. The time limit also covers the wait."""
        self._check_limits(f" The last request failed: {retry.reason}")
        self.usage.retries += 1
        self.recorder.record(
            "model_retried",
            agent=self.who,
            turn=self.usage.turns,
            retry=retry.number,
            most=retry.most,
            reason=retry.reason,
            status=retry.status,
            wait_seconds=retry.wait_seconds,
        )
        self.log(
            f"{self.who}: {retry.reason.rstrip()} Trying again in {retry.wait_seconds:g} s "
            f"({retry.number} of {retry.most})"
        )

    def _check_limits(self, note: str = "") -> None:
        usage = self.usage
        for used, most, what in (
            (usage.turns + usage.retries, self.max_turns, "replies of the model"),
            (usage.tool_calls, self.max_tool_calls, "tool calls"),
            (usage.input_tokens + usage.output_tokens, self.max_tokens, "tokens"),
        ):
            if used >= most:
                raise Stopped("budget_exhausted", f"All {most} {what} of the budget were used.{note}")

    def _forget(self, calls: Sequence[str]) -> None:
        """What the model can no longer see, it may ask for again."""
        for call in calls:
            self.calls.pop(self.answered.pop(call, ""), None)
            for parts in self.visible.values():
                parts.pop(call, None)

    # --- Tool calls ---

    async def _answer_all(self, calls: Sequence[ToolCall]) -> list[ToolReply]:
        """One after the other."""
        replies = []
        for call in calls:
            note = ""
            try:
                arguments, note = self._check_call(call)
                answer = getattr(self, f"_{call.name}")(arguments)
                content, summary = await answer if inspect.isawaitable(answer) else answer
            except Refused as refusal:
                content, summary = self._refuse(call, refusal)
            replies.append(ToolReply(call.id, content + note, summary))
        return replies

    def _refuse(self, call: ToolCall, refusal: Refused) -> tuple[str, str]:
        self.usage.refused_calls += 1
        self.recorder.record(
            "tool_call_refused", tool=call.name, arguments=call.arguments, reason=str(refusal)
        )
        self.log(f"{self.who}: {call.name} refused. {refusal}")
        return f"Not done. {refusal}", f"{call.name} was refused."

    def _fill_in(self, call: ToolCall, arguments: dict[str, Any], note: str) -> str:
        """May add what is missing if the call leaves no doubt. Returns what to tell the model."""
        return ""

    def _check_call(self, call: ToolCall) -> tuple[dict[str, Any], str]:
        """The arguments, and a note for the model about those that were ignored."""
        self.call_id = call.id
        self.usage.tool_calls += 1
        tool = next((tool for tool in self.tools if tool.name == call.name), None)
        if tool is None:
            raise Refused(
                f"There is no tool {call.name!r}. The tools are: {', '.join(t.name for t in self.tools)}."
            )
        if self.ended:
            raise Refused("This has already ended.")
        if call.arguments is None:
            raise Refused("The arguments are not valid JSON.")
        known = tool.parameters["properties"]
        arguments = {
            name: unpacked(value, known[name]["type"])
            for name, value in call.arguments.items()
            if name in known
        }
        note = ""
        if ignored := [name for name in call.arguments if name not in known]:
            note = f"\nIgnored: {', '.join(ignored)}. {call.name} only has: {', '.join(known)}."
        note += self._fill_in(call, arguments, note)
        if missing := [name for name in tool.parameters["required"] if name not in arguments]:
            raise Refused(f"{call.name} also needs: {', '.join(missing)}.{note}")
        # Counts from zero again once the reply was shortened: _forget().
        key = json.dumps([call.name, arguments], sort_keys=True)
        self.calls[key] += 1
        self.answered[call.id] = key
        if self.calls[key] > MAX_SAME_CALL:
            raise Refused(
                "You made exactly this call before, and its result won't change. Try something else."
            )
        return arguments, note

    # --- Looking ---

    def _read_file(self, arguments: dict[str, Any]) -> tuple[str, str]:
        path = str(arguments["path"]).removeprefix("./")
        if {"node_modules", "site-packages"} & set(path.split("/")):
            raise Refused("Installed packages aren't files of the project. Look at them with observe.")
        text = text_of(self.baseline.repo, path)
        lines = text.removesuffix("\n").split("\n")
        total = len(lines)
        self._check_reading(path, arguments, total)
        wanted = min(max(1, arguments.get("first_line", 1)), total)
        end = min(max(wanted, arguments.get("last_line", total)), total)
        seen = {n for shown_lines in self.visible.get(path, {}).values() for n in shown_lines}
        note = ""
        asked = (wanted, end)
        few = end - wanted < FEW_LINES
        if all(n in seen for n in range(wanted, end + 1)):
            # A few lines cost less than another reply that asks for them, so they are sent again, but
            # not over and over.
            self.resent[path] += few
            if not few or self.resent[path] > MAX_RESENT:
                after = f" What follows begins at first_line {end + 1}." if end < total else ""
                told = f"Lines {wanted} to {end} of {path} are shown above, as they still are.{after}"
                return told, told
        elif few and total > MIN_LINES:
            start, stop = widened(lines, wanted - 1, end - 1, MAX_PART, MIN_LINES)
            wanted, end = start + 1, stop + 1
        if wanted in seen and end - wanted >= FEW_LINES:
            unseen = next((n for n in range(wanted, end + 1) if n not in seen), None)
            if unseen is None or ("last_line" not in arguments and unseen - wanted >= FEW_LINES):
                last = unseen - 1 if unseen else end
                after = f" What follows begins at first_line {last + 1}." if last < total else ""
                told = f"Lines {wanted} to {last} of {path} are shown above, as they still are.{after}"
                return told, told
            # Never less than what was asked for.
            if unseen <= asked[0] or not few:
                note = f" (lines {wanted} to {unseen - 1} are shown above)"
                wanted = unseen
        if wanted not in seen:
            stop = min([n - 1 for n in seen if n > wanted] + [end])
            end = end if few and stop < asked[1] else stop
        shown, first, last, total = part(text, wanted, MAX_PART, end)
        self._show(path, first, last, total)
        heading = f"{path}, lines {first} to {last} of {total}{note}:"
        if last == end and last + 1 in seen:
            shown += "\n(What follows is shown above.)"
        return (
            f"{heading}\n{shown}{self._outline(path, lines)}",
            f"You read {path}, lines {first} to {last}. Read it again if needed.",
        )

    def _show(self, path: str, first: int, last: int, total: int) -> None:
        self.visible.setdefault(path, {})[self.call_id] = range(first, last + 1)
        self.usage.files_read += 1
        self.recorder.record("file_inspected", path=path, first_line=first, last_line=last, lines=total)
        self.log(f"{self.who}: read {path}, lines {first} to {last} of {total}")

    def _check_reading(self, path: str, arguments: dict[str, Any], total: int) -> None:
        """Reading one file bit by bit costs a request for each bit, and rarely finds more."""
        self.parts_read[path] += 1
        if is_lock(path):
            how = (
                f"{path} is a generated list of {total} lines. Call search_files with the name of a package "
                "as text and this path: you get the whole entry of that package."
            )
            if "first_line" not in arguments or self.parts_read[path] > MAX_LOCK_PARTS:
                raise Refused(how)
        elif self.parts_read[path] > MAX_PARTS_IN_A_ROW:
            raise Refused(
                f"You have read {MAX_PARTS_IN_A_ROW} parts of {path} in a row. Find the place with "
                "search_files, or test what you suspect. After that you can read on."
            )

    def _outline(self, path: str, lines: Sequence[str]) -> str:
        if self.parts_read[path] != OUTLINE_AT:
            return ""
        starts = outline(lines, MAX_OUTLINE)
        return "\n\nWhere its functions and classes begin:\n" + "\n".join(starts) if starts else ""

    def _progress(self) -> None:
        self.parts_read.clear()

    def _search_files(self, arguments: dict[str, Any]) -> tuple[str, str]:
        text, only = str(arguments["text"]), str(arguments.get("path", "")).removeprefix("./")
        if len(text) < 2:
            raise Refused("Search for at least two characters.")
        if only:
            text_of(self.baseline.repo, only)  # refuses a file that isn't there
        found: list[str] = []
        begins: list[tuple[str, int]] = []
        locked: list[str] = []
        for file in self.baseline.repo.files:
            if only and file.path != only:
                continue
            try:
                lines = text_of(self.baseline.repo, file.path).split("\n")
            except Refused:
                continue
            numbers = [n for n, line in enumerate(lines, 1) if text in line]
            if numbers and is_lock(file.path):
                if only:
                    return self._lock_entries(file.path, lines, text)
                locked.append(f"({len(numbers)} matches in {file.path}: give it as path to see them)")
                continue
            found += [f"{file.path}:{n}: {lines[n - 1].strip()[:160]}" for n in numbers]
            begins += [(file.path, n) for n in numbers if is_header(lines[n - 1])]
        self.recorder.record("files_searched", text=text, matches=len(found))
        self.log(f"{self.who}: searched for {text!r}, {len(found)} matches")
        self._progress()
        more = [f"({len(found) - MAX_MATCHES} more)"] if len(found) > MAX_MATCHES else []
        if more:
            self.usage.shortened += 1
        where = only or "No file of the project"
        nothing = f"{where} {'does not contain' if only else 'contains'} {text!r}."
        answer = [*(found[:MAX_MATCHES] or ([] if locked else [nothing])), *more, *locked]
        if len(begins) == 1:
            answer += self._definition(*begins[0])
        return "\n".join(answer), f"You searched for {text!r}: {len(found)} matches."

    def _definition(self, path: str, line: int) -> list[str]:
        """The one function or class that a search found, so that it needn't be asked for."""
        lines = text_of(self.baseline.repo, path).removesuffix("\n").split("\n")
        start, end = widened(lines, line - 1, line - 1, MAX_PART, 1)
        seen = {n for shown in self.visible.get(path, {}).values() for n in shown}
        if start == end or start + 1 in seen:
            return []
        self._show(path, start + 1, end + 1, len(lines))
        code = "\n".join(text[:MAX_PART] for text in lines[start : end + 1])
        return ["", f"{path}, lines {start + 1} to {end + 1} of {len(lines)}:", code]

    def _lock_entries(self, path: str, lines: Sequence[str], text: str) -> tuple[str, str]:
        entries = lock_entries(lines, text)
        shown: list[str] = []
        size = 0
        for start, end in entries:
            entry = "\n".join(line[:MAX_LINE] for line in lines[start : end + 1])[: MAX_PART // 2]
            size += len(entry)
            if shown and size > MAX_PART:
                break
            shown.append(f"{path}, lines {start + 1} to {end + 1} of {len(lines)}:\n{entry}")
        self.recorder.record("files_searched", text=text, matches=len(entries), path=path)
        self.log(f"{self.who}: searched {path} for {text!r}, {len(entries)} entries")
        self._progress()
        if len(entries) > len(shown):
            self.usage.shortened += 1
            shown.append(f"({len(entries) - len(shown)} more entries only mention it)")
        return "\n\n".join(shown), f"You searched {path} for {text!r}: {len(entries)} entries."

    def _read_output(self, arguments: dict[str, Any]) -> tuple[str, str]:
        asked = str(arguments["output_id"])
        store = self.recorder.store
        name = find_output(store, self.recorder.id, asked)
        text = store.output(self.recorder.id, name)
        if text is None:
            known = ", ".join(output_names(store, self.recorder.id)[-12:])
            raise Refused(f"There is no output {asked!r}. The latest are: {known}.")
        shown, first, last, total = part(text, arguments.get("first_line", 1), MAX_PART)
        self.recorder.record("output_inspected", output=name, first_line=first, last_line=last, lines=total)
        self.log(f"{self.who}: read output {name}, lines {first} to {last} of {total}")
        heading = f"{name}, lines {first} to {last} of {total}:"
        if asked != name:
            heading = f"{asked} is the output of {heading}"
        return f"{heading}\n{shown}", f"You read {name}, lines {first} to {last}. Read it again if needed."

    def _check_edits(self, edits: Sequence[Edit]) -> None:
        contents: dict[str, bytes] = {}
        for edit in edits:
            content = contents.get(edit.path, self.baseline.repo.read(edit.path))
            count = content.count(edit.old.encode())
            if count != 1:
                raise Refused(
                    f"The text in old occurs {count} times in {edit.path}, and must occur exactly once. "
                    + (
                        "Copy it exactly from read_file, or use builds_on if an experiment put it there."
                        if not count
                        else "Include more of the text around it."
                    )
                )
            contents[edit.path] = content.replace(edit.old.encode(), edit.new.encode())

    def _shorten(self, text: str, name: str, limit: int = MAX_SHOWN_AT_START) -> str:
        """Keeps the start and more of the end, where errors usually are, and says what is missing."""
        text = text.strip("\n")
        if len(text) <= limit:
            return text or "(nothing)"
        self.usage.shortened += 1
        head, tail = text[: limit // 3], text[-(limit - limit // 3) :]
        head, tail = head.rpartition("\n")[0] or head, tail.partition("\n")[2] or tail
        missing = text.count("\n") + 1 - head.count("\n") - tail.count("\n") - 2
        first = head.count("\n") + 2
        return f"{head}\n[... {missing} lines left out. See read_output {name} from line {first} ...]\n{tail}"

    # --- What it knows at the start ---

    def _about_the_failure(self) -> list[str]:
        contract = self.baseline.contract
        parts = [
            "THE FAILURE",
            f"Failing command: {contract.command}",
            f"Folder: {contract.folder}",
            f"Setup that ran before it: {'; '.join(contract.setup) or 'none'}",
        ]
        if contract.expected_error:
            parts.append(f"Error that the user sees: {contract.expected_error}")
        found = self.baseline.original
        for failure in found.failures[:5]:
            where = f" at {failure.location.path}:{failure.location.line}" if failure.location else ""
            test = f"{failure.test}: " if failure.test else ""
            parts.append(f"Failure: {test}{failure.error_type}: {failure.raw_message[:1000]}{where}")
        if len(found.failures) > 5:
            parts.append(f"({len(found.failures) - 5} more failures are in the output)")
        output = self.recorder.store.output(self.recorder.id, found.execution_id) or ""
        parts += ["", f"OUTPUT ({found.execution_id}, exit code {found.exit_code})"]
        parts.append(self._shorten(output, found.execution_id, MAX_SHOWN))
        return parts + self._code_around_the_failure()

    def _about_the_project(self) -> list[str]:
        profile, repo = self.baseline.profile, self.baseline.repo
        parts = ["", "THE PROJECT", f"Languages: {', '.join(profile.languages) or 'unknown'}"]
        if environment := self.run.environment:
            parts += _describe(environment)
        for finding in profile.findings:
            if finding.topic in ("runtime", "package_manager", "test_runner", "environment_variable"):
                value = " ".join(part for part in (finding.value, finding.note) if part)
                source = f" (from {finding.source})" if finding.source else ""
                parts.append(f"{finding.topic}: {finding.name} {value}{source}".rstrip())
        manifests = [
            file.path
            for file in repo.files
            if MANIFESTS.fullmatch(file.path.rpartition("/")[2]) and "lock" not in file.path
        ]
        for path in manifests[:3]:
            try:
                text = text_of(repo, path)
            except Refused:
                continue
            text, without = essential(text) if path.endswith(".toml") else (text, "")
            shown, _, last, total = part(text, 1, MAX_SHOWN_AT_START)
            notes = [f"first {last} of {total} lines"] if last < total else []
            notes += [f"without {without}"] if without else []
            about = f" ({', '.join(notes)})" if notes else ""
            parts += ["", f"{path}{about}:", shown]
        paths = sorted(file.path for file in repo.files)
        listed = list_files(paths)
        parts += ["", f"FILES ({len(paths)})", *listed[:MAX_LISTED]]
        if len(listed) > MAX_LISTED:
            self.usage.shortened += 1
            parts.append(f"({len(listed) - MAX_LISTED} more lines)")
        return parts

    def _code_around_the_failure(self) -> list[str]:
        place = next((f.location for f in self.baseline.original.failures if f.location), None)
        if place is None:
            return []
        try:
            lines = text_of(self.baseline.repo, place.path).split("\n")
        except Refused:
            return []
        first, shown = around(lines, place.line)
        code = "\n".join(line[:MAX_LINE] for line in shown)
        return ["", f"CODE AT THE FAILURE ({place.path}, from line {first})", code]


def _describe(environment: Environment) -> list[str]:
    versions = ", ".join(f"{name} {version}" for name, version in environment.runtimes.items())
    parts = [f"Runs on: {versions}, {environment.system}"]
    for language, packages in environment.packages.items():
        listed = ", ".join(f"{name} {version}" for name, version in list(packages.items())[:60])
        parts.append(f"Installed {language} packages: {listed or 'none'}")
    return parts


_SIDE_TOOLS = re.compile(
    r"tool\.(ruff|black|isort|flake8|pylint|mypy|pyright|coverage|codespell|towncrier|bumpversion|cibuildwheel)\b"
)
_SIDE_KEYS = re.compile(r"(classifiers|keywords|authors|maintainers|license-files|urls)\b")


def essential(text: str) -> tuple[str, str]:
    """A TOML file without what never decides how a project runs, and the names of what was left out.
    The lines that stay are unchanged."""
    kept: list[str] = []
    without: list[str] = []
    section, depth, skipping = "", 0, False
    for line in text.split("\n"):
        if depth == 0:
            if header := re.match(r"\[+\s*([^\]]+?)\s*\]", line):
                section = header[1].replace('"', "")
            key = _SIDE_KEYS.match(line) if section == "project" else None
            if section == "project.urls":
                name = section
            elif tool := _SIDE_TOOLS.match(section):
                name = tool[0]
            else:
                name = key[1] if key and not line.startswith("[") else ""
            skipping = bool(name)
            if name and name not in without:
                without.append(name)
        # A value may go on over several lines, until its brackets are closed.
        if not line.startswith("["):
            plain = re.sub(r"\"[^\"]*\"|'[^']*'|#.*", "", line)
            depth = max(0, depth + plain.count("[") + plain.count("{") - plain.count("]") - plain.count("}"))
        if not skipping:
            kept.append(line)
    return "\n".join(kept).strip("\n"), ", ".join(without)


def list_files(paths: Sequence[str]) -> list[str]:
    """One line for each file, but only one together for many that differ in a single part of their
    path, such as locale/de/messages.po and locale/fr/messages.po."""
    alike: dict[str, list[str]] = {}
    for path in paths:
        *folders, name = path.split("/")
        patterns = ["/".join([*folders, f"*.{name.rpartition('.')[2]}"])] if "." in name else []
        patterns += ["/".join([*folders[:n], "*", *folders[n + 1 :], name]) for n in range(1, len(folders))]
        for pattern in patterns:
            alike.setdefault(pattern, []).append(path)
    lines = {path: path for path in paths}
    for pattern, members in sorted(alike.items(), key=lambda item: -len(item[1])):
        left = [path for path in members if path in lines]
        if len(left) > MAX_LISTED_ALIKE:
            for path in left[1:]:
                del lines[path]
            lines[left[0]] = f"{pattern} ({len(left)} files, such as {left[0]})"
    return [lines[path] for path in sorted(lines)]


def is_lock(path: str) -> bool:
    return LOCK_FILES.fullmatch(path.rpartition("/")[2]) is not None


def unpacked(value: Any, kind: str) -> Any:
    """Models sometimes write a list or a number as text."""
    if isinstance(value, str) and kind in ("array", "integer"):
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    expected = {"string": str, "integer": int, "array": list}[kind]
    if not isinstance(value, expected) or isinstance(value, bool):
        raise Refused(f"{str(value)[:80]!r} should be of type {kind}.")
    return value


def text_of(repo: FrozenRepo, path: str) -> str:
    """Only files that git tracks, from the frozen copy. Anything else simply isn't there."""
    try:
        content = repo.read(path)
    except KeyError:
        raise Refused(f"There is no file {path!r} in the project. Paths are relative to its root.") from None
    if len(content) > MAX_FILE_BYTES or b"\0" in content[:8000]:
        raise Refused(f"{path} is too large or not a text file. Use search_files or observe.")
    return content.decode("utf-8", "replace")


def around(lines: Sequence[str], line: int, before: int = 8, after: int = 7) -> tuple[int, Sequence[str]]:
    """The number of the first line that is shown, and the lines."""
    first = max(1, line - before)
    return first, lines[first - 1 : line + after]


def part(text: str, first: int, limit: int, end: int | None = None) -> tuple[str, int, int, int]:
    """Whole lines from `first` on, up to `limit` characters: text, first line, last line, total."""
    lines = text.removesuffix("\n").split("\n")
    first = min(max(1, first), len(lines))
    shown: list[str] = []
    size = 0
    for line in lines[first - 1 : max(first, end) if end else None]:
        size += len(line) + 1
        if shown and size > limit:
            break
        shown.append(line[:limit])
    return "\n".join(shown), first, first + len(shown) - 1, len(lines)
