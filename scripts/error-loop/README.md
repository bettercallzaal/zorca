# The hourly test loop for errors (ORD-2234)

An error in the Agentic Error Log is not fixed until a test says so. This folder
is the smallest version of that: five tests and one made-up test, run once an
hour, each ending as PASS, FAIL or NOT READ with the time and the number.

| File | What it is |
|---|---|
| `tests.json` | The tests: id, the error rows each belongs to, the order that owns it, the plain question, the query, the pass rule |
| `runner.py` | Does all the counting and judging. No model, no network, no key |
| `HOURLY-CHECK.txt` | The exact text to add to the hourly check |
| `test_runner.py` | Unit tests, every row made up |

## How data gets in

This PC has no Notion token and the script never asks for one. The hourly check
is a Claude session with the Notion connector. It does four things and decides
nothing:

1. `python -B runner.py queries` prints the fixed read-only calls.
2. The session makes each call and saves the raw answer as a file.
3. `python -B runner.py run --answers DIR --state DIR` reads the files and prints the results.
   The first run ever adds `--first-run`. With no history and no `--first-run` it
   prints `CANNOT RUN`, so a lost history is never taken for a first run.
4. The session writes back the lines under `WRITE BACK`, exactly as printed.

Each SQL answer carries its own read time and its own count, both made by Notion
inside the query. The runner checks them, so a retyped, old or cut answer shows.

## NOT READ, never a pass

A test is NOT READ when its answer file is missing, is not JSON, is more than 20
minutes old by file time, carries a read time more than 15 minutes old or in the
future, says `has_more`, belongs to another test, has no count line or two, has
a count that is not a whole number, has fewer rows than the count says, repeats
a row, or has other columns. Test 4 is NOT READ when Orca does not answer or its
list is cut short, is empty, holds an odd item or shows no live lane. Test 3 is NOT READ when a listed page is not in the answer.

## The rules (in `step()` and `run()` in `runner.py`)

- A FAIL prints one `ORDER-NOTE` line for the order that owns the error. An order
  gets at most one note a day; a note that is held is printed when the day is
  over, if the test still fails. The note does not tick Urgent.
- Still failing 24 hours later is told to Zaal once. A run prints at most one
  `ZAAL` line, and it lists every test still failing after 24 hours.
- Solved needs passes 24 hours apart with no FAIL between and a pass read in most
  of the hours between. The runner says the row can be marked Enforced only when
  every test that lists that row is solved and was read as a pass on that same
  run. If one is not solved, or could not be read on that run, it says so and
  names it, and the word Enforced is not printed. It marks nothing itself.
- The message to the lead holds only what changed since the run before: a
  verdict, a number, the reason of a NOT READ, a solved test, or the list of
  errors with no test. With no change and no `ZAAL` line the run prints
  `MESSAGE | none` and nothing is sent. The first run sends everything once.
- A FAIL after a pass reopens it and the note is due again.
- NOT READ never counts as a pass or a fail.
- A test marked `number_only` in `tests.json` (test 5 today) reports its number
  and gets no order note and no place in the 24 hour list.
- An error at level 5 or higher that is not closed and has no test prints
  `FAILING: no test` every run. On the first day none is written back: the rows
  are listed for the lead. After that the note for a row is written once, five
  rows a run at most. The query returns 200 rows at most. With more open errors
  than that, the run says the list was cut and how many it read.
- `CANARY` is the recurring made-up test. It must FAIL every hour.
- A failed read of the loop is a run where the made-up test passes or is NOT READ,
  a test is NOT READ, or the run before is more than 2 hours old. Every failed
  read is written to `history.jsonl` as a `down` line and printed as an `INFO`
  line. Zaal is told "the loop is down" in the `ZAAL` line only when the same
  cause is seen on two runs in a row, once for that outage, and at most twice in
  24 hours. A run with no failed read ends the outage. The watchdog below does
  not wait for a second run, but it sees only two things: the age of the newest
  run and the made-up test. A real test that is NOT READ does not make it exit 2;
  the `ZAAL` line tells that one, on the second run in a row.
- A history line that cannot be read, or that is good JSON but names a kind, a
  test or a verdict the script does not know: nothing is called SOLVED on that
  run, every pass clock starts again, and Zaal is told once. So taking a test out
  of `tests.json`, or renaming one, makes its old lines count this way once.
