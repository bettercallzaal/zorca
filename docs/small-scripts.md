# Small scripts we already have (ORD-2590, step 2)

A small script does one thing, needs no AI, and any job can call it. This page
lists the ones that exist, so a job reuses one before it writes its own.

Read on Thu Dec 24, 2026, about 9 PM ET, against the live main of each public repo:

| Repo | Public or private | Main at |
|---|---|---|
| `bettercallzaal/zorca` | public | `bcf47e5cb7534251517802e445eeec5e90a8f94f` |
| `bettercallzaal/ZAOOS` | public | `bab04c7adf93966013160d5aa23ad42c53e6ec3e` |
| `ZAODEVZ/zao-command-center` | private | not given here |

A script in a private repo is named by its file name only: this page does not
say what it does, how to call it, what tests it has or what state it is in.
This page goes stale when a script moves or changes, so check the file before
relying on a row.

## The zorca pull requests the order asked about

| Pull request | State on Dec 24 | Head |
|---|---|---|
| zorca 68, done-proof-check | merged Dec 21, 22:50 UTC | `890f4072f9c20b122afcf24a3eb9fe811fce12eb` |
| zorca 70, merge-claim-check | merged Dec 25, 00:14 UTC (Dec 24, 7:14 PM ET) | `2b5209d61b355a07599909079bc2ef4cf0678c5d` |

The order page said these were last seen open on Dec 15. Both are merged now.

## The list, in the order of the table in ORD-2590

"Tests" says whether a test file sits next to the script on main. "In CI" is
said only where a workflow runs it. zorca CI compiles every Python file and runs
the pickup tests and the error-loop tests; it does not run the other test files.

"Runs by itself?" has three answers. **yes**: something was seen starting it
with no person typing. **no**: the file or its README says nothing starts it, or
it only runs when a person or a job calls it. **not known**: the repo holds a
way to schedule it, or says nothing either way, and no machine was looked at to
see. This page was written from repo files only, so no row could be proven yes
on a machine. One row, `docs-check.py`, is started by zorca CI and says so.
A dash in a private row means not given here.

