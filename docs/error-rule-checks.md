# Top 10 error rules: check map (ORD-2234, step 1 and 2 plan)

Source for counts: Agentic Error Log, open errors by rule, read by SQL group-by on 12 Dec 2026 (Mac worker, ORD-2234 Result). Source for check state: the standing rules section of `~/.claude/CLAUDE.md` (ORD-797, 27 Nov 2026). The check script names were listed in `~/zaal-dotfiles/bin` on 13 Dec 2026.

Rule: a rule counts only once a check that can fail is called by a hook or gate. A script nothing calls is "no check yet".

| Rank | Rule | Open errors | Check script | State | What turns it on | Who can do it |
|------|------|-------------|--------------|-------|------------------|---------------|
| 1 | 1 State before claim | 131 | `zao-live-check` | script exists, not called | PreToolUse or Stop hook that calls it on done/merged/open claims | Zaal's go (settings) |
| 2 | 3 A check counts only if it can fail | 105 | `zao-gates-bite` | script exists, not hooked | Run it from CI of each gate repo | PR per repo, then Zaal merge |
| 3 | 11 Every claim carries its source | 101 | none | no script | New script, then a Stop hook | Build first, then Zaal's go |
| 4 | New plus Proposed (folded) | 59 + 65 | none | fold duplicates first | Rank folded groups, assign each to a rule | Order maker lane |
| 5 | 9 Zaal's decisions are his | 48 | `safe-git-push`, `zao-no-picker-guard` | partly enforced | Outbound-write gate that needs an Answered row id | Build, then Zaal's go (settings) |
| 6 | 2 Merge only at a CLEAN head | 37 | `zao-merge-only-guard`, `zao-merge` | partly enforced | CLEAN-at-head gate on plain `gh pr merge` is in review | Zaal's typed word |
| 7 | 7 Shell traps denied by a guard | 34 | `destructive-guard`, `zao-guard`, deny list | enforced on Mac | Desktop has 8 of 77 deny rules until ORD-770 cutover | Zaal's typed word |
| 8 | 6 One owner per surface | 31 | `worksession-guard.sh` | sessions only | Owner tag on shared boards has no check | Build (Notion SQL check in the watchdog) |
| 9 | 8 Cap load and waits | 29 | `zao-token-cap`, `zao-load-guard` | not hooked | Hook both at session start and before heavy suites | Zaal's go (settings) |
| 10 | 4 Handoff done when effect is seen | 26 | `sendmessage-sha-check` | SHA only | Read-back after send has no check | Build, then Zaal's go |

## Why step 2 stops here

Seven of the ten checks are scripts that already exist. Turning them on means editing hooks or settings, and the standing rules say settings changes need Zaal's exact typed word. A worker that edited them to finish the order would be doing the thing the order is meant to stop.

What a worker can do without his word:

1. Rank 4: fold the Proposed rules into the nine groups and hand the result to the order maker.
2. Rank 3 and rank 8 (the owner-tag check): write the script and its red control as a new-branch PR, not wired in.
3. Rank 2: add `zao-gates-bite` to a repo's CI as a PR.

Step 3 (mark Enforced, close errors with the check link) waits for a check to be merged and live. No error closes for age.
