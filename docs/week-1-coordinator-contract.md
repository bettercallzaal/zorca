# Week 1 coordinator contract

Status: implementation draft, not activated. This documents how the existing
Agent Orders, Orca, Zorca and federation evidence fit together. It creates no
queue, database, schedule or automation.

## Task ownership and routing

- Agent Orders remains the canonical task queue. `owners.md` selects exactly
  one owner queue for each task; do not dispatch a duplicate when that owner
  already has an active claim or execution for the order.
- ZOE interprets the objective and routes through that existing owner and
  execution lane. The Mac orchestrator handles its assigned Mac orders; the
  Desktop coordinator handles its assigned Desktop orders; repo owners in
  `owners.md` handle domain work. An unowned domain goes to the existing Order
  Maker path for routing, not a new queue.
- Orca sessions/worktrees are execution surfaces, not a second task database.
  Reuse the assigned lane and preserve its branch and working tree. A verifier
  must be a separate session from both author and proposer.
- Route price-first: choose the least-cost authorized model that meets the
  task's measured quality and privacy requirements, escalating cost only when
  the cheaper option fails a check and authorized capacity allows it. Privacy
  is a hard constraint. Keep local inference local when it is validated for
  the task. ZAO Local's Qwen3 evaluation is still blocked on its network
  prerequisite; do not route to a paid/cloud model as an automatic fallback.
  Any model switch stays inside the user's authorized capacity and privacy
  envelope.

## Task and execution receipt

The Agent Orders row is the durable task identity. Keep the execution receipt
as compact evidence attached to that row's existing Result/evidence links; do
not create a competing database. Include:

| Field | Evidence |
|---|---|
| `order_id` | Existing Agent Orders identifier |
| `owner` | One assigned owner queue from `owners.md` |
| `run_id`, `generation`, `fencing_token` | `scripts/coordination/lease.py` output/environment; every commit-side effect checks both generation and unique run token |
| `executor_id`, `author_id`, `proposer_id`, `reviewer_id` | Orca session IDs recorded as provenance; reviewer session differs from author and proposer. Session IDs are claims unless read from an authenticated Orca source. |
| `input_ref` | Full 40-character commit SHA for code work; otherwise immutable task/input reference |
| `started_at`, `finished_at`, `outcome` | Run record; unavailable values remain `UNKNOWN` |
| `evidence` | Test command and result, readback link, artifact hash, or independent probe |
| `side_effects`, `approval_ref` | What changed and the exact authority for any gated action; none means `none observed` only after checking |
| `usage` | Provider/model and available input/output tokens, duration and estimated cost; missing fields are `UNKNOWN`, never zero |
| `unresolved` | Blockers and claims not verified |

The existing `federation/schemas/outcome-receipt.v1.schema.json` remains the
strict signed receipt for federation outcomes. It is not a replacement for
Agent Orders and should not be emitted for ordinary local runs unless that
federation contract applies. `zao-job` run records and Orca's usage summary can
contribute runtime evidence, but current Orca usage is incomplete and does not
yet establish cost per verified task.

## Bounded heartbeat and recovery

- Monitoring is read-only and separate from task execution. The intended
  cadence is a deterministic health probe every five minutes and one
  fail-closed eligibility query every third tick. Unchanged state skips AI.
- Use the existing `zao-tick`/`zao-job` path only after the lease helper is
  integrated in its authorized dotfiles worktree and the installed schedule
  is verified. The actual crontab remains unmeasured; all 11 Mac Orca
  automations remain disabled under the fleet freeze.
- Eligibility is capped at five rows per tick. Dispatch at most one task per
  execution, then recheck owner/claim state before another run. Missing Notion
  access, malformed state, lock contention, stale generation or pause state
  means no dispatch and no model call.
- Initial limits for a later activation review: 15 minutes wall time, 16,000
  total model tokens per run when the provider reports tokens, and one retry
  for an idempotent transport failure only. Never retry a permission denial,
  provider refusal, or ambiguous side effect. These are proposed caps, not
  active settings.
- The lease lock is an advisory OS lock held by the runner and inherited by
  its direct child. The runner also waits for its process group to exit and
  terminates remaining same-group descendants on timeout or SIGTERM/SIGINT
  before releasing the lock. Each acquisition increments a generation and
  creates a unique run token; downstream writes must check both. The run token
  prevents deleted/reset state from making an old generation current again.
  Corrupt state fails closed. `scripts/coordination/test_lease.py` exercises
  these cases with synthetic commands only. Detached processes that leave the
  process group are not fenced and remain an activation blocker.
- This lock prevents overlapping executions on one Mac. It does not create an
  atomic cross-machine Agent Orders claim. Duplicate claims across Mac/Desktop
  remain blocked until the existing Agent Orders path can provide and test an
  atomic owner/attempt claim; do not replace it with another queue or infer a
  successful claim from a precheck read.
- Human pause remains a required activation gate. Proposed control: one
  documented pause flag under non-private `~/.zao` checked before eligibility
  and before execution, plus the Orca disable control as a secondary stop.
  Neither control has been created or enabled by this change.

## Events, receipts and cost

Orca's documented GitHub events can wake a watcher for PR, review and CI
changes; use those where an existing connector is confirmed to avoid repeated
PR polling. Local runtime health still needs deterministic polling. An
Agent Orders/Notion event source is not confirmed, so eligibility remains
poll-based and fail-closed. No event subscription or schedule was changed.

Cost per run is the available run-level provider/model usage and estimated
cost, linked to `run_id`. Cost per verified task is the sum of those run
receipts attached to one `order_id` only after independent verification. If
any run lacks usage, that task's cost is `UNKNOWN`, not an extrapolated zero.
