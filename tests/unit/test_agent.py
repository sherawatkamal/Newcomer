"""The agent loop, the proof, the review and the result, with a fake model."""

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from newcomer.agent.newcomer import AgentLimits, AgentRun, follow_readme
from newcomer.agent.readme import parse_readme
from newcomer.agent.reviewer import review_run
from newcomer.agent.run import TestReport
from newcomer.agent.verdict import Verdict, code_findings, decide, failing_step
from newcomer.models.types import ModelError, Turn
from newcomer.report import save_log
from newcomer.sandbox.session import ShellResult
from tests.fakes import FakeProvider, FakeSession, Reply, call, finish, review, run, start

WEB = parse_readme("""\
# shoutbox

Needs Node.js 22.

## Start

Install the dependencies:

```sh
npm install
```

```sh
npm start
```

Open http://localhost:4000 to see it.
""")
URL = "http://localhost:4000"
CLI = parse_readme("""\
# adder

Needs Python 3.

## Usage

Install the dependencies. Run the tool:

```sh
adder 1 2
```

It prints:

```text
sum: 3
```
""")


def follow(
    readme: str, session: FakeSession, *replies: Reply, limits: AgentLimits | None = None
) -> tuple[AgentRun, FakeProvider]:
    provider = FakeProvider(*replies)
    parsed = {"web": WEB, "cli": CLI}[readme]
    agent_run = asyncio.run(
        follow_readme(parsed, session, provider, ["index.js"], limits or AgentLimits(), lambda _: None)
    )
    return agent_run, provider


def judge(
    readme: str, agent_run: AgentRun, *replies: Reply, replayed: bool | None = None
) -> tuple[Verdict, FakeProvider]:
    parsed = {"web": WEB, "cli": CLI}[readme]
    provider = FakeProvider(*replies)
    found, error = None, ""
    try:
        findings = code_findings(agent_run, parsed, replayed)
        found = asyncio.run(review_run(parsed, agent_run, findings, provider))
    except ModelError as problem:
        error = str(problem)
    return decide(agent_run, parsed, replayed, found, error), provider


SERVER = FakeSession({"npm start": (None, "listening")}, {URL: (200, "<h1>Shouts</h1>")})
GOOD_WEB: Sequence[Turn] = (
    run("npm install"),
    start("npm start"),
    call("check_url", url=URL),
    finish("passed", [3]),
)


def test_a_web_app_passes() -> None:
    agent_run, provider = follow("web", SERVER, *GOOD_WEB)
    assert [step.outcome for step in agent_run.steps] == ["exit 0", "running", "status 200"]
    verdict, _ = judge("web", agent_run, review("Open http://localhost:4000", 3, "<h1>Shouts</h1>"))
    assert verdict.result == "passed"
    assert "npm start" in provider.received[0]
    assert "npm start" not in provider.system


def test_the_agent_is_told_only_the_readme() -> None:
    _, provider = follow("web", SERVER, *GOOD_WEB)
    assert "index.js" not in provider.received[0] + provider.system


# --- Passing needs proof ---


def test_installing_or_starting_is_not_proof() -> None:
    agent_run, provider = follow(
        "web", SERVER, run("npm install"), start("npm start"), *[finish("passed", [1, 2])] * 3
    )
    assert agent_run.claim is None
    assert "doesn't show the project working" in provider.received[3]
    assert "Use check_url" in provider.received[3]
    assert decide(agent_run, WEB, None, None, "").result == "inconclusive"


def test_a_page_counts_only_if_a_readme_command_serves_it() -> None:
    dead = FakeSession({"npm start": (1, "crashed")}, {URL: (200, "old page")})
    agent_run, provider = follow(
        "web", dead, start("npm start"), call("check_url", url=URL), *[finish("passed", [2])] * 3
    )
    assert agent_run.claim is None
    assert "no server started by a README command" in provider.received[3]


