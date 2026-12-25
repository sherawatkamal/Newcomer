"""The dashboard's server, without Docker or a model. The engine is replaced where a job must run."""

import asyncio
import hashlib
import json
import signal
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

import newcomer.web.jobs as jobs_module
from newcomer.errors import UserError
from newcomer.investigate.running import only_one
from newcomer.investigate.schemas import Investigation
from newcomer.investigate.store import EventStore
from newcomer.investigate.verdict import ALWAYS
from newcomer.web.command import serve
from newcomer.web.diagnostics import check_ollama
from newcomer.web.server import listen
from newcomer.web.views import result_of, running_commands, sandboxes, stages
from tests.helpers import Cli, make_repo
from tests.web import Dashboard, dashboard

ONE = "inv-20260101-000000-aaaaaa"
TWO = "inv-20260102-000000-bbbbbb"
PATCH = b"diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
RESOLVED = "verified_without_regression_tests"
CONTRACT = {"setup": [], "command": "python a.py", "timeout_seconds": 60}
REPO = {"a.py": "raise SystemExit(1)\n", "requirements.txt": "", "test_a.py": "def test_a(): pass\n"}


def repair_events(verdict: str, content: bytes = PATCH, **patch: Any) -> list[tuple[str, dict[str, Any]]]:
    record = {
        "sha256": hashlib.sha256(content).hexdigest(), "file": f"{ONE}-fix1.patch", "files": ["a.py"],
        "lines": 2, **patch,
    }  # fmt: skip
    candidate = {
        "id": "fix1", "snapshot_sha256": "s", "contract_sha256": "c",
        "proposal": {"explanation": "Two.", "edits": [{"path": "a.py", "old": "x = 1", "new": "x = 2"}]},
    }  # fmt: skip
    result = {
        "candidate_id": "fix1", "verdict": verdict, "reason": f"It was {verdict}.", "base_image_id": "i",
        "snapshot_sha256": "s", "contract_sha256": "c", "seconds": 3,
    }  # fmt: skip
    return [
        ("repair_received", {"candidate": candidate}),
        ("patch_created", {"repair": "fix1", "patch": record}),
        ("verification_started", {"repair": "fix1", "container": "newcomer-v"}),
        ("verification_finished", {"repair": "fix1", "result": result}),
    ]


def save(
    database: Path, name: str, *events: tuple[str, dict[str, Any]], outcome: str = "reproduced", **more: Any
) -> None:
    start = {"repo": "demo", "snapshot_sha256": "s", "notes": [], "containers_at_once": 2, **more}
    with EventStore(database) as store:
        store.append(name, "investigation_started", start)
        store.append(name, "contract_frozen", {"contract": CONTRACT, "sha256": "c", "given": ["command"]})
        for kind, data in events:
            store.append(name, kind, data)
        if outcome:
            store.append(name, "finished", {"conclusion": {"outcome": outcome, "reason": "Because."}})


def save_patch(database: Path, content: bytes = PATCH) -> Path:
    folder = database.parent / "patches"
    folder.mkdir()
    (folder / f"{ONE}-fix1.patch").write_bytes(content)
    return folder / f"{ONE}-fix1.patch"


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "db"


@pytest.fixture
def server(database: Path) -> Iterator[Dashboard]:
    with dashboard(database) as running:
        yield running


# --- Who gets an answer ---


PROTECTED = [
    "/api/investigations", f"/api/investigations/{ONE}",
    f"/api/investigations/{ONE}/repairs/fix1/patch/download",
    "/api/stream", "/api/diagnostics", "/api/nothing", "/%61pi/investigations",
]  # fmt: skip


@pytest.mark.parametrize("path", PROTECTED)
def test_only_the_key_of_the_printed_link_gives_access(server: Dashboard, path: str) -> None:
    key = server.access.key
    assert server.access.link == f"{server.url}/#key={key}" and len(key) >= 43
    wrong = [
        "",
        "Bearer",
        f"Bearer {key}x",
        f"Bearer {key[:-1]}",
        key,
        f"Basic {key}",
        "Bearer \xfc",
    ]
    with server.stranger() as stranger:
        for given in wrong:
            answer = stranger.get(path, headers=[(b"Authorization", given.encode("latin-1"))])
            assert answer.status_code == 401, given
        twice = [("Authorization", f"Bearer {key}"), ("Authorization", "Bearer x")]
        assert stranger.get(path, headers=twice).status_code == 401


