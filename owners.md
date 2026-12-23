# Owner map (no orphan states)

Zaal, 8 Dec 2026, ORD-1951. Every status has exactly one agent queue that picks
it up. A state with no owner gets one here before anything else.

## Agent orders rows

| Status | Owner queue | Picks it up by |
|--------|-------------|----------------|
| Open | The row's Agent (Mac orchestrator or Desktop coordinator) | A bounded job claims it (no hourly tick or 10-minute check, Zaal, 17 Dec 2026) |
| Claimed | The row's Agent | Moves it to Doing in the same job |
| Doing | The row's Agent | Works it, then sets Needs check with a one-line Result |
| Needs check | The row's Checker (Desktop coordinator for Mac rows) | A checking job: Done, or back to Open with one line |
| Blocked | The row's Agent | Names the blocker; if it needs Zaal, one line on Waiting on Zaal |

## Pull requests

| State | Owner queue | Picks it up by |
|-------|-------------|----------------|
| No grade at the head (waiting on grade) | Grader (Codex pane or Desktop coordinator, never the author) | The grade queue, first in each grading job |
| NEEDS_REGRADE (grade names an old head) | Grader | Same queue |
| NEEDS_WORK | The builder who owns the PR | First rule below |
| CLEAN, CI green | Zaal | One zao-merge line on Waiting on Zaal with the full 40-character head |
| HOLD or draft | The author | Allowed to sit; named on the PR |

## Refused tool calls

A hook or permission refusal is owned by the row's Agent. It sets the row
Blocked, quotes the exact message, and stops. It never reshapes or retries.
If only Zaal can lift it, one line on Waiting on Zaal.

## Rules

1. A NEEDS_WORK grade sets the builder's row back to Open and Urgent, with the findings in the row's Result. The builder fixes at the same PR and asks for a regrade.
2. Stall alarms: `scripts/watcher/pr-stall` flags PRs and `scripts/row-stall.sql` flags rows that sit in one state too long. The alarm wakes the owner; when the owner is Zaal it adds one line to Waiting on Zaal.
3. A scheduled run never starts a step that needs a click at the Mac. Such a step goes straight to Waiting on Zaal as one line with a direct link.

## Repos and surfaces (ORD-2013 D)

One owning bot or machine per repo and surface. Max chat and every dispatcher
read this section before routing work. A row for a repo or surface goes to its
owner; it never goes to a second one "to be safe".

| Repo or surface | Owner | Machine |
|---|---|---|
| bcz-yapz | Streaming Bot | Desktop |
| ZAOfractal | Fractal lane | see the Fractal lane's own row |
| zao-fractal-bot | Fractal lane | see the Fractal lane's own row |
| zorca | Orchestrator | Mac |
| Sparkz | Mac lane | Mac |
| Paragraph and the newsletter | Desktop lane | Desktop |

- A repo or surface not in this table has no owner yet. Do not guess: file a
  row on the Mac orchestrator's board naming the repo, and add a line here by PR.
- To change an owner, open a PR on this file. The owner named here wins over
  habit or an old dispatch.
- Owners are bots and machines, not people. No names, contacts or keys here.