def test_the_page_is_requested_again() -> None:
    session = FakeSession({"npm start": (None, "")}, {URL: (200, "hello")})

    def page_disappears(_: object) -> Turn:
        session.pages.clear()
        return finish("passed", [2])

    agent_run, provider = follow(
        "web",
        session,
        start("npm start"),
        call("check_url", url=URL),
        page_disappears,
        *[finish("passed", [2])] * 2,
    )
    assert "requested again" in provider.received[3]
    assert agent_run.claim is None


# Rule 4: when the README shows output, the real output is compared with it.


def test_output_that_differs_from_the_readme_is_a_gap() -> None:
    session = FakeSession({"adder 1 2": (0, "sum: 12")})
    agent_run, _ = follow("cli", session, run("adder 1 2"), finish("passed", [1]))
    verdict, _ = judge("cli", agent_run, review("Run the tool", 1, "sum: 12"))
    assert verdict.result == "passed with README gaps"
    assert "different output" in verdict.readme_problems[0]

    session = FakeSession({"adder 1 2": (0, "sum:  3\n")})
    agent_run, _ = follow("cli", session, run("adder 1 2"), finish("passed", [1]))
    assert judge("cli", agent_run, review("Run the tool", 1, "sum:  3"))[0].result == "passed"


def test_the_command_with_known_output_has_to_be_run() -> None:
    session = FakeSession({"python3 add.py": (0, "some output")})
    agent_run, provider = follow(
        "cli",
        session,
        run("python3 add.py", "Run the tool"),
        run("adder 1 2"),
        *[finish("passed", [2])],
    )
    assert "gives its own command" in provider.received[1]
    assert agent_run.steps[0].refused


# Rule 1: the Reviewer checks every interpreted command.


def test_a_pass_that_needed_an_unsupported_step_is_a_gap() -> None:
    session = FakeSession({"adder 1 2": (0, "sum: 3")})
    steps = (
        run("pip install .", "Install the dependencies"),
        run("adder 1 2"),
        finish("passed", [2]),
    )
    agent_run, _ = follow("cli", session, *steps)
    assert agent_run.steps[0].decision.kind == "interpreted"

    fine, provider = judge("cli", agent_run, review("Run the tool", 2, "sum: 3"))
    assert fine.result == "passed"
    assert "Step 1 [interpreted] pip install ." in provider.received[0]
    assert "README words given: Install the dependencies" in provider.received[0]

    gaps, _ = judge("cli", agent_run, review("Run the tool", 2, "sum: 3", unsupported_steps=[1]))
    assert gaps.result == "passed with README gaps"
    assert "pip install ." in gaps.readme_problems[0]


def test_reading_source_early_is_refused_and_is_not_a_gap() -> None:
    session = FakeSession({"adder 1 2": (0, "sum: 3")})
    agent_run, provider = follow(
        "cli", session, run("cat index.js", purpose="look"), run("adder 1 2"), finish("passed", [2])
    )
    assert session.ran == ["adder 1 2"]
    assert "Continue with the README" in provider.received[1]
    assert "finish" not in provider.received[1]
    verdict, reviewer = judge("cli", agent_run, review("Run the tool", 2, "sum: 3"))
    assert (verdict.result, verdict.readme_problems) == ("passed", [])
    assert "not a problem with the README" in reviewer.received[0]


def test_a_refused_read_alone_does_not_make_it_stuck() -> None:
    agent_run, provider = follow(
        "web",
        SERVER,
        run("cat index.js", purpose="look"),
        finish("stuck"),
        *GOOD_WEB[:3],
        finish("passed", [4]),
    )
    assert "Nothing has failed" in provider.received[2]
    assert agent_run.claim and agent_run.claim.result == "passed"


def test_reading_source_after_a_failure_is_a_gap() -> None:
    codes = iter([(1, "error"), (0, "sum: 3")])

    class Flaky(FakeSession):
        async def run(self, command: str, *, timeout_seconds: float) -> ShellResult:
            if command == "adder 1 2":
                self.results[command] = next(codes)
            return await super().run(command, timeout_seconds=timeout_seconds)

    agent_run, _ = follow(
        "cli",
        Flaky({}),
        run("adder 1 2"),
        run("cat index.js", purpose="look"),
        run("adder 1 2"),
        finish("passed", [3]),
    )
    verdict, _ = judge("cli", agent_run, review("Run the tool", 3, "sum: 3"))
    assert verdict.result == "passed with README gaps"
    assert "After a README step failed, the agent had to read" in verdict.readme_problems[0]


