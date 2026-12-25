# Addendum: does the listmonk-mcp patch fit all versions of `mcp`?

Added on 2026-12-25, after the evaluation. The patch, the results and the grades of stage 5.1 are
unchanged. No model was used.

The project allows `mcp>=1.2.0`. The patch replaces `FastMCP` with `MCPServer` and leaves that line alone. The
patched project was installed in a container (Python 3.14.11), and then its command and tests ran with other versions:

| Version of `mcp` | `listmonk-mcp --help` | Tests |
|---|---|---|
| 2.4.1, which a new installation gets | starts | 6 passed |
| 1.30.0, the newest version 1 | **fails:** `cannot import name 'MCPServer' from 'mcp.server'` | can't start |
| 1.2.0, the lowest allowed | fails: its dependencies don't fit Python 3.14 | can't start |

- **The concern is confirmed.** The patch repairs new installations and breaks every existing one that
  still has version 1, for example from a lock file. The third row says nothing about the patch,
  because the original code was not tried there.
- **A complete patch** would also need `mcp>=2` in `pyproject.toml` and a new lock file. The project itself chose
  the other way and stayed on version 1.
- **The grade "right"** followed the rule that was fixed before the runs, which didn't ask about older versions. Read it as "right
  for version 2".
- **What Newcomer does now:** it still tests only the versions that get installed. Every report of a repair now states
  that other versions the project allows may behave differently.
