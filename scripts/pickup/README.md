# Orders pickup on the Desktop (ORD-2569): PROPOSED, shadow only

Nothing here is switched on. No scheduler calls it, and it has no code that can
start a model. The contract is `orders-pickup.manifest.json`.

| Part | Job |
|---|---|
| `gate.py` | Reads an orders snapshot and says would wake (0), skip (1), or error or off (2) |
| `watch.py` | Runs before the gate. Turns the loop off on a bad fact, else writes the fresh sign |

    python -B watch.py --approved approved.txt --state STATE
    python -B gate.py --snapshot snap.json --approved approved.txt --usage usage.json --state STATE
    python -B -m unittest test_pickup

`snap.json`: `{"read_at": "2026-01-01T12:00:00Z", "switch": "on", "orders": [{"id": "ORD-1",
"status": "Open", "agent": "Desktop coordinator", "machine": "Desktop", "urgent": false,
"created": "2026-01-01T09:00:00Z"}]}`

`usage.json`: `{"read_at": "...", "week_pct": 12}`. `approved.txt`: one `ORD-N` a line.

## Not built

- The reader that writes `snap.json` from Notion. It needs a way to sign in that
  Zaal has not approved yet. `scripts/precheck/has-work` uses an integration
  token, which the Desktop does not have.
- The usage reader that writes `usage.json`.
- The launcher that would start a run and write `run.json`.
- The cooldown and the wall time the manifest names, and the notice to the
  owner (`notify:owner`). No code does them yet.

## Limits

- One gate runs at a time, by `gate.lock` in the state folder. A run that is
  killed leaves the lock, and every later run exits 2 until it is removed.
  After ten minutes `watch.py` turns the loop off and says why.
- The approved list is only safe if the run cannot write it. The gate never
  writes it, but a run under the same user account could. Set file permissions
  before anything is launched.
- `watch.py` keeps its own list of orders that woke (`woken.json`), so a gate
  that forgets what it woke is caught.
- A change is a new order, or one that has become urgent. Editing an order's
  text, or reopening one that already woke, does not wake again.
- A receipt counts only when its `at` field and the file's own time are both
  before the deadline.
- `watch.py` cannot see a run that finishes on time with poor work. That work
  goes to review as normal.
- A run past its deadline is counted, not stopped. Stopping it is the launcher's
  job.