def test_only_a_failed_readme_step_opens_the_source() -> None:
    session = FakeSession({"ls missing": (2, "no such file")})
    agent_run, _ = follow(
        "web",
        session,
        run("ls missing", purpose="look"),
        call("check_url", url=URL),
        run("cat index.js", purpose="look"),
        *[Turn("")] * 3,
    )
    assert agent_run.steps[2].decision.refused_read


def test_an_unmentioned_runtime_is_a_gap() -> None:
    readme = parse_readme("# x\n\n```sh\nnode x.js\n```\n")
    provider = FakeProvider(run("node x.js"), finish("passed", [1]))
    session = FakeSession({"node x.js": (0, "works")})
    agent_run = asyncio.run(follow_readme(readme, session, provider, [], AgentLimits(), lambda _: None))
    reviewer = FakeProvider(review("node x.js", 1, "works"))
    found = asyncio.run(review_run(readme, agent_run, [], reviewer))
    verdict = decide(agent_run, readme, None, found, "")
    assert verdict.result == "passed with README gaps"
    assert "Node.js" in verdict.readme_problems[0]


# --- Getting stuck ---

NO_SCRIPT = FakeSession({"npm start": (1, "Missing script: start")})


def test_stuck_names_the_failing_command() -> None:
    agent_run, _ = follow(
        "web", NO_SCRIPT, run("npm install"), start("npm start"), finish("stuck", step="Open it")
    )
    assert (failed := failing_step(agent_run)) and failed.input == "npm start"
    blame = review(
        "npm start", 2, "Missing script: start", cause="readme", project_worked=False, problem="Wrong."
    )
    verdict, provider = judge("web", agent_run, blame, replayed=True)
    assert (verdict.result, verdict.stuck_at) == ("stuck", "npm start")
    assert "failed again" in provider.received[0]


def test_the_readme_is_not_blamed_for_other_problems() -> None:
    agent_run, _ = follow("web", NO_SCRIPT, run("npm install"), start("npm start"), finish("stuck"))
    blame = review("npm start", 2, "Missing script: start", cause="readme", project_worked=False)
    assert judge("web", agent_run, blame, replayed=False)[0].result == "inconclusive"
    network = review("npm start", 2, "Missing script: start", cause="environment", project_worked=False)
    assert judge("web", agent_run, network, replayed=True)[0].result == "inconclusive"

    skipped_install, _ = follow("web", NO_SCRIPT, start("npm start"), finish("stuck"))
    blame = review("npm start", 1, "Missing script: start", cause="readme", project_worked=False)
    verdict, _ = judge("web", skipped_install, blame, replayed=True)
    assert verdict.result == "inconclusive"
    assert "npm install" in verdict.agent_mistakes[0]


def test_stuck_is_not_accepted_while_readme_commands_are_left() -> None:
    _, provider = follow("web", SERVER, finish("stuck"), *GOOD_WEB)
    assert "Nothing has failed, and the README has more to do: npm install; npm start" in provider.received[1]


def test_a_readme_that_never_says_how_to_start_is_stuck() -> None:
    readme = parse_readme("# x\n\nNeeds Node.\n\n```sh\nnpm install\n```\n\nThen use the app.\n")
    provider = FakeProvider(run("npm install"), finish("stuck", cause="No start command."))
    session = FakeSession({"npm install": (0, "added 3 packages")})
    agent_run = asyncio.run(follow_readme(readme, session, provider, [], AgentLimits(), lambda _: None))
    blame = review("Then use the app", 1, "added 3 packages", cause="readme", project_worked=False)
    found = asyncio.run(review_run(readme, agent_run, [], FakeProvider(blame)))
    assert decide(agent_run, readme, None, found, "").result == "stuck"


