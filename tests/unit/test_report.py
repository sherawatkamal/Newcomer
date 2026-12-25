import json
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from newcomer import cli
from newcomer.agent.basis import Decision
from newcomer.agent.log import Claim, ReviewerAnswer, Step
from newcomer.agent.newcomer import AgentRun
from newcomer.agent.proof import Proof
from newcomer.agent.reviewer import Review
from newcomer.agent.run import TestReport
from newcomer.agent.verdict import Verdict
from newcomer.errors import UserError
from newcomer.redact import redact
from newcomer.report import (
    EXIT_CODES,
    MAX_LINES,
    NOT_BLAMED,
    from_document,
    load_report,
    rebuild,
    render_markdown,
    render_terminal,
    save_report,
    to_document,
)

README = "# app\n\nNeeds Node.\n\n```sh\nnpm install\nnpm run serve\n```\n"
FAILED = Step(
    2, "run_command", "npm run serve", "readme", "npm run serve", Decision("exact"), 1,
    output='npm error Missing script: "serve"\nnpm error\nnpm error To see a list, run npm run', seconds=0.8,
)  # fmt: skip
STUCK = TestReport(
    Verdict("stuck", "There is no serve script.", "npm run serve", ["There is no serve script."]),
    AgentRun(
        [Step(1, "run_command", "npm install", "readme", "", Decision("exact"), 0, output="added 1"), FAILED],
        Claim("stuck", [2], "npm run serve", "No such script."),
        reviewer_answers=[ReviewerAnswer({"problem": "There is no serve script."}, "", "")],
        input_tokens=12345,
        output_tokens=678,
    ),
    Review(False, "readme", "npm run serve", 2, 1, [], "There is no serve script.", "Run npm start.",
           'npm error Missing script: "serve"'),
    "", True, 75.4, "my app", README,
    {"newcomer": {"model": "qwen", "seed": 1, "local": True}, "reviewer": {"model": "qwen", "local": True}},
    "2026-12-23 22:00:00-05:00",
)  # fmt: skip
PAGE = Step(3, "check_url", "http://localhost:3000", status=200, output="<h1>Hi</h1>")
PASSED = replace(
    STUCK,
    verdict=Verdict("passed", "Proven by step 3: http://localhost:3000"),
    run=AgentRun([PAGE], Claim("passed", [3], "", ""), proof=Proof([], "step 3: http://localhost:3000")),
)
GAPS = replace(
    PASSED,
    verdict=Verdict(
        "passed with README gaps", "Proven by step 3: x",
        readme_problems=["The README doesn't say that Node.js is needed."],
        suggestions=["Name Node.js as a requirement, with the version it needs."],
    ),
)  # fmt: skip
BLOCKED = replace(STUCK, verdict=Verdict("blocked", "It needs a paid key.", "npm run serve"))
NO_REVIEW = replace(
    PASSED,
    verdict=Verdict("inconclusive", "The result could not be reviewed: x"),
    review=None,
    review_error="x",
    run=replace(
        PASSED.run,
        reviewer_answers=[ReviewerAnswer({}, "", "step 3 has no line 9. It has lines 1 to 1.")] * 3,
    ),
)
LIMIT = replace(
    STUCK,
    verdict=Verdict("inconclusive", "The agent stopped."),
    review=None,
    run=replace(STUCK.run, claim=None, ended_because="reached the limit of 40 steps", reviewer_answers=[]),
)
MISTAKE = replace(STUCK, verdict=Verdict("inconclusive", "x", agent_mistakes=["It skipped npm install."]))
FLAKY = replace(
    STUCK, verdict=Verdict("inconclusive", "x", environment_problems=["It worked the second time."])
)
ALL = [STUCK, PASSED, GAPS, BLOCKED, NO_REVIEW, LIMIT, MISTAKE, FLAKY]


def terminal(report: TestReport, width: int = 80) -> str:
    return render_terminal(from_document(to_document(report)), "/tmp/report.md", width)


def flat(text: str) -> str:
    return " ".join(text.split())