| Job | Name | What it does | How to call it | Where it is used | Tests | Runs by itself? | Repo |
|---|---|---|---|---|---|---|---|
| - | in a private repo | - | - | - | - | - | zao-command-center (private), see the line under this table |
| - | in a private repo | - | - | - | - | - | zao-command-center (private) |
| - | in a private repo | - | - | - | - | - | zao-command-center (private) |
| Ask Zaal | `zao-ask` | Posts one question with numbered buttons to Zaal's bot chat. The asking terminal reads the tap back by the question id. It also pins the question in the chat. | `zao-ask <qid> "<question>" [option ...]` | Lanes that need a yes or no from Zaal | no test file found | no, a lane calls it | ZAOOS, `scripts/zao-ops/` |
| Tell someone | `zao-notify` | Sends one person a direct message. If that fails, it leaves a flagged note in Zaal's bot chat and says why. If both fail, or the name lookup fails, nothing is sent and it exits non-zero. | `zao-notify <name> "<message>"` | Team hand-offs | no test file found | no, a person or a job calls it | ZAOOS, `scripts/zao-ops/` |
| - | `zao-notify.sh` | - | - | - | - | - | private dotfiles repo, file name only |
| Prove it | `done-proof-check` | For every Done row, opens each proof link in its Result and lists the rows with no proof that opens. | `scripts/done-proof-check PAGE1.json [PAGE2.json ...] [--json]` | Nothing calls it. Run by hand on a rows query of Agent orders. | yes, `scripts/test_done_proof_check.py`. Not in CI. | no | zorca |
| Prove it | `merge-claim-check` | For every Done row that says a PR merged, asks GitHub whether it merged and at the head the row names. | `scripts/merge-claim-check PAGE1.json [PAGE2.json ...] [--json]` | Nothing calls it. Run by hand. | yes, `scripts/test_merge_claim_check.py`. Not in CI. | no | zorca |
| Pick up an order once | `pickup/reader.py` | Checks two saved Notion query results and writes the list of approved orders (`snap.json`). No network, starts nothing. Writes nothing when a read is short, old or odd. | `python -B reader.py --rows rows.json --count count.json --approved approved.txt --switch-file SWITCH --out snap.json` | Feeds `gate.py`. The hourly session that would save the two results is not set up. | yes, `test_pickup.py`. In CI. | no | zorca, `scripts/pickup/` |
| Pick up an order once | `pickup/usage.py` | Writes `usage.json`, the weekly usage percent, from records the status line already keeps on this PC, or from a number given by hand. | `python -B usage.py --out usage.json [--hand hand.json]` | Feeds `gate.py` | yes, same test file. In CI. | no | zorca, `scripts/pickup/` |
| Pick up an order once | `pickup/watch.py` | Runs before the gate. Writes the `OFF` file on a bad fact, else writes the fresh sign. | `python -B watch.py --approved approved.txt --state STATE` | Nothing. Proposed, test mode only. | yes, same test file. In CI. | no | zorca, `scripts/pickup/` |
| Pick up an order once | `pickup/gate.py` | Reads the saved list of orders and says wake, skip, or off. Writes its answer to the state folder. Starts nothing. | `python -B gate.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE` | Nothing. Proposed, shadow only. | yes, same test file. In CI. | no | zorca, `scripts/pickup/` |
| Pick up an order once | `pickup/launch.py` | Test mode only. A dry run by default: prints the command and the worker's brief and starts nothing. With `--test-start --order ORD-N` it starts that one approved order as one Orca worker, after every check holds. On an unclear answer from Orca it writes `OFF` and never retries. With `--stop-overdue` it stops a worker that is past its time limit (without the flag the stop command is only printed); `--mark-stopped ORD-N` records a start as stopped in `started.json`. | `python -B launch.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE [--test-start --order ORD-N] [--stop-overdue] [--mark-stopped ORD-N]` | Nothing. Its header says no scheduler calls it. | yes, `test_launch.py`. In CI. | no | zorca, `scripts/pickup/` |
| Is it finished? | none found | The checks the Desktop cleaner used (ORD-2553) were not found as a script on the live main of the two public repos above. | - | - | - | - | - |
| Play a list to a stream | `znn-stream.sh` | Loops a playlist of local videos to a live stream with ffmpeg. Holds no key. Zaal starts it by hand. | `znn-stream.sh [--dry-run]` | Not on a schedule | no test file found | no | ZAOOS, `scripts/znn/` |

Private file names, and nothing else about them: `take.mjs`, `store.mjs`,
`loop-run.mjs`, `alarms.mjs` (zao-command-center); `zao-notify.sh` (dotfiles).
`zao-notify.sh` and the `zao-notify` in the table are two different files.

## Other small scripts on zorca main

Not in the order's table, but they are the same kind of thing and a job should
reach for them first. Several of these act as well as read: the row says what
each one changes.

