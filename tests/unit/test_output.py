import pytest

from newcomer.sandbox.docker_cli import KEEP_END, KEEP_START, Output


def output_of(text: str, piece: int = 65536) -> Output:
    output = Output()
    for start in range(0, len(text), piece):
        output.add(text[start : start + piece], "stdout")
    return output


def test_output_that_fits_is_kept_exactly() -> None:
    text = "x" * (KEEP_START + KEEP_END)
    assert (output_of(text).stdout, output_of(text).truncated) == (text, False)
    assert (Output().stdout, Output().stderr, Output().truncated) == ("", "", False)


@pytest.mark.parametrize("piece", [1000, 65536, 5_000_000])
def test_long_output_keeps_its_start_and_end_and_says_how_much_is_missing(piece: int) -> None:
    text = "FIRST LINE\n" + "".join(f"{number}\n" for number in range(400_000)) + "LAST LINE\n"
    output = output_of(text, piece)
    removed = len(text) - KEEP_START - KEEP_END
    marker = f"\n[... {removed} characters removed ...]\n"
    assert output.stdout == text[:KEEP_START] + marker + text[-KEEP_END:]
    assert output.stdout.startswith("FIRST LINE\n") and output.stdout.endswith("\nLAST LINE\n")
    assert output.truncated


def test_one_character_too_many_is_already_reported() -> None:
    output = output_of("x" * (KEEP_START + KEEP_END + 1))
    assert output.truncated
    assert "[... 1 characters removed ...]" in output.stdout


def test_each_stream_has_its_own_room() -> None:
    output = output_of("x" * (KEEP_START + KEEP_END + 1))
    output.add("the error", "stderr")
    assert output.stderr == "the error"


def test_endless_output_does_not_fill_the_memory() -> None:
    output = Output()
    piece = "x" * 65536
    for _ in range(3000):  # about 200 MB
        output.add(piece, "stdout")
    assert len(output.stdout) < KEEP_START + KEEP_END + 100
    assert sum(map(len, output._streams["stdout"]._end)) <= KEEP_END + len(piece)