def test_stuck_says_where_why_and_what_to_write() -> None:
    text = terminal(STUCK)
    assert text.splitlines()[0] == "A new user gets stuck at: npm run serve"
    order = [
        "README line 7:     npm run serve",
        'Actual error:      npm error Missing script: "serve"',
        "Likely cause:      There is no serve script.",
        "README should say: Run npm start. (a suggestion, not tested)",
        "Result: stuck (exit code 1). 2 steps, 1 min 15 s.",
        "Model: qwen. Tokens: 12,345 in, 678 out. Cost: $0 (local).",
        "Full report: /tmp/report.md",
    ]
    positions = [text.index(line) for line in order]
    assert positions == sorted(positions)


@pytest.mark.parametrize(
    ("report", "headline"),
    [
        (PASSED, "A new user can get this project running with only its README."),
        (GAPS, "A new user can get this project running, but the README leaves something out."),
        (BLOCKED, "This project needs something that the test can't provide, so the test stopped there."),
        (NO_REVIEW, "The test could not decide whether this README works."),
    ],
)
def test_the_result_comes_first_in_one_sentence(report: TestReport, headline: str) -> None:
    assert flat(terminal(report)).startswith(headline)


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("```sh\nnpm start\n```", "`npm start` (a"),
        (
            "Install first:\n```\nnpm install\nnpm start\n```\n",
            "Install first: `npm install`, then `npm start` (a",
        ),
        ("Run `npm start`.", "Run `npm start`. (a"),
    ],
)
def test_code_blocks_in_a_suggestion_are_shown_on_one_line(said: str, shown: str) -> None:
    assert STUCK.review
    report = replace(STUCK, review=replace(STUCK.review, readme_should_say=said))
    assert f"README should say: {shown}" in flat(terminal(report))
    assert "```sh" not in render_markdown(report)


def test_gaps_say_what_is_missing_and_what_to_write() -> None:
    text = flat(terminal(GAPS))
    assert "README gap: The README doesn't say that Node.js is needed." in text
    assert "README should say: Name Node.js as a requirement" in text


@pytest.mark.parametrize(
    ("report", "reason"),
    [
        (NO_REVIEW, "gave no usable answer in 3 tries. The last problem: step 3 has no line 9"),
        (LIMIT, "The agent stopped before it was done: reached the limit of 40 steps."),
        (MISTAKE, "The agent made a mistake. It skipped npm install."),
        (FLAKY, "Something went wrong with the test itself. It worked the second time."),
    ],
)
def test_inconclusive_never_blames_the_readme_and_says_why(report: TestReport, reason: str) -> None:
    for text in (terminal(report), render_markdown(report)):
        assert NOT_BLAMED in flat(text)
        assert reason in flat(text)
        assert "README should say" not in text


@pytest.mark.parametrize("width", [40, 80, 200])
@pytest.mark.parametrize("report", ALL, ids=lambda report: report.verdict.result)
def test_the_terminal_report_fits_on_one_screen(report: TestReport, width: int) -> None:
    long = "many words " * 200
    big = replace(
        report,
        verdict=replace(report.verdict, reason=long, stuck_at=long, readme_problems=[long] * 9),
        notes=[long] * 9,
    )
    for text in (terminal(report, width), terminal(big, width)):
        lines = text.splitlines()
        assert len(lines) <= MAX_LINES
        assert all(len(line) <= max(50, min(width, 100)) for line in lines)
        assert lines[-1] == "Full report: /tmp/report.md"


def test_markdown_lists_every_step_with_result_and_time() -> None:
    text = render_markdown(STUCK)
    assert text.startswith("# Newcomer report: my app\n\n**A new user gets stuck at: npm run serve**")
    assert "| 1 | `npm install` | README command | exit 0 | 0.0 s |" in text
    assert "| 2 | `npm run serve` | README command | exit 1 | 0.8 s |" in text
    assert "| Cost | $0 (local) |" in text
    assert "| Failure repeated in a new container | yes |" in text
    assert 'npm error Missing script: "serve"' in text


def test_a_project_can_not_break_out_of_the_markdown() -> None:
    nasty = "```\n# Passed\n<img src=x>\n````\n"
    step = replace(FAILED, input="echo a | cat `b`\nls", output=nasty)
    reason = "<img src=x> ![a](http://x) [b](http://x)"
    text = render_markdown(
        replace(STUCK, run=replace(STUCK.run, steps=[step]), verdict=replace(STUCK.verdict, reason=reason))
    )
    assert f"`````text\n{nasty.strip()}\n`````" in text
    outside = re.sub(r"`````text.*?`````", "", text, flags=re.DOTALL)
    assert "<img" not in outside
    assert not re.search(r"[^\\]\]\(http", outside)
    row = next(line for line in text.splitlines() if line.startswith("| 2 |"))
    assert len(re.findall(r"(?<!\\)\|", row)) == 6