def test_blocked_needs_the_readme_to_name_something_unavailable() -> None:
    agent_run, _ = follow("web", NO_SCRIPT, run("npm install"), start("npm start"), finish("blocked"))
    found = review("npm start", 2, "Missing script: start", cause="unavailable", project_worked=False)
    assert judge("web", agent_run, found)[0].result == "inconclusive"


# --- Refused commands and limits ---


def test_a_refused_command_never_runs_and_is_logged() -> None:
    session = FakeSession({"npm start": (1, "no MODULE")})
    agent_run, provider = follow(
        "web", session, start("npm start"), run("npm install express", "Open it"), finish("stuck")
    )
    assert session.ran == ["npm start"]
    assert agent_run.steps[1].outcome == "not run"
    assert "was not run" in provider.received[2]


@pytest.mark.parametrize(
    ("replies", "reason"),
    [
        ([run("npm install")] * 9, "limit of 3 steps"),
        ([Turn("I think it works")] * 3, "valid tool calls"),
        ([call("run_command", command="npm install")] * 3, "valid tool calls"),
        ([call("open_door")] * 3, "valid tool calls"),
        ([Turn("", stop="refusal")], "refused to continue"),
    ],
)
def test_the_agent_can_not_go_on_forever(replies: list[Reply], reason: str) -> None:
    agent_run, _ = follow("web", SERVER, *replies, limits=AgentLimits(max_steps=3))
    assert agent_run.claim is None
    assert reason in agent_run.ended_because
    assert decide(agent_run, WEB, None, None, "").result == "inconclusive"


def test_repeating_failures_and_refusals_ends_the_run() -> None:
    agent_run, _ = follow("web", NO_SCRIPT, *[start("npm start")] * 3)
    assert "fails in the same way" in agent_run.ended_because
    agent_run, _ = follow("web", SERVER, *[run("rm -rf /", "Open it")] * 6)
    assert "doesn't say" in agent_run.ended_because


def test_the_time_limit_ends_the_run() -> None:
    class Slow(FakeProvider):
        async def send(self, message: object) -> Turn:
            await asyncio.sleep(10)
            raise AssertionError

    agent_run = asyncio.run(
        follow_readme(WEB, SERVER, Slow(), [], AgentLimits(max_seconds=0.05), lambda _: None)
    )
    assert "time limit" in agent_run.ended_because


def test_a_readme_that_is_too_long_is_not_cut() -> None:
    provider = FakeProvider(context_tokens=100)
    agent_run = asyncio.run(follow_readme(WEB, SERVER, provider, [], AgentLimits(), lambda _: None))
    assert "too long" in agent_run.ended_because
    assert provider.received == []


# --- The Reviewer ---

BAD_QUOTES = [
    (review("Open the pod bay doors", 3, "<h1>Shouts</h1>"), "not in the README"),
    (review("Start", 3, "everything works"), "no line in the output of step 3 says that"),
    (review("Start", 2, "<h1>Shouts</h1>"), "not in the output of step 2. It is in step 3"),
    (review("Start", 3, "<h1>Shouts</h1"), "only a small part of a line"),
    (review("Start", 3, "<h1>Shout</h1>"), "you wrote '</h1>', but the log has 's</h1>'"),
    (review("Start", 3, "<h1>shouts</h1>"), "you wrote 'shouts</h1>'"),
    (review("Start", 3, "<h1>Shouts</h1>\nlistening"), "more than one line"),
    (review("Start", 9, "listening"), "there is no step 9. The log has steps 1 to 3"),
    (review("Start", 3, " "), "empty"),
    (review("Start", 3, "x", log_step="3"), "must be of type integer"),
    (Turn("It worked."), "submit_review was not called"),
]


PAGE = '<html><title>Shouts</title><ul><li><a href="/1">Hello there</a></li></ul>' + "<p>more</p>" * 500


