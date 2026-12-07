---
type: reference
status: built, not scheduled
created: 2026-12-06
component: watcher detector (ORD-1790, PR 1 of 3)
---

# Watcher: the read-only detector

`scripts/watcher/detect` looks at every Orca pane on the machine it runs on and
reports the ones that look stuck or idle. It makes no model call. It is one
Python 3 file with no dependencies, so the same file runs on macOS and Windows.

This is the copy that runs. Its tests sit next to it, and CI compiles both.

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
- Not yet run on Windows.

## What comes next

- **PR 2: tell a person.** Take this JSON and send one short message to a phone
  when a flag appears, once per flag, not once per run. Adds the scheduler that
  runs the detector every 2 to 5 minutes on the Mac and the Windows desktop.
- **PR 3: nudge the pane.** For flags where it is safe, send the pane a message
  through `orca orchestration`. That is the first step that writes anything to a
  pane, and it stays separate from this file so the detector stays read only.

## Credit

The shape of the check (look at one pane, return a verdict, let the caller
decide what to do with it) follows `watch()` in `src/supervisor.ts` of
[hermes-orchestrator](https://github.com/bettercallzaal/hermes-orchestrator)
(MIT). No code is copied: that supervisor judges a typed event stream from a
runner it started, and this one reads rendered screens of panes it does not own.
