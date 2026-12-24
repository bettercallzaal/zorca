---
type: reference
status: built, not scheduled
created: 2026-12-06
component: watcher detector, phone ping and nudge (ORD-1790, PR 1 to 3 of 3)
---

# Watcher: the read-only detector

`scripts/watcher/detect` looks at every Orca pane on the machine it runs on and
reports the ones that look stuck or idle. It makes no model call. It is one
Python 3 file with no dependencies, so the same file runs on macOS and Windows.

This is the copy that runs. Its tests sit next to it, and CI compiles both.
The phone ping built on top of it is described under "PR 2" below, and the
nudge under "PR 3".

## What it flags

| Flag | Raised when | Default | Setting |
|---|---|---|---|
| `APPROVAL_WAIT` | The bottom of the screen shows an approval or question prompt, and the same prompt has been there longer than the limit | over 5 minutes | `--approval-min` |
| `NO_OUTPUT` | The screen has not changed for longer than the limit | over 70 minutes | `--no-output-min` |
| `OLD_CHILD` | A screen row names a running subagent or background shell with an age over the limit | over 120 minutes | `--child-min` |
| `DUPLICATE_JOB` | Two or more live agent panes share a working folder, or share a title | any | none |
| `CONTEXT_HIGH` | The status line shows context used above the limit | over 80 percent | `--context-pct` |
| `ON_BATTERY` | `pmset -g batt` says the Mac is on battery power | any | none |

Every limit is "over", not "at": exactly 5 minutes does not flag, 5 minutes and
one second does.

Each flag carries the pane id, the pane title, what was seen, and how long in
minutes. `ON_BATTERY` belongs to the machine, so its pane id and title are null.
On anything that is not macOS the battery reads `UNKNOWN`, never "not on
battery".

### How it reads each thing

- **Prompt.** A menu counts only when it has a cursor on one of at least two
  numbered options, sits in the last lines of the screen, and has no input box
  under it. A menu with an input box below it was already answered. A last line
  ending in `(y/n)` or `[Y/n]` also counts.
- **No output.** The screen is hashed without the status region under the last
  horizontal rule. Claude Code repaints that region (load, other panes) while
  the pane is idle, and counting it would make every idle pane look busy.
- **Context.** Read from the last 8 lines only: `ctx 59%`, `59% context used`,
  `41% context left` and `Context left until auto-compact: 41%`. A pane that
  shows none of these reports `null`, not 0.
- **Duplicate.** Only connected, non-orphaned panes that Orca says hold an agent
  are counted. An agent and a plain shell in one folder is normal. A leading
  spinner character in a title is ignored.

## How long: the state file

Durations need memory between runs, so the detector keeps a small state file:
a screen hash and first-seen time per pane, plus first-seen times for prompts,
high context, duplicate groups and battery power. Nothing from the screen text
itself is stored.

- Default path: `~/.local/state/zorca-watcher/state.json` (or
  `$XDG_STATE_HOME`); on Windows `%LOCALAPPDATA%\zorca-watcher\state.json`.
- `--state <path>` moves it. A path inside this repo is refused.
- **A first run has no memory.** It reports every duration as 0 and raises no
  time-based flag. `OLD_CHILD`, `DUPLICATE_JOB`, `CONTEXT_HIGH` and
  `ON_BATTERY` can still fire on a first run because they do not wait on a
  limit measured between runs.
- Durations are only as fine as the gap between runs. Run every 2 to 5 minutes
  and a 5 minute prompt is caught within one gap of crossing the limit.

## Run it by hand

```sh
python3 scripts/watcher/detect            # one JSON document
python3 scripts/watcher/detect --table    # a short table instead
python3 scripts/watcher/detect --table --no-output-min 30 --state /tmp/w.json
python3 scripts/watcher/test_detect.py    # the tests
```

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Everything was read and nothing is flagged |
| 1 | At least one flag |
| 2 | The check could not run, or could not read everything |

