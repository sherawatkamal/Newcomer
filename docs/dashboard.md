# The dashboard

`newcomer serve` opens a local web application to start, watch and read investigations. It uses the
same engine, limits and database as `newcomer investigate`, so investigations from both appear together.

## Use it

Install Newcomer with the dashboard from [PyPI](https://pypi.org/project/newcomer/), in a virtual environment with
Python 3.11 or newer, on macOS or Linux:

```
pip install 'newcomer[web]==0.1.0a0'
newcomer serve
```

The package contains the built pages, so it needs no Node.js, npm or uv. Investigations also need Git and Docker, and
the modes Diagnose and Repair, which are experimental, need [Ollama](https://ollama.com) with a model. `newcomer doctor`
checks all of this. To run the dashboard from the source, see [Develop](#develop).

`pip install 'newcomer==0.1.0a0'` installs only the command line, without the dashboard.

The browser opens by itself. The printed link gives access until the server stops. Ctrl+C stops a running
investigation, removes its containers, and then ends the server.

| Option | Meaning |
|---|---|
| `--port N` | Default 8765. `0` takes any free port |
| `--database FILE` | Default `~/.newcomer/investigations.db` |
| `--base-url URL` | The model server. Only one on this computer is accepted |
| `--no-open` | Only print the link |

There is no option to listen on another address.

## How it works

```
browser ── /api, server-sent events ── FastAPI (src/newcomer/web) ── reproduce() ── Docker, Ollama
                                             └── reads ── SQLite events ── written by ──┘
```

- `jobs.py` runs one investigation at a time, and calls `reproduce()` as the command line does. Both hold the lock of
  `investigate/running.py` meanwhile: a file next to the database, which the system releases even after `kill -9`.
- `views.py` decides every status from the saved records. The browser only shows it.
- `stream.py` sends the saved events in order. The number of an event is its SSE id, so a browser that
  reconnects gets exactly what it missed. It also shows investigations that the command line runs.
- `security.py` decides which requests are answered.

| Address | |
|---|---|
| `GET /api/investigations` | Summaries, newest first |
| `POST /api/investigations` | Starts one. 409 if one is running |
| `GET /api/investigations/{id}` | Everything about one |
| `GET /api/investigations/{id}/events/{seq}` | One event with all its data |
| `GET /api/investigations/{id}/outputs/{execution}` | A saved output, at most 1000 lines at a time |
| `GET /api/investigations/{id}/repairs/{repair}/patch` | A patch, to read |
| `GET /api/investigations/{id}/repairs/{repair}/patch/download` | The exact file, only if the verifier accepted it |
| `POST /api/jobs/{id}/cancel` | Cancels, and removes the containers |
| `GET /api/stream?investigation={id}&after={seq}` | Server-sent events: `job`, `record`, `complete` |
| `POST /api/repositories/check` | What is found in a repository |
| `GET /api/diagnostics` | Docker, Git, Ollama and versions |

## Results

| Status | Meaning |
|---|---|
| Verified | The verifier's verdict is `verified`: the failure is gone, and every test that passed before still passes, compared by name |
| Target resolved | The failing command passes, but it wasn't shown test by test that nothing else broke. **Not verified** |
| Rejected, Inconclusive, Blocked, Budget exhausted | As the engine recorded it |
| Not finished | No result was saved. It runs in another Newcomer, or was killed |

Only pytest, `node --test` and Mocha name every test. With `unittest`, or a command that has only an exit code, the best
result is *Target resolved*. The regression results show what was compared.

Records are never judged again. One that an older version verified by numbers or an exit code stays *Verified*, is marked
"By an older rule", and its patch must be confirmed like an unverified one.

If a record says that a repair was verified but has no such verdict of the verifier, the dashboard shows
*Inconclusive*.

## Security

- It listens on `127.0.0.1` only. Each start makes a new random key, and the API refuses every request without
  it. Only the pages themselves, which hold no data, load without it.
- The key is not a cookie, because browsers send cookies to every port of a host, and so to any other local web
  server. It is in the part of the link after `#`, which browsers send to no server. The page removes it from
  the address, keeps it in storage that belongs to the dashboard's own port, and sends it in a header.
- The `Host` header must be the dashboard's own, against DNS rebinding. A change needs the dashboard's own
  `Origin`. There is no CORS.
- The pages may load nothing from other servers. FastAPI's telemetry is switched off.
- Models that Ollama says run in its cloud are not offered, and the engine refuses them too. Newcomer can't check what
  the model server does with what it gets.
- Commands from the browser run only in containers. The model server can't be chosen in the browser.
- A repository must be the root of a Git repository, with the same checks as on the command line. No
  contents of its files are sent to the browser before an investigation reads them.
- Patches are found by their record, never by a name from the browser, and must still have the recorded hash.
  A patch that isn't verified, or may contain a secret, must be confirmed first. No patch is ever applied.

These protections are not complete:

- A program that runs as you can read the same files and the link.
- The page's own scripts can read the key. The pages may run only scripts that come with Newcomer.
- The browser may keep the link in its history. The key in it is useless once the server has stopped.
- Browsers can't tell apart two servers that used the same port at different times. If a server that you don't
  trust ran on this port before, use another `--port`.
- On some systems the link is briefly visible to other users of the computer while the browser opens. Use
  `--no-open` there.

## Limits

- One investigation at a time for each database, counting both the dashboard and `newcomer investigate`. A second
  one is refused. `newcomer <path>`, which tests a README, isn't counted, nor is a run with another `--database`.
- The output of a command appears when the command ends, because the engine saves it then.
- Investigations from before the mode was saved show how far they got as their mode.
- The key ends with the server, so an old tab needs the new link after a restart.
- The start and end of a container are the times of its events, not of Docker.

## Develop

Running the dashboard from the source needs [uv](https://docs.astral.sh/uv/), and Node.js 22.18 or newer with npm, because the
pages must be built first. The installed package needs neither.

```
uv sync
cd dashboard && npm ci

# With live reload, in two terminals:
uv run newcomer serve --no-open       # prints http://127.0.0.1:8765/#key=...
npm run dev                           # then open the same link with port 5173

# As it is installed:
npm run build                         # writes src/newcomer/web/static
uv run newcomer serve
uv build                              # the wheel contains the built pages
```

`uv build` doesn't build the pages, and refuses to build a package without them (`hatch_build.py`). It can't tell
whether they are up to date, so for a release always run `npm ci && npm run build` first. An installed package needs
no Node.

```
uv run pytest tests/unit/test_web.py            # the server, without Docker
uv run pytest tests/docker/test_dashboard.py    # real containers, fake model
cd dashboard && npm run lint && npm test && npm run build
```
