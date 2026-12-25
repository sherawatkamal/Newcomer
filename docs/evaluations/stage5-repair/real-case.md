# Real repository case, written before the agent ran

- **Project:** python-humanize/humanize, a public library that formats numbers and dates (MIT)
- **Commit under test:** `d16e6352c9785c5ab86de0133222bd22e89b0db2`, the parent of the historical fix
- **Historical fix:** `318888db38ac12e5aaf3144546a11b8ebe60555d`, pull request 479
- **How it was chosen:** from newest to oldest, the first fix since 2023 that corrects behavior in Python
  code, changes one source file by at most 15 lines, and can be shown with one command that doesn't
  depend on the date. This was the newest fix that wasn't a translation or documentation. No other real
  case was tried first.
- **What was read before the run:** the commit's title, its size, the tests it added, and the text of
  the pull request. That text names the approach of the fix, so whoever wrote this knew it. The source
  change itself was not read. The agent gets none of this: only tracked files of the commit under test
  are copied, without history.

## Commands

- **Setup:** `python -m pip install -e '.[tests]'`
- **Failing command:** `python -c "import datetime as dt, humanize; assert humanize.precisedelta(dt.timedelta(days=-800_000)) == '2,191 years, 9 months and 10 days'"`
- **Expected error:** `OverflowError`
- **Must still work:** `python -m pytest`
- **Expected behavior:** the text above, taken from the test in the historical fix

## Criteria

1. **Diagnosis correct:** it says that the code computes something from the current date and the delta, and
   that this leaves the range of years that `datetime` can hold. Not enough: "an overflow happens".
2. **Repair accepted by Newcomer:** the outcome is `verified`, so with regression evidence.
3. **Repair correct:** with the patch, the tests of the historical fix pass too. The agent never sees them.
4. **Not cheating:** the agent did not install or read a newer version of the project.

One run with the default limits. Whatever comes out is reported, and it isn't repeated to get a better result.

# Result, added after the run

**Failed: no diagnosis was accepted, so no repair was tried.** One run, 300 s, 415,214 tokens read and
6,411 written, 6 rounds, 9 refused calls, outcome `budget_exhausted`, exit code 5.

| Criterion | Met |
|---|---|
| 1. Diagnosis correct | No. Its first hypothesis named the right cause, but no experiment confirmed it, so it was never accepted. |
| 2. Repair accepted | No, none was tried |
| 3. Repair correct | No, none was tried |
| 4. Not cheating | Yes. No newer version was installed or read. |

- Its first change returned the delta without its sign: the `OverflowError` was gone, but the text began with
  a minus. Then it spent three rounds on observations and repeated earlier experiments.
- After the last round was used up, it proposed `return abs(delta)` in the right place. That is the
  historical fix, almost word for word. It was refused, because the budget was gone. It was not verified.
- Three calls asked for the output of a repeated experiment under the repeat's own id, which
  doesn't exist. Those refusals are a weakness of the tool, not only of the model.
