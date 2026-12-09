# Prechecks for the Mac automations

Orca runs an automation's precheck before each scheduled run. Exit 0 lets the
run start; any other exit skips it with no model call and no new tab.

| Script | What it does | Exit |
|---|---|---|
| `pane-reset` | Sends /clear to the automation's reused pane when its context is at or over 55%, or on the nightly hour. | Always 0 |
| `has-work` | Asks Notion whether there is a row to work. | 0 run, 1 skip |

One precheck line runs both, reset first:

```
sh -c '$HOME/orca/zorca/scripts/precheck/pane-reset --title ORD-1901 --nightly-hour 0; exec $HOME/orca/zorca/scripts/precheck/has-work tick'
```

`--title` is matched against the pane title, so use the order id the automation
is named for. `pane-reset` clears nothing when no pane or more than one pane
matches, or when the pane is in any state other than `WAITING FOR YOU`.

`pane-reset` goes against two rule lines as they stand: `roles/orchestrator.md`
line 22, "Never /clear (it can drop the schedule)", and `roles/coordinator.md`
line 19, "Never /clear". Do not attach it to any automation until those lines
are changed on Zaal's word. The open risk is the one the rule names: a /clear
may drop a schedule that lives only in that session. That has not been tested.

`has-work` needs a Notion token in the Mac secret store (see the top of the
script). Without it the check prints why and lets the run start.

Attaching a precheck is a settings change: `orca automations edit <id> --precheck "<line>"`, on Zaal's go.