@pytest.mark.parametrize(
    ("quote", "reason"),
    [
        ('<a href="/1">Hello there</a></li></ul>', ""),
        ("<title>Shouts</title", ""),  # 20 characters
        ("<title>Shouts</titl", "at least 20 characters"),
        ('<a href="/1">Hello there</a></ul>', "you wrote 'ul>', but the log has 'li></ul>"),
        ('<a href="/1">hello there</a></li></ul>', "Copy it exactly"),
        ('<a href="/1"> Hello there</a></li></ul>', "Copy it exactly"),
        ("<title>Shouts</title>...Hello there", "Copy it exactly"),
    ],
)
def test_part_of_a_long_line_can_be_quoted(quote: str, reason: str) -> None:
    session = FakeSession({"npm start": (None, "")}, {URL: (200, PAGE)})
    agent_run, _ = follow("web", session, *GOOD_WEB)
    judge("web", agent_run, *[review("Start", 3, quote)] * 3)
    rejected = agent_run.reviewer_answers[0].rejected_because
    assert reason in rejected if reason else rejected == ""


@pytest.mark.parametrize(("bad", "reason"), BAD_QUOTES, ids=[reason for _, reason in BAD_QUOTES])
def test_a_wrong_quote_is_rejected_with_the_reason(bad: Turn, reason: str) -> None:
    agent_run, _ = follow("web", SERVER, *GOOD_WEB)
    good = review("Install the dependencies", 2, "  listening ")
    verdict, provider = judge("web", agent_run, bad, good)
    assert reason in json.loads(provider.received[1])[0] if bad.tool_calls else provider.received[1]
    assert verdict.result == "passed"

    first, second = agent_run.reviewer_answers
    assert reason in first.rejected_because
    assert (second.answer or {})["log_quote"] == "  listening "
    assert second.rejected_because == ""


def test_the_reviewer_gets_two_more_tries() -> None:
    agent_run, _ = follow("web", SERVER, *GOOD_WEB)
    bad = review("Start", 3, "everything works")
    verdict, provider = judge("web", agent_run, *[bad] * 4)
    assert verdict.result == "inconclusive"
    assert len(provider.received) == len(agent_run.reviewer_answers) == 3
    assert all(answer.answer and answer.rejected_because for answer in agent_run.reviewer_answers)


def test_every_line_the_reviewer_sees_can_be_quoted() -> None:
    lines = [f"\x1b[31mline {number} of a long page\x1b[0m" for number in range(200)]
    session = FakeSession({"npm start": (None, "")}, {URL: (200, "\n".join(lines))})
    agent_run, _ = follow("web", session, *GOOD_WEB)
    _, provider = judge("web", agent_run, review("Start", 3, "line 199 of a long page"))
    shown = provider.received[0].split("<log>")[1]
    quoted = [line for line in shown.splitlines() if line.startswith("line")]
    assert 20 < len(quoted) < 200
    assert set(quoted) <= {f"line {number} of a long page" for number in range(200)}
    assert agent_run.reviewer_answers[0].rejected_because == ""


def test_the_log_is_saved_with_every_reviewer_answer(tmp_path: Path) -> None:
    agent_run, _ = follow("web", SERVER, *GOOD_WEB)
    bad = review("Start", 3, "everything works")
    verdict, _ = judge("web", agent_run, bad, review("Start", 2, "listening"))
    report = TestReport(verdict, agent_run, None, "", None, 1, "my repo", WEB.text)
    path = save_log(report, tmp_path / "reports")
    saved = json.loads(path.read_text())
    assert path.name.startswith("my-repo-")
    assert path.stat().st_mode & 0o777 == 0o600
    assert [a["answer"]["log_quote"] for a in saved["run"]["reviewer_answers"]] == [
        "everything works",
        "listening",
    ]
    assert saved["run"]["steps"][2]["output"] == "<h1>Shouts</h1>"


def test_a_pass_is_not_accepted_if_the_reviewer_disagrees() -> None:
    agent_run, _ = follow("web", SERVER, *GOOD_WEB)
    doubt = review("Start", 3, "<h1>Shouts</h1>", project_worked=False)
    assert judge("web", agent_run, doubt)[0].result == "inconclusive"
