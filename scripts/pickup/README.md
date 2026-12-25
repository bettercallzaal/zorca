# Orders pickup on the Desktop (ORD-2569, ORD-2234): PROPOSED, test mode only

Nothing here is switched on and no scheduler calls it. `gate.py`, `watch.py`,
`reader.py` and `usage.py` cannot start anything. `launch.py` can start one Orca
worker, and only with `--test-start`; without that flag it is a dry run. The
contract is `orders-pickup.manifest.json`.

| Part | Job |
|---|---|
| `reader.py` | Checks a saved Notion SQL result and writes `snap.json`, or refuses (2) |
| `usage.py` | Writes `usage.json` from the status line records on this PC, or refuses (2) |
| `watch.py` | Runs before the gate. Turns the loop off on a bad fact, else writes the fresh sign |
| `gate.py` | Reads the snapshot and says would wake (0), skip (1), or error or off (2) |
| `launch.py` | Dry run by default. With `--test-start`, starts the one approved order as one Orca worker |

    python -B reader.py --print-query --approved approved.txt
    python -B reader.py --rows rows.json --count count.json --approved approved.txt --switch-file SWITCH --out snap.json
    python -B usage.py --out usage.json
    python -B watch.py --approved approved.txt --state STATE
    python -B gate.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE
    python -B launch.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE
    python -B -m unittest discover -s . -p 'test_*.py'

## The reader

This PC has no Notion token, and the reader never asks for one. The hourly check
is a Claude session with the Notion connector. It runs the two queries that
`--print-query` prints (the rows, and a `COUNT(*)` of the same rows), saves each
raw result to a file, and `reader.py` checks the files. Only the approved orders
are asked for, and only their id, status, agent, machine, urgent flag, created
time, last edited time and link. No title and no row text is read, written or
printed.

The read time comes from the query itself (`strftime(..., 'now')`), not from the
session. The reader refuses, and writes nothing, on a missing column, a read time
that is unreadable, over 15 minutes old or in the future, an unknown status, a
duplicate id, a row that was not asked for, `has_more` not false, or a row count
that differs from the `COUNT(*)`.

The switch: `snap.json` says `"switch": "on"` only when the file given as
`--switch-file` holds the one word `on`. Zaal's phone switch is not wired to
anything yet, so today that file is set by hand.

## The usage number

`usage.py` reads the records the status line already writes in `~/.zao/usage`
(one small file a session). It needs no key and no sign-in file, and opens
nothing else. It takes the highest weekly percent written in the last hour, with
that record's own time. If no session wrote one in the last hour it refuses. Then
a dated number can be given by hand: `--hand hand.json` holding
`{"read_at": "2026-01-01T12:00:00Z", "week_pct": 12}`. A hand number over one
hour old is refused, the same limit the gate applies.

The percent must be a whole number from 0 to 100. A value such as 0.42 or 12.5
is taken as some other unit. In `usage.py` that record is passed over, and a
whole number from another session in the last hour is still used, even a lower
one (0.97 next to 3 gives 3). A hand number or a `usage.json` holding such a
value is refused, by `usage.py` and by the gate. A record that stored a fraction
as exactly 0 or 1 cannot be told from a real 0 or 1 percent.

## The launcher

`launch.py` is a dry run unless `--test-start` is given: it prints the exact
command and the worker's brief and starts nothing. A dry run still holds
`launch.lock` while it runs. One that passes every check records nothing else.
One that is refused adds a line to `launch.jsonl` and lists the gate's wake in
`refused.json`, as any refusal does, so the gate may wake that order again. A
real start needs `--test-start`, `--order ORD-N`, and an approved list holding that one
order and no other. It does at most one start per run. Its checks, its files and
what it does on an unclear answer are in the docstring at the top of the file.

- The order's text never reaches a command. The worker gets the id and the link
  in a brief file and reads the order itself.
- The brief's first step is a check: the page's Order ID is this order and its
  Status is Open. If not, the worker writes the receipt and stops.
