# stall-guard (ORD-2400)

The check for the Error Log row on the Dec 13 quiet spell (page id
435074f5adac8186bcb2e6edae53f3d4): the Desktop went quiet overnight while panes
piled up, and nothing outside the stalled agents noticed. Same stall the night
of Dec 13 to 14 (ORD-2400 Details).

`stall-guard` runs outside every agent, from the OS scheduler, with no model
call. Python 3 standard library only. Read the header of the file for the
full contract.

| Catch | When | Alert | Act |
|---|---|---|---|
| BOARD_QUIET | no Agent orders row with Machine = Desktop or Agent = Desktop coordinator edited for 60 min | Orca mail to the seat, plus the notifier at rung 3 if set | `scripts/watcher/nudge --send`: the tick line to an idle standing pane only, after a fresh live read |
| PANES_OVER_CAP | more than 8 live agent panes (`connected` true and `orphaned` false; an agent pane missing either is CANNOT_READ) | same | `scripts/precheck/reap-stale-tabs` for each `--reap-prefix`: finished automation panes only |
| CANNOT_READ | board, pane list or state file unreadable or the wrong shape | same | none; exit 2 |
| CANNOT_READ: run | any other unexpected error during the run | same; its time is kept in `<state>.run-error` | the run stops there; exit 2 |
| CANNOT_READ: state: not saved | the state file cannot be saved | one alert that also lists the other catches of that run; its time is kept in `<state>.run-error` | none; exit 2 |

An action is saved as done before its script starts, and nothing is nudged or
reaped if that save fails. The mark is taken back when the script could not
start, refused or reported a failure, so it is tried again on the next run. A
saved time that is in the future counts as due.

An alert for an unexpected error goes out at most once per 60 minutes. If
sending it fails, the run still exits 2 and the next run tries again. If its time
file cannot be written, it repeats every run rather than going silent.

A run with `--send` checks first that it can save its state. If it cannot, no
catch is alerted by itself, because its time could not be kept and it would go
out again every run. One alert says the state is not saved and lists the catches,
at most once per 60 minutes, and nothing is nudged or reaped.

An alert names the state file by its file name only, never its folder.

Dry run is the default; `--send` alerts and acts. A catch alerts again only
after 60 minutes while it lasts. It never closes a busy pane, never restarts
Claude Code, and never touches the VPS or any setting. Those limits match the
standing go list (ORD-2169: restart a stuck watcher, close an idle pane after
a live check).

## Tests

    python -m unittest scripts/stall-guard/test_stall_guard.py

## Going live (needs Zaal, not done by this PR)

1. The Notion token for the board read: Zaal saves NOTION_TOKEN to
   `~/.zao/private/notion-precheck.env` on the Desktop himself (the same file
   `scripts/precheck/has-work` reads). Without it every run is CANNOT_READ and
   exits 2.
2. The restart allowlist: the seat's Orca handle mapped to `coordinator`, in a
   local file named by `ZORCA_WATCHER_PANES` (see `scripts/watcher/nudge`).
   Empty, the nudge sends nothing and exits 2.
3. Optional phone alert: `--sender <full path>/zao-notify.sh` once `tg.env` is
   on the Desktop. Until then the alert is Orca mail only. On Windows a `.sh`
   sender is started through bash (Git Bash where installed, or the bash on the
   path). With no bash it cannot start and the run prints "sender FAILED".
4. A Windows scheduled task every 10 minutes (a setting, so Zaal's go):

       schtasks /Create /SC MINUTE /MO 10 /TN "zorca stall-guard" /TR "python <repo>\scripts\stall-guard\stall-guard --send --alert-to <seat handle> --from <seat handle>"

The Error Log row is marked Enforced only once this runs.
