"""Only what the README says may be done."""

import pytest

from newcomer.agent.basis import Decision, Purpose, check_command
from newcomer.agent.readme import parse_readme

README = parse_readme("""\
# birdfeed

Shows bird sightings. It is written with redis-py and Flask.

## Requirements

- Ruby 3.2 or newer
- Node 20
- PostgreSQL
- libvips must be installed

## Setup

Install the dependencies. Then copy `sample.env` to `.env`.

Set `BIRD_REGION` to your region, for example `BIRD_REGION=north`.

## Usage

Run the tool:

```sh
birdfeed list --region <region>
```

## Development

Install the packages:

```sh
yarn install
```

```sh
cat > notes.txt <<EOF
hello
EOF
```

Run the tests before sending changes.
""")
TRACKED = ["app.py", "lib/feed.py", "sample.env", "README.md"]


def check(
    command: str, quote: str = "", purpose: Purpose = "readme", cwd: str = ".", failed: bool = True
) -> Decision:
    return check_command(command, purpose, quote, README, TRACKED, cwd, readme_failed=failed)


def test_readme_commands_are_allowed_as_written() -> None:
    assert check("yarn install").kind == "exact"
    assert check("yarn   'install'").kind == "exact"
    assert check("birdfeed list --region north").kind == "exact"
    assert check("cd app && yarn install --yes").kind == "exact"
    assert check("birdfeed list --region <region>").kind == "exact"
    assert check("birdfeed delete --region north").kind == "refused"


# Rule 1: the quoted words must themselves ask for the action.


@pytest.mark.parametrize(
    ("command", "quote", "kind"),
    [
        ("npm install", "Install the dependencies", "interpreted"),
        ("pip install -r requirements.txt", "Install the dependencies.", "interpreted"),
        ("cp sample.env .env", "copy `sample.env` to `.env`", "interpreted"),
        ("npm test", "Run the tests before sending changes", "interpreted"),
        # "Run the tool" does not justify an install.
        ("npm install", "Run the tool", "refused"),
        ("pip install flask", "Run the tool", "refused"),
        ("npm run build", "Run the tool", "refused"),
        ("rm -rf node_modules", "Install the dependencies", "refused"),
        ("npm install", "Install", "refused"),
        ("npm install", "Install everything with npm", "refused"),
        ("npm install", "", "refused"),
        # The section has a command of its own.
        ("npm install", "Install the packages", "refused"),
    ],
)
def test_interpreted_commands_need_words_that_ask_for_them(command: str, quote: str, kind: str) -> None:
    assert check(command, quote).kind == kind


# Rule 2: a prerequisite is something the README says the user needs.


@pytest.mark.parametrize(
    ("command", "quote", "kind"),
    [
        ("apt-get update && apt-get install -y postgresql", "PostgreSQL", "prerequisite"),
        ("apt-get install -y libvips-dev", "libvips must be installed", "prerequisite"),
        ("mise use -g node@20", "Node 20", "prerequisite"),
        ("mise use -g ruby@3.4", "Ruby 3.2 or newer", "prerequisite"),
        ("mise use -g ruby@3.1", "Ruby 3.2 or newer", "refused"),
        ("mise use -g node@22", "Node 20", "refused"),
        ("apt-get install -y mysql-server", "PostgreSQL", "refused"),
        # Mentioned, but never called a requirement.
        ("apt-get install -y redis", "It is written with redis-py and Flask", "refused"),
        ("pip install flask", "It is written with redis-py and Flask", "refused"),
        # The project's own dependencies are never prerequisites.
        ("npm install", "Node 20", "refused"),
        ("npm install express", "Node 20", "refused"),
        ("pip install -r requirements.txt", "libvips must be installed", "refused"),
    ],
)
def test_prerequisites_must_be_called_needed(command: str, quote: str, kind: str) -> None:
    assert check(command, quote, "prerequisite").kind == kind