- The brief forbids merging, publishing, posting, sending, deleting, restarts,
  settings, money and keys, installing anything, starting or messaging another
  agent or worker, and changing the pickup scripts, the approved list or the
  state folder (except the receipt). It tells the worker to write to no Notion row.
- The brief file is written first. If that fails, nothing is recorded and the
  run is a plain error. Then `run.json` and `started.json` are written, before
  Orca is called. An order in `started.json` is never started again, by this
  launcher, for any reason. If `run.json` cannot be written, Orca is not called
  and the order is taken off the started list again, so it can wake later.
- One answer from Orca takes those two records back: Orca's own command line
  turning down a flag (`Unknown flag ...` with its list of valid flags, a
  non-zero exit, no dispatch id and no request id). Nothing was sent, so nothing
  started, and the order may be tried again. Every other error stays "unknown",
  including one from a request Orca did receive.
- A line goes in `launch.jsonl` before any state file changes. It holds the
  state and the dispatch id, so the id is on file even if the next write fails.
  When Orca's answer is not a clear yes, that line, the notice and the printed
  record also hold what Orca itself printed, so a job number in a shape the
  launcher does not know is not lost. That text is cut to 600 characters, put
  on one line of plain ASCII, and folder paths, links and mail addresses in it
  are masked. `--stop-overdue` does not read it: a person does. Each state write is tried
  six times. If one still fails the launcher writes `OFF` and a notice holding
  the dispatch id, and `--stop-overdue` finds the id in `launch.jsonl`.
- An order whose row was edited after the approved list was last saved is
  refused (the snapshot's `edited` time against the list file's own time, with
  two minutes to spare). Approval is of the row as it stood then. After any
  edit, a person reads the row again and saves the list again. Saving the list
  approves every order on it as it stands at that moment.
- A refusal or an error before those two files are written starts nothing. The
  launcher then lists the gate's wake in `refused.json`, and the gate may wake
  that order again on a later check. One refusal allows one more wake. An order
  in `started.json` never wakes again, whatever `refused.json` says.
- The owner's notice (`notify:owner`) is a line in `NOTICE.txt` in the state
  folder. Nothing sends it. Sending it needs a message tool, which is not here.
- The job limit is three Orca workers on this machine, counted from
  `orca orchestration worker-list`. Every worker counts unless its process has
  exited (`liveness` is `exited` and `outcome` is not `in_progress`). If the
  count cannot be read, no start; that includes a list holding one worker
  without a text `liveness`, or without a text `outcome` while its process is
  not gone. `fixtures/worker-list.sample.json` is a made-up copy of the real
  list's shape.
  The list must say it covers every Run (`scope.source` is `all`). From a
  terminal with a Run bound it counts that Run only, and the launcher refuses.
  So run it from a terminal with no Run bound.
- A real start from the command line needs `--worktree` naming a checkout nobody
  is using, such as `name:pickup-test`. `current` is the caller's own checkout,
  where the worker would switch branches, and is refused with `--test-start`.

## The worker's limits are only words

The limits on the worker are only words in its brief. The worker is an ordinary
Orca worker under the same user account. No sandbox, permission mode or
restricted account is asked for, and none is built here. Nothing stops it from
merging, sending, deleting, or writing the state folder and the approved list;
it is only told not to. The facts the checker judges (`OFF`, `started.json`,
`approved.txt`, the receipt) sit where the worker can change them.

This is acceptable only for a start made by hand with a person watching. It
must be solved before anything schedules this launcher.

The edit check above narrows one gap and does not close it. A row edited after
the snapshot was read, up to 15 minutes before the start, or while the worker is
reading it, is not seen. The worker could also change the list file's time.

## Clearing a start by hand