Exit 2 covers: `orca` not on the PATH, `orca` failing or timing out, output that
is not the expected JSON, a truncated pane list, one pane whose screen could not
be read, one pane where Orca had no rendered screen and fell back to the output
stream (or did not say which it returned), and an unreadable state file. Such a
pane is listed with `"read": false`, raises no screen-based flag, and keeps its
old clock. **Exit 2 is never an all clear.** Flags
found before the failure are still listed, the JSON says `"status": "unknown"`,
and the table opens with `UNKNOWN`.

The JSON also lists every pane it read (`panes`), with minutes unchanged, the
prompt kind if any, and the context percent, so a later step can act without
reading the screens again.

## What it never does

- It never types keys or text into a pane, never answers a prompt, never closes,
  creates or renames anything.
- It never calls a model and never opens a network connection.
- It runs three commands and no others: `orca terminal list --json`,
  `orca terminal read --terminal <id> --screen --json`, and on macOS
  `pmset -g batt`. A test fails if it ever runs anything else.
- It writes one file, its own state file, outside the repo.
- It does not schedule itself. Nothing runs it until someone does.

## Known limits

- **A pane with a ticking timer is not idle to it.** A turn that hangs while its
  on-screen timer still counts up changes the screen every run, so `NO_OUTPUT`
  never fires for it.
- **One machine per run.** Panes on a paired host are not read; the JSON names
  the hosts it left out under `omitted_hosts`. Each machine runs its own copy.
- **Matchers proven on real screens:** the Claude Code question prompt, the
  Codex folder-trust prompt, and the `ctx N%` status line.
- **Matchers written from known wording, not yet seen live:** the Claude Code
  permission dialog (`Do you want to proceed?`), the Codex command approval
  dialog, the two "context left" wordings, and every `OLD_CHILD` row shape. Treat
  those as unverified until a real capture is added to `fixtures/`.
- Run on the Windows desktop on 23 Dec 2026: the tests pass and a live read-only
  run read all 12 panes on that host.

## PR 2: the phone ping

`scripts/watcher/notify` takes the detector's JSON and turns each new catch into
one short line: which pane, what, how long.

```
Mac: 'ORD-1776 settings' waiting on an approval prompt 12 min
```

### Dry run (the default)

```sh
python3 scripts/watcher/notify                            # runs detect itself
python3 scripts/watcher/detect | python3 scripts/watcher/notify --stdin
python3 scripts/watcher/test_notify.py                    # the tests
```

Without `--send` it prints the lines it would send and stops. It sends nothing,
runs no sender and writes no file of its own. (When it runs `detect` itself, the
detector still updates its own state file, as on any detector run.)

### What `--send` needs

- **A notifier command on the PATH.** This file has no network client, no token
  and no chat id. It hands each line to a command that already knows how to
  reach the phone: `zao-notify.sh` by default, or the one named by `--sender` or
  `ZORCA_WATCHER_SENDER`. With no such command, `--send` exits 2 and sends
  nothing.
- **The sender contract.** It is called as `<sender> "<line>" rung:2` with
  `NOTIFY_REPORT=1` in its environment. It must exit 0 and print `result=sent`,
  or `result=held` when it is holding the line for its own quiet hours. Anything
  else counts as a failed send. Secrets stay with the notifier; nothing it
  prints is shown or stored here.

### The rules it keeps

- **No repeats.** What was pinged is kept in `notify-state.json`, in the folder
  the detector keeps its state in (`--state` moves it; a path inside this repo
  is refused). The same catch (flag kind plus pane) pings again only after more
  than 60 minutes (`--quiet-min`). Exactly 60 minutes stays quiet.
- **Cleared and back is new.** When a full read no longer shows a catch, it is
  forgotten, so it pings at once if it returns. A partial read (detector exit 2)
  forgets nothing.
- **A cap per run.** At most 5 lines (`--cap`), approval prompts first. If more
  are due, one extra line says `Mac: and N more`; those are named on the next
  run.
- **The detector could not read.** That is one line too,
  `watcher could not read panes on Mac`, under the same no-repeat rule. Flags
  found before the failure are still sent.
- **A failed send is not marked as pinged**, so the next run tries it again, and
  the rest of that run waits.

