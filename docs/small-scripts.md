# Small scripts we already have (ORD-2590, step 2)

A small script does one thing, needs no AI, and any job can call it. This page
lists the ones that exist, so a job reuses one before it writes its own.

Read on Thu Dec 24, 2026, about 8 PM ET, against the live main of each repo:

| Repo | Public or private | Main at |
|---|---|---|
| `bettercallzaal/zorca` | public | `6b3db68dc766fbd60230f56665c17bbfa92b0961` |
| `bettercallzaal/ZAOOS` | public | `3257aee3eb0b1f379ec31708df166d18bb667791` |
| `ZAODEVZ/zao-command-center` | private | `4601856a604ab56c528910edda65d666fdb4ec6d` |

A script in a private repo is named by its file name only. This page goes stale
when a script moves or changes, so check the file before relying on a row.

## The three pull requests the order asked about

| Pull request | State on Dec 24 | Head |
|---|---|---|
| zorca 68, done-proof-check | merged Dec 21, 22:50 UTC | `890f4072f9c20b122afcf24a3eb9fe811fce12eb` |
| zorca 70, merge-claim-check | merged Dec 25, 00:14 UTC (Dec 24, 7:14 PM ET) | `2b5209d61b355a07599909079bc2ef4cf0678c5d` |
| zao-command-center 7, readings, alarm list, run record | merged Dec 24, 20:13 UTC | `4d425e68a4bbfda93db0bea047b75b0d702b08f9` |

The order page said these were last seen open on Dec 15. All three are merged now.

## The list, in the order of the table in ORD-2590

"Tests" says whether a test file sits next to the script on main. "In CI" is
said only where a workflow runs it. zorca CI compiles every Python file and runs
the pickup tests; it does not run the other test files.

| Job | Name | What it does | How to call it | Where it is used | Tests | Repo |
|---|---|---|---|---|---|---|
| Read a number | `take.mjs` | Reads free space on the machine's drives and one made-up order count, saves them, prints them with the open alarms. Runs once per call. No timer, no network. | `node take.mjs` | Nothing calls it on a schedule. Run by hand. | yes, `data.test.mjs`. This repo has no test CI. | zao-command-center (private) |
| Log it over time | `store.mjs` | The readings table: one line per reading (time, what, value, machine) in a file kept outside git. | Imported by the other three; not run by itself | `take.mjs`, `loop-run.mjs`, `alarms.mjs` | yes, same test file | zao-command-center (private) |
| Log it over time | `loop-run.mjs` | Saves one reading for one Dream Loops run: when it woke, why, how long, finished or not. | `node loop-run.mjs` with four flags, see its header | Nothing calls it yet | yes, same test file | zao-command-center (private) |
| Raise an alarm | `alarms.mjs` | Works out the alarm list from the readings and nothing else. Only a new reading can clear an alarm. Its limits are proposed, not yet set by Zaal. | Imported by `take.mjs` | `take.mjs` | yes, same test file | zao-command-center (private) |
| Ask Zaal | `zao-ask` | Posts one question with numbered buttons to Zaal's bot chat. The asking terminal reads the tap back by the question id. | `zao-ask <qid> "<question>" [option ...]` | Lanes that need a yes or no from Zaal | no test file found | ZAOOS, `scripts/zao-ops/` |
| Tell someone | `zao-notify` | Sends one person a direct message. If that fails, it leaves a flagged note in Zaal's bot chat and says why. One of the two always happens. | `zao-notify <name> "<message>"` | Team hand-offs | no test file found | ZAOOS, `scripts/zao-ops/` |
| Tell someone | `zao-notify.sh` | The sender the zorca guards call with one line of text. A different file from `zao-notify` above. | Named as the sender by `pane-guard`, `stall-guard` and `watcher/notify` | Those three | not checked | private dotfiles repo, file name only |
| Prove it | `done-proof-check` | For every Done row, opens each proof link in its Result and lists the rows with no proof that opens. | `scripts/done-proof-check PAGE1.json [PAGE2.json ...] [--json]` | Nothing calls it. Run by hand on a rows query of Agent orders. | yes, `scripts/test_done_proof_check.py`. Not in CI. | zorca |
| Prove it | `merge-claim-check` | For every Done row that says a PR merged, asks GitHub whether it merged and at the head the row names. | `scripts/merge-claim-check PAGE1.json [PAGE2.json ...] [--json]` | Nothing calls it. Run by hand. | yes, `scripts/test_merge_claim_check.py`. Not in CI. | zorca |
| Pick up an order once | `pickup/gate.py` | Reads a saved list of orders and says wake, skip, or off. Starts nothing. | `python -B gate.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE` | Nothing. Proposed, shadow only, switched off. | yes, `test_pickup.py`. In CI. | zorca, `scripts/pickup/` |
| Pick up an order once | `pickup/watch.py` | Runs before the gate. Turns the loop off on a bad fact, else writes the fresh sign. | `python -B watch.py --approved approved.txt --state STATE` | Nothing. Same as above. | yes, same test file. In CI. | zorca, `scripts/pickup/` |
| Is it finished? | none found | The checks the Desktop cleaner used (ORD-2553) were not found as a script on the live main of any of the three repos above. | - | - | - | - |
| Play a list to a stream | `znn-stream.sh` | Loops a playlist of local videos to a live stream with ffmpeg. Holds no key. Zaal starts it by hand. | `znn-stream.sh [--dry-run]` | Not on a schedule | no test file found | ZAOOS, `scripts/znn/` |