def test_the_key_works_only_where_the_page_puts_it(server: Dashboard) -> None:
    """Never where a browser adds it by itself, or where it would end up in histories and logs."""
    key = server.access.key
    with server.stranger() as stranger:
        for cookie in (f"newcomer_{server.port}={key}", f"key={key}", f"Authorization=Bearer {key}"):
            assert stranger.get("/api/investigations", headers={"Cookie": cookie}).status_code == 401
        for name in ("key", "token", "authorization"):
            assert stranger.get("/api/investigations", params={name: key}).status_code == 401
        assert stranger.get("/api/investigations", headers={"Authorization": f"Bearer {key}"}).json() == []


def test_no_cookie_is_ever_set_and_no_answer_tells_the_key(database: Path) -> None:
    static = database.parent / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("THE PAGE")
    save(database, ONE)
    with dashboard(database) as server, server.stranger() as stranger:
        for client in (server.client, stranger):
            for path in ("/", "/history", "/open", f"/open?token={server.access.key}", *PROTECTED):
                if path == "/api/stream":
                    continue  # never ends
                answer = client.get(path)
                assert "set-cookie" not in answer.headers
                assert server.access.key not in answer.text + str(answer.headers.multi_items())
        assert stranger.get("/history").text == "THE PAGE", "the page itself holds no data"


def test_a_link_from_elsewhere_opens_the_page_but_reaches_no_data(database: Path) -> None:
    static = database.parent / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("THE PAGE")
    followed = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}
    with dashboard(database) as server:
        assert server.client.get("/", headers=followed).status_code == 200
        assert server.client.get("/api/investigations", headers=followed).status_code == 403
        assert server.client.get("/", headers={**followed, "Sec-Fetch-Mode": "no-cors"}).status_code == 403


HOSTS = ["evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1", "localhost.evil.example:{port}"]


@pytest.mark.parametrize("host", HOSTS)
def test_dns_rebinding_gets_no_answer_even_with_the_key(server: Dashboard, host: str) -> None:
    answer = server.client.get("/api/investigations", headers={"Host": host.format(port=server.port)})
    assert answer.status_code == 421


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:1", "http://localhost"])
def test_other_websites_can_not_start_or_cancel_anything(server: Dashboard, origin: str) -> None:
    for path in ("/api/investigations", "/api/jobs/x/cancel", "/api/repositories/check"):
        answer = server.client.post(path, json={}, headers={"Origin": origin})
        assert answer.status_code == 403
        assert "access-control-allow-origin" not in answer.headers
    preflight = server.client.options("/api/investigations", headers={"Origin": origin})
    assert preflight.status_code == 403


def test_a_change_must_say_where_it_comes_from(server: Dashboard) -> None:
    with server.stranger(Authorization=f"Bearer {server.access.key}") as without_origin:
        assert without_origin.get("/api/investigations").status_code == 200
        assert without_origin.post("/api/investigations", json={}).status_code == 403
    for site in ("cross-site", "same-site"):
        assert server.client.get("/api/investigations", headers={"Sec-Fetch-Site": site}).status_code == 403


def test_a_form_can_not_pretend_to_be_json(server: Dashboard) -> None:
    answer = server.client.post(
        "/api/repositories/check", content='{"path": "/tmp"}', headers={"Content-Type": "text/plain"}
    )
    assert answer.status_code == 422


def test_a_request_that_is_too_large_is_refused(server: Dashboard) -> None:
    assert server.client.post("/api/investigations", content=b"x" * 600_000).status_code == 413

    def pieces() -> Iterator[bytes]:
        for _ in range(20):
            yield b" " * 50_000

    try:
        status = server.client.post("/api/investigations", content=pieces()).status_code
    except httpx2.TransportError:
        return  # the connection was closed, which is fine too
    assert status >= 400


def test_every_answer_has_the_headers_that_protect_the_page(server: Dashboard) -> None:
    for path in ("/", "/api/investigations", "/api/nothing"):
        headers = server.client.get(path).headers
        assert "script-src 'self'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["cache-control"] == "no-store"


def test_it_listens_only_on_this_computer() -> None:
    with listen(0) as listener:
        assert listener.getsockname()[0] == "127.0.0.1"
        with pytest.raises(UserError, match="Choose another with --port"):
            listen(listener.getsockname()[1])
    with pytest.raises(SystemExit):
        serve(["--host", "0.0.0.0"])
    with pytest.raises(UserError, match="Only models on this computer"):
        serve(["--base-url", "https://api.example.com/v1"])


# --- Files ---


OUTSIDE = [
    "/../../etc/passwd",
    "/assets/../index.html",
    "/assets/%2e%2e/%2e%2e/secret",
    "/assets//etc/passwd",
    "/%2e%2e/secret",
]