| Code | Meaning |
|---|---|
| 0 | Sent, or nothing new to send |
| 1 | A send failed |
| 2 | Could not run: bad input, detector exit 2, unreadable state, or no sender |

### What a ping can carry

**A ping can carry a pane title.** Titles are cut to 60 characters and cleaned of
emoji and symbols. A ping never carries text from inside a pane: not the prompt
wording, not a screen row, not a folder path. The "what" is built from the flag
kind and its numbers only. Do not put anything private in a pane title.

### What it never does

- It never types into a pane, never answers a prompt, never closes, creates or
  renames anything.
- It never sends without `--send`, and it never opens a network connection
  itself.
- It does not schedule itself. Nothing runs it until someone does.

### Not yet proven

- No real message has been sent by this command. Every test uses a fake sender.
- Not yet run on Windows. `zao-notify.sh` is a bash script, so the Windows
  desktop needs its own sender command that meets the contract above.
- Between 22:00 and 07:00 `zao-notify.sh` holds these lines for its morning
  digest. That is the notifier's rule, not this file's.

## PR 3: the nudge

`scripts/watcher/nudge` takes the same detector JSON and, only where it is safe,
mails an idle standing-role agent pane the tick line from its role file.
Everything else is left for the phone ping. It is the first part of the watcher
that writes to a pane, so it is a separate file and the detector stays read
only.

**Retired under the current role files.** Zaal ended ticks on 17 Dec 2026, and
both role files open their `## Loop` section with "No loop, no hourly tick, no
heartbeat". A role that says so has no tick line: its panes are left alone, no
message is sent, and this is not an error. The rest of this section describes
the mechanism as built, which applies only to a role file that still has a tick
line. No tick line is to be put back to make it send.

### Dry run (the default)

```sh
python3 scripts/watcher/nudge                             # runs detect itself
python3 scripts/watcher/detect | python3 scripts/watcher/nudge --stdin
python3 -B scripts/watcher/test_nudge.py                  # the tests
```

Without `--send` it prints what it would send and to which pane, and stops. It
sends nothing and writes no file of its own. It does read the screen of each
pane it would nudge (`orca terminal read`), which changes nothing.

Sending requires `scripts/watcher/standing-panes.json`, a person-maintained
JSON object mapping full Orca terminal handles to `orchestrator` or
`coordinator`. The committed file is empty: fill it with current handles after
an Orca restart. `--panes <path>` or `ZORCA_WATCHER_PANES` selects another file.
Unknown handles are refused even when their titles look like standing roles;
the title must also match the listed role. `--map` and `--stdin` are dry-run
only. `--send --stdin` exits 2 without sending because detector output must be
produced by this program.

```
DRY RUN: nothing sent.
would nudge: 'orchestrator (Mac)' NO_OUTPUT, text: <the role file's tick line>
left for the phone: 'ORD-1778 rate limit' NO_OUTPUT (not a standing role)
```

### Which pane is nudged

All of these must hold. One miss and the pane is left for the phone.

- The detector flagged it `NO_OUTPUT` and nothing else. A pane with
  `APPROVAL_WAIT`, `CONTEXT_HIGH`, `OLD_CHILD` or `DUPLICATE_JOB` is not nudged.
- The detector read its rendered screen (`"read": true`) and saw no prompt on
  it, flagged or not yet old enough to flag.
- Orca says it holds an agent, is connected and is not orphaned. A shell pane is
  never nudged.
- **Its full handle is allowlisted for a standing role**, and its title maps to
  that same role, by two short lists and nothing fuzzy.
  Case, extra spaces and a leading spinner are ignored.
  - Whole title: `orchestrator`, `orchestrator (Mac)`, `coordinator`,
    `coordinator (PC)`, `coordinator (Desktop)`, `Mac: LEAD` (the orchestrator),
    `Desktop: LEAD` (the coordinator).
  - Opening words: a title that starts with `Mac orchestrator` is the
    orchestrator, one that starts with `Desktop coordinator` is the
    coordinator. The opening must end there or be followed by a space, so
    `Mac orchestrator3` is no match.
  - A role word in the middle of a title never matches: `grader for
    orchestrator` is a worker pane.
  - `--map "TITLE=ROLE"` adds one more whole title for a dry run only.

  A worker pane is never nudged unless a person adds its current handle to the
  allowlist for that role. If two panes claim one role,
  neither is nudged. Do not give a worker pane a title that starts with
  `Mac orchestrator` or `Desktop coordinator`, or the title `Mac: LEAD` or
  `Desktop: LEAD`.
