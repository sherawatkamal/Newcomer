import pytest

from newcomer.agent.shell import UnparsableError, split_command


@pytest.mark.parametrize(
    ("text", "programs"),
    [
        ("npm install", [["npm", "install"]]),
        ("cat a | sort", [["cat", "a"], ["sort"]]),
        ("one; two && three || four", [["one"], ["two"], ["three"], ["four"]]),
        ("one\ntwo", [["one"], ["two"]]),
        ("(cd app && make)", [["cd", "app"], ["make"]]),
        ("echo $(rm -rf x) `id`", [["echo", "$(rm -rf x)", "`id`"], ["rm", "-rf", "x"], ["id"]]),
        ('echo "a; b $(two)"', [["echo", "a; b $(two)"], ["two"]]),
        ("echo 'a; $(b)'", [["echo", "a; $(b)"]]),
        ("X=$(one) two", [["two"], ["one"]]),
        ("bash -c 'one; two'", [["one"], ["two"]]),
        ("sudo env A=1 one", [["one"]]),
        ("one \\\n  --flag", [["one", "--flag"]]),
        ("one # two; three", [["one"]]),
    ],
)
def test_finds_every_command_that_would_run(text: str, programs: list[list[str]]) -> None:
    assert [part.words for part in split_command(text)] == programs


def test_finds_the_files_that_redirects_use() -> None:
    (part,) = split_command("one < in.txt > out.txt 2>> 'my log' 2>&1")
    assert part.words == ["one"]
    assert (part.reads, part.writes) == (["in.txt"], ["out.txt", "my log"])


@pytest.mark.parametrize(
    "text",
    [
        "cat <<EOF\nx\nEOF",
        "for f in *; do rm $f; done",
        "if true; then one; fi",
        "one &",
        "diff <(one) <(two)",
        "echo $((1 + 2))",
        "echo ${A:-$(one)}",
        "$PROGRAM install",
        "eval 'one'",
        "f() { one; }",
        "one 'never closed",
        "(one",
        "one)",
        "echo x > $FILE",
        "",
    ],
)
def test_refuses_what_it_cannot_fully_parse(text: str) -> None:
    with pytest.raises(UnparsableError):
        split_command(text)


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("one && two", [False, False]),
        ("one | tail", [True, False]),
        ("one || true", [True, False]),
        ("one; two", [True, False]),
        ("one;", [False]),
        ("one && two | tail", [True, True, False]),
        ("(one) | tail", [True, False]),
        ("bash -c 'one' | tail", [True, False]),
        ("echo $(one)", [False, True]),
    ],
)
def test_knows_which_failures_would_go_unnoticed(text: str, hidden: list[bool]) -> None:
    assert [part.hides_failure for part in split_command(text)] == hidden