# Rule 3: every part of a command is checked, and unclear commands don't run.


@pytest.mark.parametrize(
    "command",
    [
        "yarn install && npm run build",
        "yarn install | sh",
        "yarn install; pip install flask",
        "yarn install\npip install flask",
        "(yarn install && pip install flask)",
        "ls $(pip install flask)",
        "ls `pip install flask`",
        "ls > app.py",
        "bash -c 'pip install flask'",
        "find . -exec rm {} +",
        "for f in 1; do yarn install; done",
        "cat > other.txt <<EOF\nhello\nEOF",
    ],
)
def test_nothing_can_be_smuggled_in(command: str) -> None:
    decision = check(command, purpose="look")
    assert decision.kind == "refused"
    assert decision.reason


def test_unparsable_text_runs_only_if_the_readme_has_it() -> None:
    assert check("cat > notes.txt <<EOF\nhello\nEOF").kind == "exact"


@pytest.mark.parametrize("command", ["yarn install | tail -5", "yarn install || true", "yarn install; ls"])
def test_a_failure_can_not_be_hidden(command: str) -> None:
    assert "would hide whether" in check(command).reason


def test_made_up_quotes_do_not_allow_writing_files() -> None:
    assert check("echo A=1 > .env", "write settings to .env").kind == "refused"


def test_settings_must_come_from_the_readme() -> None:
    quote = "Set `BIRD_REGION` to your region"
    assert check("export BIRD_REGION=north", quote).kind == "interpreted"
    assert check("export BIRD_REGION=south", quote).kind == "refused"
    assert "never mentions" in check("export BIRD_CURRENCY=EUR", quote).reason
    assert "never mentions" in check("DEBUG=1 yarn install").reason


def test_looking_around_is_free_but_reading_source_is_noted() -> None:
    assert check("ls -la && node --version", purpose="look").kind == "look"
    assert check("cat README.md sample.env", purpose="look").source_files == []
    assert check("cat app.py", purpose="look").source_files == ["app.py"]
    assert check("head -5 feed.py", purpose="look", cwd="lib").source_files == ["lib/feed.py"]
    assert check("grep -r currency .", purpose="look").source_files == ["app.py", "lib/feed.py"]
    assert check("cat *.py", purpose="look").source_files == ["app.py"]
    assert check("curl -s localhost:3000/", purpose="look").kind == "look"
    assert check("curl -s https://example.com/", purpose="look").kind == "refused"


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("cat app.py", ["app.py"]),
        ("ls && cat ./app.py", ["app.py"]),
        ("cd lib && cat feed.py", ["lib/feed.py"]),
        ("cat /work/repo/app.py", ["app.py"]),
        ("cat < app.py", ["app.py"]),
        ('echo "$(<app.py)"', ["app.py"]),
        ("head ap?.py", ["app.py"]),
        ("grep -rn currency", ["app.py", "lib/feed.py"]),
        ("grep -r currency /work/repo", ["app.py", "lib/feed.py"]),
        ("grep -e currency app.py", ["app.py"]),
    ],
)
def test_source_can_be_read_only_after_a_readme_step_failed(command: str, files: list[str]) -> None:
    early = check(command, purpose="look", failed=False)
    assert (early.kind, early.refused_read, early.source_files) == ("refused", True, files)
    assert "Continue with the README" in early.reason
    late = check(command, purpose="look", failed=True)
    assert (late.kind != "refused", late.source_files) == (True, files)


@pytest.mark.parametrize(
    "command", ["cat README.md", "cat sample.env", "ls -la", "ls | grep app.py", "cat /etc/os-release"]
)
def test_other_reads_are_always_fine(command: str) -> None:
    assert check(command, purpose="look", failed=False).kind == "look"