- **A fresh read of its screen, taken just before the send**, is a rendered
  screen, shows no approval or question prompt, and shows an idle agent prompt:
  an empty input box (or the Codex placeholder) with no `esc to interrupt`. A
  box with typed text in it is not idle. Orca must report the same handle that
  was read and allowlisted.
- It was not nudged in the last 60 minutes (exactly 60 minutes still waits), and
  fewer than 3 panes were nudged this run. The memory is `nudge-state.json`, in
  the folder the detector keeps its state in (`--state` moves it; a path inside
  this repo is refused). A failed send is not recorded, so the next run tries
  again, and the rest of that run waits.
- The detector answer is at most 10 minutes old.

### The only text it can send

A tick line: the one bullet under `## Loop` in `roles/orchestrator.md` or
`roles/coordinator.md` that names "the full tick", without the bullet mark. It
is read from the role file on each run, so rewording the role file rewords the
nudge. A role file that is missing, or has no such bullet or two of them, gives
no tick line; a pane of that role is not nudged, the run names the role file on
stderr and exits 2. A retired role (above) is the exception. On a branch that does not hold `roles/` yet, that is every
run with a fit pane.

### How it sends

It sends mail, it does not type. `orca terminal send --help` says: "To message
another agent, use orca orchestration send; never type into its input." So the
send is one command, built in one function (`orca_sender`), which refuses any
text it was not given as allowed. From `nudge` that is the tick lines only:

```sh
orca orchestration send --from <sender> --to <pane handle> --type handoff \
  --subject "<tick line>" --body "<tick line>" --json
```

- **`--send` needs a sender identity**: the handle this watcher sends as, from
  `--from <handle>` or `ZORCA_WATCHER_FROM`. With `--send` and no sender, it
  exits 2 before reading anything and sends nothing. A dry run needs none.
- Subject and body are both the tick line. Nothing else is put in the message.
- A send counts only when orca exits 0 and its JSON says `"ok": true`.

| Code | Meaning |
|---|---|
| 0 | Nudged, or nothing to nudge |
| 1 | A send failed |
| 2 | Could not run: bad or stale input, detector exit 2, unreadable state, no `orca`, `--send` with no sender identity, or a role file that is missing, or has no tick line without saying it is retired |

On a detector exit 2 the panes that were read are still judged, and the run
still exits 2.

### What it never does

- It never answers an approval or question prompt. It cannot send "y", "yes",
  "allow", a number or a bare Enter: the send function runs nothing for them.
- It never types into a pane. It never closes, creates or renames a pane, and
  never sends an interrupt.
- It never sends without `--send`, and never opens a network connection.
- Its output lines carry the pane title and the flag only: no screen text, no
  prompt wording, no folder path.
- It does not schedule itself. Nothing runs it until someone does.

### Not yet proven

- **No real nudge has been sent.** Every test uses a fake sender or a fake
  runner. The flags of `orca orchestration send` are taken from its `--help`
  (Orca on the Mac, 6 Dec 2026); the shape of its JSON answer has not been seen.
- **Whether the mail wakes the pane.** A standing pane outside a Run has to
  receive mail addressed to its terminal handle and act on it. The help lists
  `--to <run:id|dispatch:id|bot:name|legacy_handle>`; a pane handle is the last
  kind. That it is delivered to an idle standing pane has not been seen.
- **The message type.** `handoff` is chosen because the help says "to make one
  act ... send a question or handoff", and a question asks for a reply the
  watcher does not read. Not yet seen live.
- **The cap of 3 cannot be reached today.** There are two standing roles and one
  pane each, so a run nudges at most 2. The cap is tested with extra test roles.
- The idle-prompt reader is proven on the Claude Code and Codex fixtures in
  `fixtures/` only. Not yet run on Windows.