A start past its time limit with no receipt blocks every later start of every
order. With a dispatch id on record, `--stop-overdue` stops it. With none
(Orca's answer was unreadable, or the launcher was killed mid-start) the
launcher says "a person must look". Then:

1. Look: `orca orchestration worker-list --environment local --terminal-state active`.
   `launch.jsonl` and `NOTICE.txt` in the state folder may hold a dispatch id.
2. If the worker is still there, stop it: `orca orchestration worker-stop --dispatch <id>`.
3. Mark the start: `python -B launch.py --snapshot snap.json --approved approved.txt
   --usage usage.json --state STATE --mark-stopped ORD-N`. It sets `"stopped"`
   and `"stopped_by": "hand"` on that order in `started.json` and adds a line to
   `NOTICE.txt`. It works only on a start that is past its time limit with no
   receipt. It starts nothing. Editing `started.json` by hand to add
   `"stopped": "<UTC time>"` does the same.
4. `OFF` is not removed by any script. Remove it by hand once the cause is known.

The order stays in `started.json` and is never started again.

## One state folder, kept

"Already started once" is remembered only in the state folder. Use one fixed
folder outside the repo and keep it. A second state folder forgets every earlier
start, so the same order can be started again from it.

`snap.json`: `{"read_at": "2026-01-01T12:00:00Z", "switch": "on", "orders": [{"id": "ORD-1",
"status": "Open", "agent": "Desktop coordinator", "machine": "Desktop", "urgent": false,
"created": "2026-01-01T09:00:00Z", "edited": "2026-01-01T09:30:00Z",
"url": "https://app.notion.com/p/<32 hex>"}]}`

`usage.json`: `{"read_at": "...", "week_pct": 12}`. `approved.txt`: one `ORD-N` a line.

## Not built, and not proven

- No real worker has been started by `launch.py`. Every test uses a fake `orca`.
  The flags the launcher sends (`--environment`, `--spec-file`, `--worktree`,
  `--agent`, `--task-title`, `--json`) are all listed by
  `orca orchestration worker-start --help` on this PC, and the unknown-flag
  error was copied from the real command line (a call with no spec, which
  starts nothing). The shape of a real successful answer is still assumed:
  `ok: true` and a `dispatchId`. Anything else is kept as "unknown" and turns
  the loop off. Whether `worker-start` returns at once is not known either; a
  wait over 300 seconds is kept as "unknown".
- CI runs these tests on every push (the `pickup gate tests` step of the
  `python compiles` job, Linux, Python 3.12). They were also run by hand on
  Windows, the only machine this is meant for.
- A start from a scheduled job outside Orca is untested.
- The hourly session that runs the two queries and saves the results is not
  written. Nothing schedules any of this.
- The phone switch has no source. The switch file is set by hand.
- The usage records hold whatever the status line saw. Which account a percent
  belongs to is not checked.
- A launcher that is killed before it writes `started.json` lists no refusal,
  so that order does not wake again by itself. A person clears it from
  `gate.json`. The same holds when `refused.json` or `started.json` cannot be read.

## Limits

- One gate runs at a time, by `gate.lock` in the state folder. A run that is
  killed leaves the lock, and every later run exits 2 until it is removed.
  After ten minutes `watch.py` turns the loop off and says why.
- One launcher runs at a time, by `launch.lock`. A launcher that is killed
  leaves the lock, and every later launcher exits 2 until it is removed by
  hand. After fifteen minutes `watch.py` turns the loop off and says why.
- The approved list is only safe if the run cannot write it. The gate never
  writes it, but a run under the same user account could. Set file permissions
  before anything is launched.
- `watch.py` keeps its own list of orders that woke (`woken.json`, with the
  times in `woken_at.json`), so a gate that forgets what it woke is caught. It
  accepts a second wake only when the first is in `refused.json` and no start
  came before the second.
- A change is a new order, one that has become urgent, or one whose last wake
  the launcher refused before any start. Editing an order's text, or reopening
  one that already woke, does not wake again.
- A receipt counts only when its `at` field and the file's own time are both
  before the deadline.
- `watch.py` cannot see a run that finishes on time with poor work. That work
  goes to review as normal.
- A run past its deadline is counted by `watch.py`. `launch.py` then refuses every
  later start and prints the one `worker-stop` command; it runs it only with
  `--stop-overdue`. With no dispatch id, see "Clearing a start by hand". This check comes before the OFF check, so it still works
  after an unclear start turned the loop off. It never starts anything.
- The launcher asks for 15 GB free on C and on D. The gate's own floor on C is
  25 GB, so 25 is what holds on C.
