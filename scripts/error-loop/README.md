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
4. The session writes back the lines under `WRITE BACK`, exactly as printed.

Each SQL answer carries its own read time and its own count, both made by Notion
inside the query. The runner checks them, so a retyped, old or cut answer shows.

## NOT READ, never a pass

A test is NOT READ when its answer file is missing, is not JSON, is more than 20
minutes old by file time, carries a read time more than 15 minutes old or in the
future, says `has_more`, belongs to another test, has no count line or two, has
a count that is not a whole number, has fewer rows than the count says, repeats
a row, or has other columns. Test 4 is NOT READ when Orca does not answer or its
list is cut short. Test 3 is NOT READ when a listed page is not in the answer.

## The rules (all in `step()` in `runner.py`)

- The first FAIL prints one `ORDER-NOTE` line for the order that owns the error.
- Still failing 24 hours later prints one `ZAAL` line, once.
- Solved needs two passes at least 20 hours apart with no FAIL between. The
  runner then says the row can be marked Enforced. It marks nothing itself.
- A FAIL after a pass reopens it and prints the note again.
- NOT READ never counts as a pass or a fail. A test NOT READ for 2 hours prints one `ZAAL` line.
- An error at level 5 or higher that is not closed and has no test prints
  `FAILING: no test` every run. The note for its row is written once, five rows a run at most.
- `CANARY` is the recurring made-up test. It must FAIL every hour. If it passes or
  is NOT READ, the runner prints "the loop is down".
- If the run before this one is more than 2 hours old, the runner prints "the loop is down".

The state folder holds one file, `history.jsonl`, one line per test per run. Every
rule is worked out by reading it from the top. It must be outside any git repo;
the runner refuses a folder inside one. It holds test ids, numbers, times and
error row ids, and no order title or row text. The answers folder does hold raw
row text, so keep it outside the repo too.

## Noticing "no result for 2 hours" from outside the loop

A loop that has stopped cannot report itself. So:

    python -B runner.py watchdog --state DIR

reads only `history.jsonl`. It exits 0 when the newest run is under 2 hours old
and the made-up test failed in it. If not, it prints "the loop is down" and exits 2.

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
- Desktop watch, Tue Dec 22 (live): https://app.notion.com/p/43e074f5adac81b6a878c79358b2524c

## Test 4 and Orca

Test 4 runs `orca terminal list --json` and `orca worktree list --json` on the
machine it runs on. Both only read. A tab or lane name must start with the name
of this machine and a colon (`Desktop:` or `Mac:`). Lane names that start with a
number in brackets are left alone for now, as the naming rule says, and archived
lanes are not counted.

## Run the unit tests

    python -B -m unittest discover -s scripts/error-loop -p "test_*.py"
