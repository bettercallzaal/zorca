# Prechecks for the Mac automations

Orca runs an automation's precheck before each scheduled run. Exit 0 lets the
run start; any other exit skips it with no model call and no new tab.

| Script | What it does | Exit |
|---|---|---|
| `pane-reset` | Resets the automation's reused pane at 55% context or on the nightly hour, with no /clear: an idle pane is closed so the run starts a new session in a new tab; a working pane is sent /compact. | Always 0 |
| `has-work` | Asks Notion whether there is a row to work. | 0 run, 1 no rows, 2 blocked/error (skip) |
| `reap-stale-tabs` | Closes finished stale panes left behind by fresh-session automations (`reuseSession: false`) whose titles match an explicit `--title` or `--title-prefix` allow-list. Never touches working panes, interactive prompts, or unmatched panes. | Always 0 |

One precheck line runs both, reset first:

```
sh -c '$HOME/orca/zorca/scripts/precheck/pane-reset --title "Mac orchestrator hourly tick ORD-1901" --nightly-hour 0; exec $HOME/orca/zorca/scripts/precheck/has-work tick'
```

`--title` is the whole pane title, compared exactly and with case. It is not a
pattern and not a part of a title: a pane whose title only contains the order
id is never matched, so a person's pane cannot be closed by a near name. Read
the title from `orca terminal list --json`; if the pane is renamed, the reset
finds nothing and does nothing. `pane-reset` also does nothing when more than
one pane matches, or when the pane is in a state other than `WAITING FOR YOU`
or `WORKING`.

The method is Zaal's ruling of 06:30 EST Wed Dec 9 2026 on ORD-1980: "NO
/clear. When a pane reaches 55% context (or nightly): a pane in the middle of
a task runs /compact; an automation run that has finished writes its Result,
then a new session starts in a new tab and the old tab is closed." So:

- Pane idle (`WAITING FOR YOU`), at or over 55% or on the nightly hour: the
  last run has finished. `pane-reset` closes that one pane (never `--tab`,
  never `--all`), and the run that follows the precheck starts a new session.
- Pane `WORKING`, at or over 55%: it is sent /compact and left open. The
  nightly hour alone never touches a working pane.

Two things are not tested live, only against a fake `orca` in
`test_pane_reset.py`: that Orca opens a new session for a `reuseSession`
automation once its pane is closed, and that /compact sent to a working pane
runs when its turn ends. The order also differs from the ruling by a few
seconds: the old pane closes first, then Orca opens the new tab. And when
`has-work` then skips the run, no new tab opens until a run has work. Check
the first attached run by eye before relying on it.

`has-work` needs an approved Notion access path. Missing credentials, API
errors, malformed responses and transport failures return 2, so Orca skips the
run. An unavailable check is not evidence that there are zero rows. Tests use
synthetic token fixtures and injected HTTP responses; they never read the
machine's secret store or contact Notion.

Attaching a precheck is a settings change: `orca automations edit <id> --precheck "<line>"`, on Zaal's go.
