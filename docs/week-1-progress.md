# Week 1 progress — 2026-12-16

Branch: `codex/week1-precheck-review-gates` in the existing `mac-codex-2`
Orca worktree. Draft PR #75 is open at
https://github.com/bettercallzaal/zorca/pull/75. The exact live head is read
from GitHub before review because this branch is actively changing. The latest
reviewed pushed head was `4661edefc36fba22460bfeab436dc9f2c3c39687`; the
follow-up fixes are being prepared on the same branch. It targets `main`,
remains draft and is not merged. No schedule or automation was changed.

## Verified completed

- `scripts/precheck/has-work` now returns exit 2 and says `PRECHECK BLOCKED`
  when credentials are missing or the Notion request/response fails. Exit 1
  still means a successful query found no rows. The token source is unchanged;
  no token file was opened and tests inject a synthetic token and fake POST.
- `scripts/watcher/grade-drop` now requires an exact 40-character dispatch and
  PR head, explicit distinct author/proposer/reviewer session identities,
  distinct reviewer account, matching reviewer comment author, exact HEAD and
  `Reviewer-ID` marker. Older/incomplete dispatch records become unreadable,
  not successful.
- `scripts/watcher/pr-stall` requires a valid reviewer dispatch bound to the
  exact full head, distinct author/proposer/reviewer session identities, a
  reviewer account distinct from author and proposer, an assigned reviewer
  comment with the matching `Reviewer-ID`, and a comment timestamp at or after
  dispatch. Missing or unavailable reviewer identity is reported separately as
  `REVIEWER_IDENTITY_BLOCKED`, outside the dispatchable grader queue.
- Added `scripts/coordination/lease.py` for a local exclusive lock, atomic
  generation state, unique run fencing token, same-process-group cleanup on
  timeout/interrupt, and explicit execution timeout. It is not integrated into
  a schedule.
- Added `docs/week-1-coordinator-contract.md` reusing Agent Orders and
  `federation/schemas/outcome-receipt.v1.schema.json`; no queue or database was
  added. This progress file is the weekly record for this branch.

## Tests and evidence

- Synthetic suite: 113 tests passed across precheck, lease, grade-drop and
  pr-stall after addressing the Claude review findings.
- Negative controls against saved pre-change sources in
  `/private/tmp/zorca-pr75-redcontrol` reproduce four malformed Notion result
  rows, an unassigned reviewer comment, a pre-dispatch verdict and a timeout
  descendant surviving its leader, and a same-path lease/state alias when the
  prior state is valid JSON. These controls fail against saved old sources and
  pass against the updated implementation. Additional controls against the
  pushed `4661edefc36fba22460bfeab436dc9f2c3c39687` source reproduced the
  corrupt-token exit, orphan descendant, runner-signal escape, generation
  reuse after state deletion, pre-existing NEEDS_WORK loss, legacy dispatch
  masking, short SHA output and reviewer-identity retry loop.
- Lease tests cover lock contention (no command starts), SIGTERM cleanup before
  lock release, background descendant cleanup, same-path rejection, monotonic
  generation, deleted-state token non-reuse, corrupt-state fail-closed
  behavior, and timeout termination.
- Tests made no external calls. No model inference, protected-resource access
  or real Agent Orders/Notion request occurred. The latest observed checks for
  the previously pushed `4661edefc36fba22460bfeab436dc9f2c3c39687` were
  `links, frontmatter, secrets` PASS and `python compiles` PASS. The current
  code changes require CI on their new pushed head. No merge occurred.
- Claude's read-only review of that pushed head returned NEEDS WORK with eight
  findings recorded at
  `/Users/zaalpanthaki/orca/workspaces/zorca/zorca/.handoffs/claude-review-pr75/REVIEW-4661edef.md`.
  The findings are being fixed locally; a new exact-head independent review is
  still required after push.
- An earlier Codex session reviewed PR #75 at the previous full head
  `e92cbc4d8ef02020b59be83e6ce018d5ab6e0efa` and reported seven findings. It
  shared the PR author's GitHub login, so it does not satisfy the independent
  account gate. A review request for
  `4661edefc36fba22460bfeab436dc9f2c3c39687` was refused before turn by an
  existing Gemini review session. No review comment or verdict was posted.

## Skills, lessons and usage

- Skills improved: none changed. The existing Orca CLI workflow and repository
  rules were followed; no skill installation or edit occurred.
- Error/lesson: the first watcher run exposed existing fixtures that encoded
  short-prefix acceptance. The fixtures were updated to make those cases
  negative controls, then the suite passed against the new implementation and
  failed against the pre-change copy.
- Usage: 113 local synthetic tests; 0 model invocations. No inference token or
  cloud model cost was incurred. Timing/cost receipts were not added for these
  test runs.

## Active and blocked

- Heartbeat integration is not complete. The tick/job implementation is in the
  separate `zaal-dotfiles` repo; its root worktree is in review for PR #1123,
  and no clean authorized feature workspace was established for that repo in
  this bounded pass. The installed crontab remains unmeasured. All 11 Mac Orca
  automations remain disabled.
- Read-only comparison confirms `~/zaal-dotfiles` is four commits behind its
  already-present `origin/main` ref and has many dirty and untracked files. The
  missing changes are the Mac/Claude usage statusline segment, Desktop Python
  3.13 fast path, Desktop overlay Edit allowance and Gmail write-tool denies,
  and eight Notion tool allowlist entries. No fetch, checkout or write was
  performed. `~/bin` is a symlink to `~/zaal-dotfiles/bin`, so a root checkout
  update would change files invoked by future status-line refreshes; whether
  every active session refreshes immediately is UNCHECKED. The Desktop overlay
  is not loaded on this Mac. The approval allowlist affects CI policy, not
  runtime tool permissions. The dirty root checkout and local-only files make
  updating unsafe without separate review and Zaal's approval.
- `has-work` still uses its pre-existing Notion REST token-file mechanism when
  actually invoked. It was not invoked against Notion. A safe approved access
  path is required before enabling it; no fallback to the Notion UI or private
  credentials is proposed.
- `lease.py` prevents overlapping local executions only. Atomic cross-machine
  Agent Orders claiming is not implemented or verified; a precheck read is not
  a claim.
- Existing producers do not yet populate the new dispatch identity fields or
  `Reviewer-ID` marker. Until updated, old grade records intentionally do not
  count as independently verified.
- ZAO Local model evaluation remains blocked on its previously reported Qwen3
  network prerequisite; no download or inference was attempted.

## Decisions requiring Zaal before activation

- Approve any heartbeat schedule activation after the safeguards are integrated
  and reviewed. Do not activate during the fleet freeze.
- Approve a safe Agent Orders access/claim path before scheduled eligibility
  checks or task dispatch.
- Review the proposed activation caps (15 minutes, 16,000 reported tokens, one
  retry only for idempotent transport failures) and the local pause flag
  location.

## Next executable work

1. Update the existing dispatch producer to write reviewer identities and bind
   them to the current full PR head; then add producer-level tests.
2. In an authorized dotfiles feature workspace, integrate the lease guard into
   the existing `zao-job`/`zao-tick` path and test crash, overlap, pause and
   restart behavior without enabling any schedule.
3. Add a deterministic Agent Orders claim test once the approved access path is
   available; retain one owner and a five-row maximum.
