import pytest

from newcomer.agent.readme import output_matches, parse_readme
from tests.fixture_answers import FIXTURES, FixtureAnswer
from tests.fixture_repos import FIXTURES_DIR, readme_commands, readme_sample_output, readme_url


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.folder)
def test_finds_commands_output_and_urls(fixture: FixtureAnswer) -> None:
    text = (FIXTURES_DIR / fixture.folder / "README.md").read_text()
    readme = parse_readme(text)
    assert [(c.section, c.command) for c in readme.commands if c.in_block] == [
        (c.section, c.command) for c in readme_commands(text)
    ]
    assert [o.text for o in readme.expected_outputs] == [o for o in [readme_sample_output(text)] if o]
    assert readme.urls == [url for url in [readme_url(text)] if url]


def test_separates_prompts_from_output() -> None:
    readme = parse_readme("```console\n$ greet \\\n    Ana\nHello, Ana!\n$ greet --bye\nBye!\n```\n")
    assert [c.command for c in readme.commands] == ["greet Ana", "greet --bye"]


def test_blocks_that_are_not_commands_are_ignored() -> None:
    readme = parse_readme("Use it from code:\n\n```js\nimport x from 'x'\n```\n\n```\nsrc/\n  app.py\n```\n")
    assert readme.commands == []
    assert readme.expected_outputs == []


def test_quotes_ignore_markdown_and_line_breaks_but_not_words() -> None:
    readme = parse_readme("# A\n\nSet the `PORT` variable\nto **any** number.\n")
    assert readme.find("set the PORT variable to any number") is not None
    assert readme.find("set the PORT") is not None
    assert readme.find("set the port to any number") is None
    assert readme.find("et the PORT") is None
    assert readme.find("") is None


# Rule 4: when the README shows output, the real output is compared with it.


@pytest.mark.parametrize(
    ("expected", "actual", "same"),
    [
        ("travel  412.50\nfood 96.20", "travel 412.50\nfood   96.20\n", True),
        ("done", "starting\ndone\nbye", True),
        ("Built in 12ms (v1.2.3)", "Built in 340 ms (v1.4.0)", True),
        ("Built 12 files", "Built 13 files", False),
        ("first\n...\nlast", "first\na\nb\nlast", True),
        ("travel 412.50", "travel 412.51", False),
        ("a\nb", "b\na", False),
        ("a: gif", "Error", False),
    ],
)
def test_compares_output(expected: str, actual: str, same: bool) -> None:
    assert output_matches(expected, actual) is same