| Name | What it does | How to call it | Tests | Runs by itself? |
|---|---|---|---|---|
| `session-tell` | `hook` is run by Claude Code hooks and adds one line to a local file when a session starts, stops, waits or fails. `read` prints what is new since the last hand-over, `ack` marks it told, `entry` prints the hook lines to add. No network. | `scripts/session-tell hook`, `read`, `ack T`, `entry` | yes, `scripts/test_session_tell.py`. Not in CI. | not known. Off until the hook lines are added to a settings file by hand; merging does not add them. |
| `error-loop/runner.py` | The hourly test loop for errors. Judges saved Notion answers as PASS, FAIL or NOT READ and prints the lines to write back. Keeps its history in a state folder. No network, no key. One test also runs two read-only Orca list commands on this machine. | `python -B runner.py queries`, `run --answers DIR --state DIR`, `watchdog`, `status` | yes, `test_runner.py`. In CI. | not known. It needs the text in `HOURLY-CHECK.txt` added to the hourly check; not looked at whether that was done. |
| `aftermerge/aftermerge.py` | After a merge, waits for the live site to show it, then writes a go-look card file. `mark` records Zaal's answer. Fetches the live page, reads GitHub through `gh` and can start a headless browser on this machine to load the page or take a picture of it; sends nothing. | `aftermerge.py run`, `list`, `mark REPO PR liked` | yes, `test_aftermerge.py`. Not in CI. | no. Its README says run by hand, no timer. |
| `aftermerge/zaalcheck.py` | Reads the "Zaal check" block in a PR body and says ready or not ready. The block is read, never run. | `zaalcheck.py --pr N --repo owner/name` | yes, same test file | no |
| `watch-prs` | Prints one line when a PR's head, grade verdict or CI summary changes. | `scripts/watch-prs owner/repo:N [...]` | no | no, a job starts it |
| `ask-check/ask-live-check` | Checks each ask against live state before it reaches Zaal. | see `scripts/ask-check/README.md` | yes | no, a job calls it |
| `stall-guard/stall-guard` | Checks whether a Desktop row was edited in the last 60 minutes and whether live panes are over the cap. A dry run by default. With `--send`, on a new catch it mails an alert to the seat, hands the line to a sender if one is given, nudges an idle watcher pane through `watcher/nudge`, and with `--reap-prefix` closes finished automation panes through `scripts/precheck/reap-stale-tabs`. | see `scripts/stall-guard/README.md` | yes | not known. Its README gives a Windows task to run it every 10 minutes and says that task needs Zaal's go. |
| `pane-guard/pane-guard` | `status` and `can-open` count panes and memory and say whether a new pane may open. With `--apply`, `reap` closes finished panes and `mem` closes the oldest idle panes at 85 percent memory, sets a stop-new flag and pings Zaal; both are a dry run without it. Both also end agent processes that have no Orca lane (`reap` only when the count is over the cap), and `reap` also closes panes idle 30 minutes while waiting or whose order is listed as done. Each close adds a line to a hand-over log. `count --apply` writes the count to a file, and so do `reap --apply` and `mem --apply`. | `pane-guard status`, `can-open`, `reap [--apply]`, `mem [--apply]`, `count [--apply]` | yes | not known. The repo holds two launchd jobs for the Mac (`reap --apply` every 5 minutes, `mem --apply` every minute) and `roles/orchestrator.md` says they run; the Mac was not looked at. |
| `pane-guard/fleet-count` | Counts Claude and Codex sessions on this machine, with each one's lane, age and memory. Writes nothing. | `fleet-count`, `--short`, `--json` | no test file of its own; `test_pane_guard.py` names it | not known. Nothing starts it alone, but `pane-guard` loads it on each run, so it runs every minute wherever the launchd jobs in the row above are loaded. |
| `pane-guard/install-launchd` | Copies `pane-guard` and `fleet-count` to `~/.zao/pane-guard` and loads the two launchd jobs of the row above, which then run on their timers. It also loads one more launchd job if that job's file is already on the machine. For the Mac. Safe to rerun. | `scripts/pane-guard/install-launchd` | no test file found | no, a person runs it once. What it loads then runs by itself. |
| `name-canary` | Flags a pane whose replies do not start with "Zaal,". Reads pane screens, local or over ssh, and types into none. Writes one small state file so a pane is flagged at most once an hour. | `scripts/name-canary [--source orca] [--source tmux:USER@HOST] [--state FILE]` | yes | not known |
| `orec-read` | Reads the ZAO OREC contract on Optimism. Read only, no key. | `scripts/orec-read [PROP_ID] [--json]` | yes | no |
| `office-view` | Writes a read-only HTML page with one desk per lane. | `scripts/office-view [--out page.html]` | yes | no |
| `iman-filer-check` | Says whether every contributor on an IMan lane row is the allowed filer. Prints no id. | `python3 scripts/iman-filer-check user://<id> [...]` | yes | no |
| `watcher/watch` | The watcher loop. Every 5 minutes it runs `detect`; it starts a locked-down Claude turn only for a prompt, a frozen tab or the hourly board check. It can mail one fixed wake line to the lead, at most once an hour. Writes Notion only with `--write-notion`. Stops at `--until`. | `python scripts/watcher/watch --until 07:00 --lead <handle> --from <handle>` | yes | no. Its header says it never starts itself and schedules nothing. |
| `watcher/notify`, `nudge`, `pr-stall`, `grade-drop`, `detect` | The parts of the board watcher. `notify` and `nudge` are a dry run by default; with `--send`, `notify` hands each new catch to a sender command and `nudge` sends the tick line to an idle standing pane. `pr-stall` lists stalled PRs and `grade-drop` spots a dropped grade, both read only through `gh`. `detect` reads pane state and writes only its own state file. | see `docs/watcher.md` | yes | not known |
| `watcher/vps-fleet-watchdog` | Meant for the VPS. Reads the fleet snapshot and sends Telegram alerts and recovery notices: stale snapshot, Desktop unreachable, low disk, weekly quota at 80 or 90 percent, a ready PR waiting 2 hours. | see the file header | yes | not known |
| `zoe-bridge-sync` | Over ssh, pushes the fleet snapshot and the ranked grill from the Mac to the VPS, and writes new Telegram orders and decisions from the VPS into the Mac's inbox folder. | see the file header | yes | not known. Its header says it is safe to run every 2 minutes from launchd; the Mac was not looked at. |
| `gitlab-backup/gitlab-backup` | Pushes branches and tags of every repo in two GitHub orgs to private GitLab projects. Never forces, never prunes. `--dry-run` lists the repos and touches nothing. Needs a token from the Mac keychain. | `gitlab-backup [--dry-run]` | yes | not known. Its header calls it weekly; no schedule file is in the repo. |
| `grader/grade-queue` | Lists the open PRs that wait for a grade and who should grade each. Read only, through `gh`. Grades and posts nothing. | see the file header | yes | no, a grading job runs it first |
| `factory/capacity_check.py` | Checks that each capacity entry for the Factory feed says both used and remaining. No network. | `python capacity_check.py FILE.json` | yes | no |
| `ready-merge/zao-merge-go` | Preflights a batch of PRs with `zao-merge --dry-run` and prints the plan. With `--execute` it merges the ones that pass and checks main after. | `zao-merge-go FILE [--execute] [--skip-failed]` | yes | no |
| `ready-merge/zao-merge-all` | Merges today's READY list through `zao-merge-go`. `--dry-run` merges nothing. Refuses to run inside an agent session: only Zaal's own terminal. | `zao-merge-all [--dry-run] [--hold REPO#N]` | yes | no |
| `ready-merge/tier1-auto-merge` | Lists docs-only and tests-only PRs that could merge. A report only by default. It merges only with `--execute` and `ZAO_MERGE_TIER1=1` both set, through `zao-merge --tier1`. | `tier1-auto-merge [--execute]` | yes | not known |
| `ready-merge/prune` | `prune` says which READY lines to remove (merged PRs) and changes nothing; the caller removes them. `--check-line` says whether one READY line is ready to add. Read only, through `gh`. | `prune --file FILE` or lines on stdin; `prune --check-line "<READY line>"` | yes | not known |
| `ready-merge/verdict_parser.py` | Reads a grade verdict out of a comment. A shared part that the merge scripts load; not called by itself. | see the file header | yes | no |
| `*.sql` in `scripts/` | Saved read-only row queries: open rows, urgent rows, stalled rows, row check, quick answers, morning stats, fleet grade inputs, IMan lane rows. | Paste into a Notion SQL query | some, see `scripts/test_*.py` | no |
| `.github/scripts/docs-check.py` | Checks Markdown files: frontmatter parses and relative links resolve. Reads only. Needs `pyyaml`. | `python3 .github/scripts/docs-check.py ROOT [FILE ...]` | no test file found | in CI only. `ci.yml` runs it on the Markdown files a pull request or push changed. On no machine. |
| `gui/` (five scripts) | Not small: listed so a job does not write them again. `zorca-gui` and `zorca-gui2` serve a board on this machine only (ports 7777 and 7778); a tap on it can resolve an Orca gate, focus a pane, open a lane's terminal or send a drafted reply into a pane. `tailscale-dashboard.py` serves a read-only fleet page and JSON over Tailscale. `contrast-check.py` and `field-audit.py` check the board page itself. | see each file header | only `test_tailscale_dashboard.py` | not known |

Retired, do not call by hand: `rename-lanes` and everything under
`scripts/precheck/` (laws.md rule 7). `stall-guard --send` still calls
`precheck/reap-stale-tabs`, as its row says.

## What this page does not prove

- No script was run to write this page. Each row is from the file's own header and code
  and the file list on main.
- "Where it is used" is from a search of the public repos. A caller on one
  machine that is in no repo would not show up.
- Tests were not run here. "yes" means the test file exists.
- No machine's scheduler, launchd list or settings file was read. That is why
  "Runs by itself?" has no yes for a machine.