- Two runs cannot overlap: a run holds `run.lock` in the state folder. A lock
  older than 30 minutes was left by a run that died and is taken over.

The state folder holds one file, `history.jsonl`, one line per test per run. Every
rule is worked out by reading it from the top. It must be outside any git repo;
the runner refuses a folder inside one. It holds test ids, numbers, times and
error row ids, and no order title or row text. The answers folder does hold raw
row text, so keep it outside the repo too. Use full paths for both folders:
Windows PowerShell does not expand `~`.

## What each test reads

- Test 1: Urgent orders that are Open for over an hour with no dated line from
  the last hour, or Claimed or Doing with no edit for 24 hours. A dated line is
  a time like `2026-12-24T16:14` or like `11:14 AM ET Thu Dec 24`, also when it
  is the very first thing in the Result. A line the loop wrote itself is not
  counted as somebody being on the order, and a person's line under it in the
  same hour is. Rows marked standing are left out. Marked means one of two
  marks: the Order starts with the word Standing, or the words "standing lane"
  are in the Order or the Result. The letters alone are not a mark, so "standing
  rule", "outstanding" and "understanding" leave the row in the count.
- Test 2: one short SQL read, so the answer is small enough for the hourly
  session to save. A link is `http://` or `https://` with a letter or digit
  right after it. The bare word http, as in "HTTP 200", is not one, and nor is
  `ftp://` or `file://`. A Notion page id written out with its dashes also
  counts. A run of 32 letters and digits with no dashes does not: it can be
  any code, and on 2026-12-24 it was the only link-like thing in the Result of
  6 of 64 Done orders. SQL cannot see a link Notion shows as a mention, or a link
  shown under other words, so an order whose only proof is one of those is
  counted as having no link. The number can therefore be too high. It can also
  be too low in two ways: a web address clears a row whatever it leads to,
  also a file name written like http://NOTES.md, and any dashed id of that
  shape clears it, also one that is not a Notion page. So a pass means every
  Done order holds text shaped like a web address or a dashed page id. It does
  not mean every Done order has proof. The whole Result is not read again in
  rows mode: that answer was 133,161 characters for 33 orders on 2026-12-24,
  too long for the session to save.
- Test 5: only the newest dated line of the Result, taken from its first and
  last line. A number only.

## Noticing "no result for 2 hours" from outside the loop

A loop that has stopped cannot report itself. So:

    python -B runner.py watchdog --state DIR

reads only `history.jsonl`. It exits 0 when the newest run is under 2 hours old
and the made-up test failed in it. If not, or if the newest run is dated in the
future, it prints "the loop is down" and exits 2.

What already runs on the Desktop is the Windows scheduled task `ZAO-Task-Alert`.
Every hour it reads Task Scheduler for every task named `ZAO-*`, and tells Zaal
once when one ends with a non-zero result, and once when it recovers. So one new
scheduled task named `ZAO-Error-Loop-Watchdog` that runs the watchdog line every
hour is enough: no change to `ZAO-Task-Alert`. Adding a scheduled task is a
change to this PC, so it is Zaal's go. This PR adds none.

## The pages test 3 calls live

Test 3 needs a fixed list. These are the pages with "(live)" in the title that a
search finds today. The list is in `tests.json` under `T3`, for Zaal to correct:

- Fleet status (live): https://app.notion.com/p/434074f5adac8160a2a9cf76adf6d0e7
- IMan Desk (live mirror): https://app.notion.com/p/c66074f5adac83da9be0015b84ffa8c8

A dated day page, one with a day such as "Tue Dec 22" in its name, is left out:
it is not meant to change after its day. "Desktop watch, Tue Dec 22 (live)" is
under `left_out` for that reason.

## Test 4 and Orca

Test 4 runs `orca terminal list --json` and `orca worktree list --json` on the
machine it runs on. Both only read. A tab or lane name must start with the name
of this machine as its first word, with or without a colon (`Desktop: lead` and
`Desktop coordinator` both pass). Lane names that start with a number in brackets
are left alone for now, as the naming rule says. Archived lanes are not counted,
and neither are tabs with the name Orca gives its own workers (`worker-task_` and
an id).

## Run the unit tests

    python -B -m unittest discover -s scripts/error-loop -p "test_*.py"