## The Claude watcher (ORD-2248)

`scripts/watcher/watch` is the loop. What a turn may do is in `roles/watcher.md`.

```sh
python scripts/watcher/watch --until 07:00 --lead <lead handle> --from <sender handle>
python scripts/watcher/test_watch.py
```

Run it in its own tab from the repo root. Handles come from
`orca terminal list --json`. `--until` takes `HH:MM` (the next time the clock
shows it) or `YYYY-MM-DDTHH:MM`, at most 24 hours ahead. It stops by itself
then; Ctrl-C stops it sooner. Nothing starts it for you.

One watcher runs per state folder. It holds `watch.lock` there and refreshes it
as it works; a second start exits 2. A lock not refreshed for 15 minutes is
taken over, and a watcher that finds its lock taken stops.

A look that cannot list or read every tab is logged as `look failed`, and the
next last-looked time says `NOT a full look`.

The wake line is the watcher's own fixed line (`WAKE_LINE` in `watch`). It is
not read from a role file, so retiring a role's tick does not stop the wake:

> The watcher found something for you (ORD-2248). Read its watch-log.txt and the
> board, do that one job, then park.

A tab catch a turn calls real gets the wake line without the turn having to ask:
the tab turn cannot see the lead, so the script decides. If the line cannot go
(lead not seen idle, send failed, hourly limit), it is owed and tried again at
each look, with no new Claude turn, until it goes out or the catch is gone. A
board finding whose wake does not go out is released and asked about again. A
failed turn releases its findings. The finding line is not made twice.

Each caught tab is written to the log before Claude is asked about it, and each
failed turn or board read is written there too.

| When | What happens |
|---|---|
| Every 5 minutes | `detect` runs, with the approval limit at 4 minutes. No model call |
| A permission prompt, a frozen busy tab, high context, two panes on one job, or a tab that cannot be read | One Claude turn for that tab, at most 3 running or queued. Told once while it lasts; a new or different prompt is told again |
| At start, then hourly | One Claude turn reads the board |
| Board finding | The script composes one line. A second turn only answers whether to wake the lead. Each finding once per run |

Claude turns run beside the looks, so a long turn does not delay the next one.

**Tabs are caught within two looks.** A frozen busy tab is one whose bottom
lines offer `esc to interrupt` on two looks while the screen above the status
line has not changed between them. Time it sat idle on that screen does not
count. `NO_OUTPUT` never starts a turn, so an idle or
finished tab is quiet. The cost: a hung shell, or a dialog the matchers do not
know, with no busy hint on screen, is not caught.

**Board findings take up to an hour.** The board is read once an hour, so a
double claim or an idle lead with an Open row waits for the next read. The
script applies the rules: a Claimed or Doing row with no edit for over an hour;
one pull request on rows of both machines (`Desktop coordinator` and `Orca
orchestrator`, the only agent names it can place on a machine); an Open row for
this machine while the lead is seen idle at that moment. A machine working a
pull request with no row for it is not seen, nor is one named only past the
first 600 characters of Result.

Without `--lead` the lead is the one handle for the role in
`standing-panes.json`, and with neither, idle is never judged. Without `--from`
no wake line is ever sent.

### Findings, the log and Notion

Every finding line and every last-looked time prints in the watcher's tab and is
appended to `watch-log.txt` in the state folder. **Nothing is written to Notion
by default.** Whether the watcher may write is Zaal's choice, made per run:

```sh
python scripts/watcher/watch --until 07:00 --lead <lead handle> --from <sender handle> --write-notion
```

With `--write-notion`, a separate write turn puts one line into the Result field
of ORD-2248 (the only row it is pointed at): a finding, or the `Watcher last
looked` time after each board read. No settings file is changed: only that
turn's command line allows `notion-update-page`.

The script composes each line from its own facts: a fixed phrase per flag kind,
the pane handle, order numbers and pull request names. Screen text, tab titles,
row text and model words are not put in it. The write turn is given that line
and the row, and nothing from a screen.