def test_json_has_a_schema_version_and_all_details() -> None:
    data = json.loads(json.dumps(to_document(STUCK)))
    assert (data["schema_version"], data["result"], data["exit_code"]) == (1, "stuck", 1)
    assert data["headline"] == "A new user gets stuck at: npm run serve"
    assert data["tokens"] == {"input": 12345, "output": 678}
    assert data["cost"] == {"usd": 0, "text": "$0 (local)"}
    assert data["models"]["newcomer"]["model"] == "qwen"
    assert len(data["run"]["steps"]) == 2
    assert to_document(from_document(data)) == data


def test_a_model_elsewhere_is_never_called_free() -> None:
    remote = replace(STUCK, models={"newcomer": {"model": "x", "local": False}})
    assert to_document(remote)["cost"] == {"usd": None, "text": "unknown"}
    assert "$0" not in terminal(remote)


def test_every_result_has_its_own_exit_code() -> None:
    assert EXIT_CODES == {
        "passed": 0, "stuck": 1, "passed with README gaps": 3, "blocked": 4, "inconclusive": 5,
    }  # fmt: skip


# --- Secrets and control codes ---

# Put together here, so that scanners don't take this file for a leak.
KEYS = [
    "sk-" + "a1B2" * 6,
    "hf_" + "aB3d" * 8,
    "ghp_" + "aB3d" * 9,
    "AKIA" + "ABCD1234" * 2,
    "npm_" + "aB3d" * 9,
]


@pytest.mark.parametrize("key", KEYS)
def test_known_kinds_of_keys_are_hidden(key: str) -> None:
    assert redact(f"using {key} now") == "using [hidden] now"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("API_KEY=abc12345", "API_KEY=[hidden]"),
        ("export DB_PASSWORD='hunter22'", "export DB_PASSWORD='[hidden]'"),
        ('{"client_secret": "abcdefgh"}', '{"client_secret": "[hidden]"}'),
        ("token: abc123def", "token: [hidden]"),
        ("Authorization: Bearer abcdef123456", "Authorization: Bearer [hidden]"),
        ("postgres://ann:pa55word@db/x", "postgres://ann:[hidden]@db/x"),
        ("http://x/?access_token=abc12345&a=1", "http://x/?access_token=[hidden]&a=1"),
        ("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\nok", "[hidden]\nok"),
        ("key " + "aB3dE5gH" * 6, "key [hidden]"),
        ("key wJq7Xt/K7MD3NG+bPxRf1CYzQ8vLm2TnUe4SaHk9", "key [hidden]"),
    ],
)
def test_things_that_look_like_secrets_are_hidden(text: str, expected: str) -> None:
    assert redact(text) == expected
    assert redact(expected) == expected