@pytest.mark.parametrize("command", ["git log -p", "git log --patch -1", "cat $FILE", "cat {app,x}.py"])
def test_source_can_not_be_read_in_unclear_ways(command: str) -> None:
    assert check(command, purpose="look").kind == "refused"


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("mise which node", "look"),
        ("mise current", "look"),
        ("mise current python", "look"),
        ("mise where node@22", "look"),
        ("mise latest node", "look"),
        ("mise ls-remote node", "look"),
        ("git log --oneline", "look"),
        ("mise which node python", "refused"),
        ("mise which --help node", "refused"),
        ("mise exec node -- node x.js", "refused"),
        ("mise uninstall node", "refused"),
        ("mise run build", "refused"),
        ("mise settings set experimental true", "refused"),
    ],
)
def test_version_checks_are_allowed_by_exact_form(command: str, kind: str) -> None:
    for purpose in ("look", "prerequisite"):
        assert check(command, "Node 20", purpose, failed=False).kind == kind


def test_listing_npm_scripts_is_allowed_only_after_a_failure() -> None:
    assert check("npm run", purpose="look", failed=False).kind == "refused"
    assert check("npm run", purpose="look", failed=True).kind == "look"
    assert check("npm run 2>&1 | head", purpose="look", failed=True).kind == "look"


@pytest.mark.parametrize(
    "command",
    [
        "npm run start",
        "npm run build",
        "npm run --silent start",
        "npm run -- start",
        "npm run --if-present",
        "npm run && npm run start",
        "npm run > app.py",
        "npm_config_x=1 npm run",
        "yarn run",
        "npm",
    ],
)
def test_nothing_more_than_listing_npm_scripts_is_allowed(command: str) -> None:
    assert check(command, purpose="look", failed=True).kind == "refused"


NOTES = parse_readme("""\
# x

Put a `.md` file in the `notes` folder and reload the page.

Create a file in `data/raw`. The notes folder is read at startup. Save it to disk.
""")


@pytest.mark.parametrize(
    ("command", "quote", "allowed"),
    [
        ('echo "# Hi" > notes/new.md', "Put a .md file in the notes folder", True),
        ('echo "# Hi" > notes/new.md', "Put a `.md` file in the `notes` folder and reload the page.", True),
        ("cd notes && echo hi > new.md", "Put a .md file in the notes folder", True),
        ("touch notes/new.md", "Put a .md file in the notes folder", True),
        ("printf 'a\\n' > data/raw/any.csv", "Create a file in data/raw", True),
        # Another folder, another type, or a way out of the folder.
        ("echo hi > other/new.md", "Put a .md file in the notes folder", False),
        ("echo hi > new.md", "Put a .md file in the notes folder", False),
        ("echo hi > notes/new.js", "Put a .md file in the notes folder", False),
        ("echo hi > notes/../src/new.md", "Put a .md file in the notes folder", False),
        ("echo hi > /etc/notes/new.md", "Put a .md file in the notes folder", False),
        ("echo hi > notes/sub/new.md", "Put a .md file in the notes folder", False),
        ("echo hi > notes/*.md", "Put a .md file in the notes folder", False),
        ("cd /etc && echo hi > notes/new.md", "Put a .md file in the notes folder", False),
        ("touch src/new.md", "Put a .md file in the notes folder", False),
        ("touch -t 0101 notes/new.md", "Put a .md file in the notes folder", False),
        ("echo hi > data/any.csv", "Create a file in data/raw", False),
        # Words that name the folder, but don't ask for a file there.
        ("echo hi > notes/new.md", "The notes folder is read at startup", False),
        ("echo hi > notes/new.md", "Save it to disk", False),
        ("echo hi > notes/new.md", "Put any file in the notes folder", False),
        ("echo hi > notes/new.md", "", False),
    ],
)
def test_files_are_created_only_in_a_folder_the_readme_asks_for(
    command: str, quote: str, allowed: bool
) -> None:
    decision = check_command(command, "readme", quote, NOTES, [])
    assert decision.allowed is allowed, decision.reason
    assert bool(decision.new_files) is allowed