**A quiet hour with `--write-notion` costs two Claude turns, not one.** This is
expected. Each successful board read is followed by a write turn for the
`Watcher last looked` time. It is not folded into the board read turn: that turn
reads rows other agents wrote, so it has no write tool. Without
`--write-notion` a quiet hour is the board read only.

A write counts only when Claude's own record shows a completed
`update_properties` call on the ORD-2248 page with the line in its `Result`
property. Otherwise the watcher prints and logs `NOT WRITTEN` with the
reason. The finding is not counted as told and is tried again: a tab at the next
look (after 3 failures it rests an hour), a board finding at the next board
read, the last-looked time at the next board read.

### What a Claude turn can do

A turn is one `claude -p` call on the `sonnet` model, run in an empty temporary
folder. It uses the Claude sign-in the watcher is started under (`claude auth
status`); `ANTHROPIC_API_KEY` is not passed on, so it does not bill an API key.

| Turn | Notion tools | Sees |
|---|---|---|
| Tab | none | that tab's screen |
| Board read | `notion-fetch`, `notion-query-data-sources` | rows other agents wrote |
| Board findings | none | the script's sentences |
| Write (only with `--write-notion`) | those two and `notion-update-page` | the composed line, then the row it fetches |

How that is enforced, all on the command line:

| Flag | Effect |
|---|---|
| `--restricted` | ignores user, project and local settings, so none of their allow rules or hooks apply |
| `--tools ""` | no built-in tool: no shell, file read or edit, web or sub-agent |
| `--permission-mode dontAsk`, `--permission-prompts none` | nothing ever asks; a call not on `--allowedTools` is refused |
| `--strict-mcp-config` (turns without Notion) | no tool server at all |
| `--settings` with `allowedMcpServers` (Notion turns) | the claude.ai Notion connector loads and no other |
| `--disallowedTools` (Notion turns) | the connector's other tools are removed, from a list taken on 23 Dec 2026 |

A turn's answer is dropped when its record shows it started with any other tool.
Board rows count only when the record shows a board query that succeeded. A
turn answers in a fixed shape through Claude's `StructuredOutput` tool.

So no turn asks a permission question: a tool is either allowed or refused.
Claude can merge, comment or edit nothing outside Notion, because it has no tool
for it. Managed (organisation) settings still apply to `--restricted`.

**The Notion reads are wide.** `notion-fetch` can read any page the connected
Notion account can.

**Instruction only, when writes are on.** `update-page` can change any field of
any page the Notion account can edit. "One line, this field, this row" is the
role file's words. The write turn also has to read ORD-2248 to keep what the
field holds, and that row holds text other agents wrote, so text on that row
reaches a turn that can write. The script checks that the line was sent to that
row's `Result`. It does not check that the old text of the field was kept, that
the same call changed no other property, or that no other call changed another
page. The board read turn reads rows other agents wrote;
it has no write tool.

Checked on the Windows desktop on 23 Dec 2026 with Claude Code 2.1.356: each
kind of turn started with only the tools in the table above, a call to a Notion
read tool that was not allowed was refused, and a seven-minute run with writing
off and no `--from` asked about two live tabs, read the board and stopped at its
end time.

Not yet proven: any write to the real Notion, a real wake line, a real Claude
Code permission or Codex approval screen, a frozen tab that really hung, a run
of many hours, and the Mac.

## What comes next

- **The phone ping.** `notify --send` is separate and is not run by `watch`.

## Dropped grades (ORD-2013 C)

`scripts/watcher/grade-drop --dispatches FILE` flags a grade dispatch with no verdict at the dispatched head after more than 15 minutes. It is read only, makes no model call, and reuses the verdict parser in `pr-stall`. Records are `{repo, number, head, dispatched_at, pane}`. A moved head or a closed PR is `superseded`, never flagged. Tests: `python3 scripts/watcher/test_grade_drop.py`.

## Credit

The shape of the check (look at one pane, return a verdict, let the caller
decide what to do with it) follows `watch()` in `src/supervisor.ts` of
[hermes-orchestrator](https://github.com/bettercallzaal/hermes-orchestrator)
(MIT). No code is copied: that supervisor judges a typed event stream from a
runner it started, and this one reads rendered screens of panes it does not own.