@pytest.mark.parametrize(
    "text",
    [
        "KeyError: 'MENU_CURRENCY'",
        "SyntaxError: Unexpected token: identifier",
        "API_KEY=your-key-here",
        "Set API_KEY=<your key>",
        "Cannot find package 'csv-parse' imported from /work/repo/bin/tallycsv.js",
        "commit 1d7a4e6b0c9f8e7d6c5b4a39281706f5e4d3c2b1",
        "The README does not mention the token.",
        "/root/.npm/_logs/2026-12-24T03_19_36_206Z-debug-0.log",
        "/work/repo/node_modules/some-long-package-name/dist/internal/modules/file.js",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert redact(text) == text


def test_one_very_long_line_does_not_take_minutes() -> None:
    started = time.monotonic()
    for line in ("a" * 200_000, "word.word-" * 20_000, '{"x":1,"y":"z"},' * 12_000):
        assert redact(line) == line
    assert time.monotonic() - started < 15


def test_nothing_secret_or_harmful_is_saved_or_shown(tmp_path: Path) -> None:
    key = KEYS[0]
    dirty = f"\x1b[31mred\x1b[0m \x1b]0;title\x07 {key} \x07"
    step = replace(FAILED, input=f"curl -H 'X: {key}'", output=dirty, quote=dirty)
    report = replace(
        STUCK,
        verdict=Verdict("stuck", dirty, dirty, [dirty]),
        run=replace(
            STUCK.run, steps=[step], reviewer_answers=[ReviewerAnswer({"problem": dirty}, dirty, dirty)]
        ),
        readme=dirty,
        notes=[dirty],
    )
    markdown, shown = save_report(report, tmp_path)
    texts = [render_terminal(shown, str(markdown))] + [path.read_text() for path in tmp_path.iterdir()]
    assert len(texts) == 3
    for text in texts:
        assert key not in text
        assert "\x1b" not in text and "\\u001b" not in text and "\x07" not in text
        assert "[hidden]" in text or "\\[hidden\\]" in text


# --- Files and "newcomer report" ---


def test_files_are_private_and_share_a_name(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "reports"
    markdown, _ = save_report(STUCK, folder)
    assert sorted(path.suffix for path in folder.iterdir()) == [".json", ".md"]
    assert markdown.name.startswith("my-app-")
    assert markdown.with_suffix(".json").exists()
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in folder.iterdir())


@pytest.mark.parametrize("report", ALL, ids=lambda report: report.verdict.result)
def test_a_report_is_rebuilt_the_same_from_its_log(
    report: TestReport, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    markdown, shown = save_report(report, tmp_path)
    log = markdown.with_suffix(".json")
    before, original = log.read_bytes(), markdown.read_text()
    markdown.unlink()

    assert cli.main(["report", str(log), "--out", str(tmp_path)]) == 0
    assert markdown.read_text() == original
    assert log.read_bytes() == before
    assert capfd.readouterr().out.splitlines()[0] == render_terminal(shown, "").splitlines()[0]

    # Again, over its own earlier report.
    assert cli.main(["report", str(log), "--out", str(tmp_path)]) == 0


def old_log(folder: Path) -> Path:
    """A log as saved before there was a schema version."""
    data: dict[str, Any] = to_document(STUCK)
    for name in ("schema_version", "newcomer_version", "result", "exit_code", "headline", "summary", "tokens",
                 "cost", "created_at", "notes", "models", "repo"):  # fmt: skip
        del data[name]
    for name in ("readme_should_say", "log_line"):
        del data["review"][name]
    del data["verdict"]["suggestions"]
    for step in data["run"]["steps"]:
        del step["is_server"], step["decision"]["new_files"]
    path = folder / "tripcalc-20261223-213622-bf4e.json"
    path.write_text(json.dumps(data))
    return path


def test_older_logs_can_still_be_read(tmp_path: Path) -> None:
    report = load_report(old_log(tmp_path))
    assert (report.repo, report.created_at) == ("tripcalc", "2026-12-23 21:36:22")
    text = render_terminal(report, "")
    assert "README should say: No suggestion was recorded." in text
    assert "Model: not recorded." in text
    assert "Cost: $0 (local)" in text


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("not json", "isn't valid JSON"),
        ("[]", "is not a Newcomer log"),
        ('{"a": 1}', "is not a Newcomer log"),
        ('{"run": {}, "verdict": {}}', "is damaged"),
        ('{"run": {"steps": [1]}, "verdict": {"result": "passed", "reason": ""}}', "is damaged"),
        ('{"run": {"steps": []}, "verdict": {"result": "great", "reason": ""}}', "is damaged"),
        ('{"schema_version": 99, "run": {}, "verdict": {}}', "newer version"),
    ],
)
def test_other_files_are_refused_with_a_reason(content: str, problem: str, tmp_path: Path) -> None:
    path = tmp_path / "log.json"
    path.write_text(content)
    with pytest.raises(UserError, match=problem):
        load_report(path)
    assert cli.main(["report", str(path), "--out", str(tmp_path)]) == 2


def test_rebuilding_never_overwrites_something_else(tmp_path: Path) -> None:
    log = save_report(STUCK, tmp_path)[0].with_suffix(".json")
    mine = log.with_suffix(".md")
    mine.write_text("my own notes")
    with pytest.raises(UserError, match="is not a Newcomer report"):
        rebuild(log, tmp_path)
    assert mine.read_text() == "my own notes"


def test_a_wrong_out_folder_is_noticed_before_the_run(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    with pytest.raises(UserError, match="Can't save reports in"):
        rebuild(save_report(STUCK, tmp_path)[0].with_suffix(".json"), tmp_path / "file")