@pytest.mark.parametrize("path", OUTSIDE)
def test_pages_never_lead_to_other_files(database: Path, path: str) -> None:
    static = database.parent / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("THE PAGE")
    (static / "assets" / "a.js").write_text("THE SCRIPT")
    (database.parent / "secret").write_text("SECRET")
    with dashboard(database) as server:
        assert server.client.get("/history").text == "THE PAGE"
        assert server.client.get("/assets/a.js").text == "THE SCRIPT"
        with socket.create_connection(("127.0.0.1", server.port)) as raw:  # clients would tidy up the path
            head = [f"GET {path} HTTP/1.1", f"Host: 127.0.0.1:{server.port}"]
            raw.sendall("\r\n".join([*head, "Connection: close", "", ""]).encode())
            answer = b"".join(iter(lambda: raw.recv(65536), b""))
        assert b"SECRET" not in answer and b"root:" not in answer


def test_without_built_pages_it_says_how_to_build_them(server: Dashboard) -> None:
    answer = server.client.get("/")
    assert answer.status_code == 503 and "npm run build" in answer.json()["error"]


def test_only_a_root_of_a_git_repo_is_accepted(server: Dashboard, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo", {**REPO, "sub/b.py": ""})
    plain = tmp_path / "plain"
    plain.mkdir()

    def check(**asked: str) -> httpx2.Response:
        return server.client.post("/api/repositories/check", json=asked)

    found = check(path=str(repo)).json()
    assert found["name"] == "repo" and found["files"] == 4 and found["languages"] == ["python"]
    assert "SystemExit" not in json.dumps(found), "no contents of files"
    assert check(path=str(repo), folder="sub").status_code == 200
    for asked, why in (
        ({"path": "repo"}, "full path"),
        ({"path": str(plain)}, "not a git repository"),
        ({"path": str(repo / "sub")}, "not its root"),
        ({"path": str(repo / "a.py")}, "not a folder"),
        ({"path": str(tmp_path / "none")}, "does not exist"),
        ({"path": f"{repo}\n"[:-1] + "\x00"}, "control characters"),
        ({"path": str(repo), "folder": "../plain"}, "no tracked files"),
    ):
        answer = check(**asked)
        assert answer.status_code == 422 and why in answer.json()["error"], answer.text


# --- What is asked for ---


@pytest.mark.parametrize(
    ("wrong", "field"),
    [
        ({"command": "  "}, "empty"),
        ({"folder": "../x"}, "inside the repo"),
        ({"setup": ["ok", ""]}, "setup.1"),
        ({"mode": "destroy"}, "mode"),
        ({"mode": "repair", "model": None}, "choose a model"),
        ({"mode": "repair", "model": "missing:1b"}, "not a model that Ollama runs"),
        ({"mode": "diagnose", "model": "no-tools:1b"}, "can't use tools"),
        ({"model": "$(touch x)"}, "model"),
        ({"budgets": {"max_tokens": 10**12}}, "budgets.max_tokens"),
        ({"base_url": "http://evil.example"}, "base_url"),
        ({"host_command": "touch x"}, "host_command"),
    ],
)
def test_wrong_input_starts_nothing(
    server: Dashboard, tmp_path: Path, wrong: dict[str, Any], field: str
) -> None:
    repo = make_repo(tmp_path / "repo", REPO)
    asked = {"path": str(repo), "command": "python a.py", "mode": "reproduce", **wrong}
    answer = server.client.post("/api/investigations", json=asked)
    assert answer.status_code == 422 and field in answer.text, answer.text
    assert server.jobs.view() is None


def test_an_unknown_setup_must_be_given(server: Dashboard, engine: "Engine", tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo", {"package.json": "{}", "yarn.lock": ""})
    found = server.client.post("/api/repositories/check", json={"path": str(repo)}).json()
    assert found["setup"] is None and found["setup_note"]
    answer = server.start(repo, "make")
    assert answer.status_code == 422 and "Give the setup commands" in answer.json()["error"]
    engine.end = True
    assert server.start(repo, "make", setup=[]).status_code == 202


# --- The job ---


class Engine:
    """Takes the place of reproduce(). Saves a start, then waits until it is told to end, or cancelled."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, dict[str, Any]]] = []
        self.cleaned = 0
        self.end = False
        self.error: Exception | None = None

    async def __call__(self, path: str, request: Any, store: EventStore, **options: Any) -> None:
        self.calls.append((request, options))
        if self.error:
            raise self.error
        options["log"]("token=abcdefgh12345678")
        name = f"inv-20260101-000000-{len(self.calls):06d}"
        store.append(name, "investigation_started", {"repo": "demo", "snapshot_sha256": "s", "notes": []})
        outcome = "reproduced"
        try:
            while not self.end:  # noqa: ASYNC110 (set by another thread)
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            await asyncio.sleep(0.1)  # as removing a container
            self.cleaned += 1
            outcome = "cancelled"
            raise
        finally:
            store.append(name, "finished", {"conclusion": {"outcome": outcome, "reason": "Done."}})


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    fake = Engine()
    monkeypatch.setattr(jobs_module, "reproduce", fake)
    return fake


def test_only_one_investigation_runs_at_a_time(server: Dashboard, engine: Engine, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo", REPO)
    first = server.start(repo, "python a.py", budgets={"max_experiments": 5, "memory_mb": 1024})
    assert first.status_code == 202 and first.json()["active"]
    job = server.wait(lambda job: job["state"] == "running")
    assert job["lines"] == ["token=[hidden]"], "what the browser gets is redacted"
    second = server.start(repo, "python a.py")
    assert second.status_code == 409 and "already running" in second.json()["error"]
    assert len(engine.calls) == 1

    (summary,) = server.client.get("/api/investigations").json()
    assert summary["result"]["status"] == "running"
    engine.end = True
    server.wait(lambda job: job["state"] == "finished")
    (summary,) = server.client.get("/api/investigations").json()
    assert summary["result"]["status"] == "reproduced"
    assert server.start(repo, "python a.py").status_code == 202

    request, options = engine.calls[0]
    assert request.command == "python a.py" and request.setup is None and request.regression is None
    assert options["budget"].max_experiments == 5 and options["limits"].memory_mb == 1024
    assert options["agent"] is None and options["repair_budget"] is None


def test_two_investigations_in_a_row_have_two_jobs(server: Dashboard, engine: Engine, tmp_path: Path) -> None:
    """The page follows the job that it started. The news about the first one may still be there."""
    repo, engine.end = make_repo(tmp_path / "repo", REPO), True
    first = server.start(repo, "python a.py").json()
    ended = server.wait(lambda job: job["state"] == "finished")
    assert ended["id"] == first["id"]
    engine.end = False
    second = server.start(repo, "python b.py").json()
    assert second["id"] != first["id"]
    assert second["investigation_id"] is None, "never the investigation before it"
    running = server.wait(lambda job: job["investigation_id"] is not None)
    assert (running["id"], running["command"]) == (second["id"], "python b.py")
    assert running["investigation_id"] != ended["investigation_id"]
    for kind, _, data in server.messages():
        if kind == "job":
            assert (data["id"], data["investigation_id"]) == (second["id"], running["investigation_id"])
            break
    assert server.client.post(f"/api/jobs/{first['id']}/cancel", json={}).status_code == 404
    engine.end = True


def test_it_waits_for_an_investigation_in_a_terminal_and_the_other_way_round(
    server: Dashboard, engine: Engine, database: Path, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo", REPO)
    with only_one(database):  # as `newcomer investigate` does
        refused = server.start(repo, "python a.py")
    assert refused.status_code == 409 and "in a terminal" in refused.json()["error"]
    assert not engine.calls and server.jobs.view() is None

    assert server.start(repo, "python a.py").status_code == 202
    job = server.wait(lambda job: job["state"] == "running")
    with pytest.raises(UserError, match="Another investigation is running"), only_one(database):
        pass
    server.client.post(f"/api/jobs/{job['id']}/cancel", json={})
    server.wait(lambda job: job["state"] == "cancelled")
    with only_one(database):
        assert engine.cleaned == 1, "free only after the cleanup"


def test_cancelling_waits_for_the_cleanup(server: Dashboard, engine: Engine, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo", REPO)
    server.start(repo, "python a.py")
    job = server.wait(lambda job: job["state"] == "running")
    assert server.client.post("/api/jobs/another/cancel", json={}).status_code == 404
    for _ in range(2):  # a second click must not hurry the cleanup
        answer = server.client.post(f"/api/jobs/{job['id']}/cancel", json={})
        assert answer.status_code == 202 and answer.json()["state"] == "cancelling"
    assert server.start(repo, "python a.py").status_code == 409, "still removing containers"
    server.wait(lambda job: job["state"] == "cancelled")
    assert engine.cleaned == 1
    (summary,) = server.client.get("/api/investigations").json()
    assert summary["result"]["status"] == "cancelled"


def test_stopping_the_server_also_stops_the_job_and_open_streams(
    server: Dashboard, engine: Engine, tmp_path: Path
) -> None:
    server.start(make_repo(tmp_path / "repo", REPO), "python a.py")
    server.wait(lambda job: job["state"] == "running")
    stream = server.messages()
    assert next(stream)[0] == "job"
    server.stop()
    assert engine.cleaned == 1
    assert [name for name, _, _ in stream if name != "job"] == []


@pytest.mark.parametrize(
    "error", [UserError("Docker is not running. token=abcdefgh12345678"), RuntimeError("odd")]
)
def test_a_job_that_can_not_start_says_why(
    server: Dashboard, engine: Engine, tmp_path: Path, error: Exception
) -> None:
    engine.error = error
    server.start(make_repo(tmp_path / "repo", REPO), "python a.py")
    job = server.wait(lambda job: job["state"] == "failed")
    assert str(error).split(" token")[0] in job["message"] and "abcdefgh" not in job["message"]
    assert not job["active"]


# --- The stream ---


def test_a_reconnect_misses_nothing_and_repeats_nothing(server: Dashboard, database: Path) -> None:
    save(database, ONE, *[("note", {"n": n}) for n in range(20)], outcome="")
    numbers = []
    for name, number, data in server.messages(ONE):
        if name == "record":
            assert number == str(data["seq"])
            numbers.append(data["seq"])
        if len(numbers) == 9:
            break  # the connection is lost
    with EventStore(database) as store:  # another process goes on
        store.append(ONE, "finished", {"conclusion": {"outcome": "reproduced", "reason": "."}})
    # The browser asks for the old address again, and says in a header what it saw last.
    for name, _, data in server.messages(ONE, after=0, headers={"Last-Event-ID": "9"}):
        if name == "record":
            numbers.append(data["seq"])
        if name == "complete":
            break
    assert numbers == list(range(1, 24))
    # Reconnecting after the last event still says that it is complete.
    assert (
        next(m for m in server.messages(ONE, headers={"Last-Event-ID": "23"}) if m[0] != "job")[0]
        == "complete"
    )


def test_events_that_are_saved_later_arrive(server: Dashboard, database: Path) -> None:
    save(database, ONE, outcome="")
    stream = (data for name, _, data in server.messages(ONE) if name == "record")
    assert [next(stream)["seq"] for _ in range(2)] == [1, 2]
    with EventStore(database) as store:
        store.append(ONE, "run_started", {"run": 1, "container": "newcomer-1"})
    late = next(stream)
    assert (late["seq"], late["type"], late["text"]) == (3, "run_started", "run 1: newcomer-1")


# --- What is shown ---


def test_the_engines_note_about_verified_does_not_make_others_look_verified(
    server: Dashboard, database: Path
) -> None:
    for name, verdict in ((ONE, "verified"), (TWO, RESOLVED)):
        events = repair_events(verdict)
        events[-1][1]["result"]["limits"] = list(ALWAYS)
        save(database, name, *events)
        detail = server.client.get(f"/api/investigations/{name}").json()
        shown = detail["investigation"]["repairs"][0]["result"]["limits"]
        assert len(shown) == len(ALWAYS)
        assert any(one.startswith("Verified means") for one in shown) == (verdict == "verified")
        assert any("doesn't prove that the patch is right" in one for one in shown)


@pytest.mark.parametrize(
    ("verdict", "status"),
    [
        ("verified", "verified"),
        ("verified_without_regression_tests", "target_resolved"),
        ("rejected", "rejected"),
        ("inconclusive", "inconclusive"),
        ("error", "error"),
    ],
)
def test_a_repair_is_verified_only_if_the_verifier_says_so(
    server: Dashboard, database: Path, verdict: str, status: str
) -> None:
    save(database, ONE, *repair_events(verdict))
    detail = server.client.get(f"/api/investigations/{ONE}").json()
    assert detail["summary"]["result"]["status"] == status
    assert detail["accepted_repair"] == ("fix1" if status in ("verified", "target_resolved") else None)
    if status != "verified":
        assert "Repair verified" not in json.dumps(detail["summary"]["result"])


def _ended(outcome: str, *extra: tuple[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    ended = {"outcome": outcome, "reason": "So it is.", "candidate_id": "", "attempts": 1}
    diagnosis = {"outcome": "intervention_validated", "reason": "exp1", "claim": None}
    return [
        ("diagnosis_recorded", {"diagnosis": diagnosis, "usage": {}}),
        *extra,
        ("repair_ended", {"repair_outcome": ended, "usage": {}}),
    ]


@pytest.mark.parametrize(
    ("events", "outcome", "status"),
    [
        ([], "blocked", "blocked"),
        ([], "different_failure", "not_reproduced"),
        ([], "setup_failed", "setup_failed"),
        ([], "timed_out", "inconclusive"),
        ([], "", "unfinished"),
        (_ended("not_started"), "reproduced", "cause_found"),
        (_ended("budget_exhausted", *repair_events("rejected")), "reproduced", "budget_exhausted"),
        (_ended("not_repaired", *repair_events("rejected")), "reproduced", "rejected"),
        (_ended("not_repaired"), "reproduced", "inconclusive"),
        # A contradiction: the record says verified, but the verifier has no such result.
        (_ended("verified"), "reproduced", "inconclusive"),
        (_ended("target_resolved", *repair_events(RESOLVED)), "reproduced", "target_resolved"),
        (_ended("cancelled", *repair_events("rejected")), "cancelled", "cancelled"),
    ],
)  # fmt: skip
def test_every_ending_has_its_own_status(
    server: Dashboard, database: Path, events: list[Any], outcome: str, status: str
) -> None:
    save(database, ONE, *events, outcome=outcome)
    (summary,) = server.client.get("/api/investigations").json()
    assert summary["result"]["status"] == status
    assert summary["result"]["headline"]


def test_a_broken_record_does_not_hide_the_others(server: Dashboard, database: Path) -> None:
    save(database, ONE)
    save(database, TWO, ("runs_compared", {"comparison": {"result": "nonsense"}}))
    found = server.client.get("/api/investigations").json()
    assert [(one["id"], one["result"]["status"]) for one in found] == [
        (TWO, "unreadable"),
        (ONE, "reproduced"),
    ]


def test_records_of_older_versions_are_shown_and_never_as_verified(server: Dashboard, database: Path) -> None:
    """The first agent had no name, and what is now target_resolved was saved as repair_verified."""
    reply = {"turn": 1, "text": "", "calls": [], "input_tokens": 5, "output_tokens": 2, "seconds": 1.5}
    hypothesis = {"id": "H1", "statement": "x is 1", "category": "application"}
    update = {"hypothesis": "H1", "status": "repair_verified", "reason": "fix1 met the contract."}
    events: list[tuple[str, dict[str, Any]]] = [
        ("model_replied", reply),
        ("hypothesis_proposed", {"hypothesis": hypothesis}),
    ]
    events += [*repair_events(RESOLVED), ("hypothesis_status_updated", update)]
    save(database, ONE, *events)
    detail = server.client.get(f"/api/investigations/{ONE}").json()
    assert detail["investigation"]["hypotheses"][0]["status"] == "target_resolved"
    assert detail["summary"]["result"]["status"] == "target_resolved" and detail["summary"]["tokens"] == 7


def judged_by(verdict: str, level: str) -> list[tuple[str, dict[str, Any]]]:
    """A repair whose tests were compared at this level."""
    events = repair_events(verdict)
    run = {"command": "python -m unittest", "execution_id": "x", "exit_code": 0, "level": level}
    suite = {"command": run["command"], "before": run, "after": run, "result": "kept", "reason": "Same."}
    events[-1][1]["result"]["suites"] = [suite]
    return events


@pytest.mark.parametrize(("level", "older"), [("tests", False), ("counts", True), ("exit_code", True)])
def test_a_record_that_an_older_rule_verified_says_so(
    server: Dashboard, database: Path, level: str, older: bool
) -> None:
    save(database, ONE, *judged_by("verified", level))
    save_patch(database)
    (summary,) = server.client.get("/api/investigations").json()
    detail = server.client.get(f"/api/investigations/{ONE}").json()
    assert summary["result"] == detail["summary"]["result"]
    assert summary["result"]["status"] == "verified", "saved records are not judged again"
    assert ("older rule" in summary["result"]["note"]) == older
    download = server.client.get(f"/api/investigations/{ONE}/repairs/fix1/patch/download")
    assert download.status_code == (409 if older else 200)


def test_retries_of_the_model_are_in_the_log_and_counted(server: Dashboard, database: Path) -> None:
    who = {"agent": "Repairer", "turn": 1}
    why = "The model server answered 503: busy, token=abcdefgh12345678"
    retry = {**who, "retry": 1, "most": 2, "reason": why, "status": 503, "wait_seconds": 2.0}
    failed = {**who, "reason": why, "transient": True, "attempts": 3}
    save(
        database, ONE, ("model_requested", {**who, "message": "x"}), ("model_retried", retry),
        ("model_retried", {**retry, "retry": 2}), ("model_failed", failed),
    )  # fmt: skip
    lines = []
    for kind, _, data in server.messages(ONE):
        if kind == "complete":
            break
        if kind == "record" and data["type"].startswith("model_"):
            lines.append((data["type"], data["text"]))
    assert [kind for kind, _ in lines] == [
        "model_requested",
        "model_retried",
        "model_retried",
        "model_failed",
    ]
    assert "retry 1 of 2" in lines[1][1] and "retry 2 of 2" in lines[2][1] and "503" in lines[1][1]
    assert "after 3 attempts" in lines[3][1] and "abcdefgh" not in str(lines)
    (agent,) = server.client.get(f"/api/investigations/{ONE}").json()["agents"]
    assert (agent["agent"], agent["retries"], agent["turns"]) == ("Repairer", 2, 0)


def test_stages_and_containers_come_from_the_events(database: Path) -> None:
    save(
        database, ONE,
        ("run_started", {"run": 1, "container": "newcomer-1"}),
        ("command_started", {"run": 1, "execution_id": "run1-target", "command": "x"}),
        ("run_finished", {"run": 1, "status": "failed", "detail": ""}),
        ("agent_started", {"model": {"model": "m"}}),
        ("experiment_started", {"experiment": "exp1", "container": "newcomer-2"}),
        ("command_started", {"experiment": "exp1", "execution_id": "exp1-target", "command": "y"}),
        outcome="",
    )  # fmt: skip
    with EventStore(database) as store:
        events = store.events(ONE)
    assert [(s.label, s.ended_at is None) for s in sandboxes(events)] == [("Run 1", False), ("exp1", True)]
    assert [one.execution_id for one in running_commands(events)] == ["exp1-target"]
    states = [stage.state for stage in stages(events, "repair", running=True)]
    assert states == ["done", "active", "waiting", "waiting"]
    assert [s.state for s in stages(events, "diagnose", running=False)][2:] == ["not_requested"] * 2


@pytest.mark.parametrize(
    ("saved", "shown", "repair"),
    [
        ("repair", "repair", "not_reached"),
        (None, "reproduce", "not_requested"),
        ("odd", "reproduce", "not_requested"),
    ],
)
def test_the_mode_is_what_was_asked_for_if_it_was_saved(
    server: Dashboard, database: Path, saved: str | None, shown: str, repair: str
) -> None:
    save(database, ONE, outcome="not_reproduced", **({"mode": saved} if saved else {}))
    detail = server.client.get(f"/api/investigations/{ONE}").json()
    assert detail["summary"]["mode"] == shown
    assert [stage["state"] for stage in detail["stages"] if stage["name"] == "repair"] == [repair]


def test_numbers_that_are_too_large_are_refused(server: Dashboard, database: Path) -> None:
    save(database, ONE)
    for path in (
        f"investigations/{ONE}/events/{10**30}",
        f"investigations/{ONE}/events/0",
        f"stream?after={10**30}",
    ):
        assert server.client.get(f"/api/{path}").status_code == 422
    huge = {"first_line": 10**30}
    assert server.client.get(f"/api/investigations/{ONE}/outputs/x", params=huge).status_code == 404


def test_an_investigation_without_an_end_is_not_called_running() -> None:
    found = Investigation.model_validate(
        {"id": ONE, "created_at": "2026-01-01T00:00:00Z", "repo": "demo", "snapshot_sha256": "s"}
    )
    assert result_of(found).status == "unfinished"


def test_outputs_and_events_are_read_only_from_the_database(server: Dashboard, database: Path) -> None:
    save(database, ONE)
    with EventStore(database) as store:
        store.save_output(ONE, "run1-target", "\n".join(f"line {n}" for n in range(1, 2501)) + "\n")
    url = f"/api/investigations/{ONE}/outputs"
    end = server.client.get(f"{url}/run1-target").json()
    assert (end["first_line"], end["total_lines"], end["lines"][-1]) == (1501, 2500, "line 2500")
    start = server.client.get(f"{url}/run1-target", params={"first_line": 1}).json()
    assert start["lines"][0] == "line 1" and len(start["lines"]) == 1000
    for name in ("run2-target", "..%2F..%2Fetc%2Fpasswd", "' OR 1=1 --"):
        assert server.client.get(f"{url}/{name}").status_code == 404
    assert server.client.get(f"/api/investigations/{ONE}/events/1").json()["type"] == "investigation_started"
    assert server.client.get(f"/api/investigations/{ONE}/events/99").status_code == 404
    assert server.client.get("/api/investigations/inv-none").status_code == 404


# --- Patches ---


def patch_url(candidate: str = "fix1") -> str:
    return f"/api/investigations/{ONE}/repairs/{candidate}/patch"


def test_a_verified_patch_is_downloaded_byte_for_byte(server: Dashboard, database: Path) -> None:
    save(database, ONE, *repair_events("verified"))
    save_patch(database)
    answer = server.client.get(f"{patch_url()}/download")
    assert answer.content == PATCH
    assert answer.headers["content-disposition"] == f'attachment; filename="{ONE}-fix1.patch"'
    assert server.client.get(patch_url()).json()["needs_acknowledgement"] is False


def test_a_patch_that_is_not_verified_must_be_acknowledged(server: Dashboard, database: Path) -> None:
    save(database, ONE, *repair_events("verified_without_regression_tests"))
    save_patch(database)
    assert server.client.get(f"{patch_url()}/download").status_code == 409
    answer = server.client.get(f"{patch_url()}/download", params={"acknowledged": "true"})
    assert answer.content == PATCH


def test_a_rejected_patch_can_be_read_but_not_downloaded(server: Dashboard, database: Path) -> None:
    save(database, ONE, *repair_events("rejected"))
    save_patch(database)
    assert "+x = 2" in server.client.get(patch_url()).json()["text"]
    answer = server.client.get(f"{patch_url()}/download", params={"acknowledged": "true"})
    assert answer.status_code == 403


def test_a_secret_in_a_patch_is_hidden_on_the_page(server: Dashboard, database: Path) -> None:
    content = PATCH + b"+api_key = 'sk-abcdefghijklmnop1234'\n"
    save(database, ONE, *repair_events("verified", content, seems_secret=True))
    save_patch(database, content)
    shown = server.client.get(patch_url()).json()
    assert "sk-abc" not in shown["text"] and shown["altered"] and shown["needs_acknowledgement"]
    assert server.client.get(f"{patch_url()}/download").status_code == 409


@pytest.mark.parametrize("how", ["changed", "link", "gone", "elsewhere"])
def test_only_the_file_that_was_verified_is_handed_out(database: Path, how: str) -> None:
    secret = database.parent / "secret"
    secret.write_bytes(PATCH)
    other: dict[str, Any] = {"file": "../secret"} if how == "elsewhere" else {}
    save(database, ONE, *repair_events("verified", **other))
    file = save_patch(database)
    if how == "changed":
        file.write_bytes(PATCH + b"more")
    elif how != "elsewhere":
        file.unlink()
    if how == "link":
        file.symlink_to(secret)
    with dashboard(database) as server:
        for url in (patch_url(), f"{patch_url()}/download"):
            answer = server.client.get(url)
            assert answer.status_code == 422 and "+x = 2" not in answer.text
        assert server.client.get(patch_url("..%2Fsecret")).status_code == 404


# --- The computer ---


def test_ollama_models_are_listed_without_newcomers_copies_and_cloud_models() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "1.2"})
        if request.url.path == "/api/tags":
            names = [
                "good:9b",
                "chat:1b",
                "newcomer-good-9b-32768:latest",
                "big:cloud",
                "big:31b-cloud",
                "hidden:1b",
            ]
            models = [{"name": name, "size": 5} for name in names]
            models.append({"name": "listed:1b", "size": 5, "remote_host": "https://ollama.com:443"})
            return httpx2.Response(200, json={"models": models})
        name = json.loads(request.content)["model"]
        if name == "hidden:1b":  # only the details tell
            return httpx2.Response(200, json={"capabilities": ["tools"], "remote_model": "hidden"})
        return httpx2.Response(200, json={"capabilities": ["tools"] if name == "good:9b" else []})

    found = asyncio.run(check_ollama("http://127.0.0.1:11434/v1", httpx2.MockTransport(answer)))
    assert found.available and found.version == "1.2"
    assert [(model.name, model.tools) for model in found.models] == [("good:9b", True), ("chat:1b", False)]
    assert found.cloud_models == 4


def test_a_server_that_is_not_ollama_is_a_problem_and_not_a_crash() -> None:
    odd = httpx2.MockTransport(lambda _: httpx2.Response(200, text="hello"))
    found = asyncio.run(check_ollama("http://127.0.0.1:1/v1", odd))
    assert not found.available and found.problem


# --- The command ---


def test_the_command_prints_a_link_that_works_and_stops(tmp_path: Path) -> None:
    run = Cli("serve", "--no-open", "--port", "0", "--database", tmp_path / "db")
    found = run.until(r"Dashboard: (http://127\.0\.0\.1:\d+)/#key=(\S+)")
    with httpx2.Client(trust_env=False, headers={"Authorization": f"Bearer {found[2]}"}) as client:
        assert client.get(f"{found[1]}/api/investigations").json() == []
    run.signal_group(signal.SIGINT)
    assert run.finish(20).code == 130