## Other small scripts on zorca main

Not in the order's table, but they are the same kind of thing and a job should
reach for them first.

| Name | What it does | How to call it | Tests |
|---|---|---|---|
| `watch-prs` | Prints one line when a PR's head, grade verdict or CI summary changes. | `scripts/watch-prs owner/repo:N [...]` | no |
| `ask-check/ask-live-check` | Checks each ask against live state before it reaches Zaal. | see `scripts/ask-check/README.md` | yes |
| `stall-guard/stall-guard` | Alerts when no Desktop row has been edited for 60 minutes, and caps panes. Runs outside every agent. | see `scripts/stall-guard/README.md` | yes |
| `pane-guard/pane-guard` | Counts panes and memory and flags when over the cap. | see the file header | yes |
| `name-canary` | Flags a pane whose replies do not start with "Zaal,". Reads only. | see the file header | yes |
| `orec-read` | Reads the ZAO OREC contract on Optimism. Read only, no key. | `scripts/orec-read [PROP_ID] [--json]` | yes |
| `office-view` | Writes a read-only HTML page with one desk per lane. | `scripts/office-view [--out page.html]` | yes |
| `iman-filer-check` | Says whether every contributor on an IMan lane row is the allowed filer. Prints no id. | `python3 scripts/iman-filer-check user://<id> [...]` | yes |
| `watcher/notify`, `nudge`, `pr-stall`, `grade-drop`, `detect` | The parts of the board watcher: send a line, nudge a pane, spot a stalled PR, spot a dropped grade, spot a pane state. | see `docs/watcher.md` | yes |
| `ready-merge/prune`, `verdict_parser.py` | Drop finished entries from the ready list; read a grade verdict. | see the file headers | yes |
| `*.sql` in `scripts/` | Saved row queries: open rows, urgent rows, stalled rows, row check, quick answers, morning stats. | Paste into a Notion SQL query | some, see `scripts/test_*.py` |

Retired, do not call: `rename-lanes` and everything under `scripts/precheck/`
(laws.md rule 7).

## What this page does not prove

- No script was run to write this page. Each row is from the file's own header
  and the file list on main.
- "Where it is used" is from a search of the same three repos. A caller on one
  machine that is in no repo would not show up.
- Tests were not run here. "yes" means the test file exists.
