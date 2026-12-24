# verdict-audit

A read-only audit for one family in the Agentic Error Log, "Merge or verdict
before the check ran" (ORD-2408): tied second by size (141 of 1,011 open rows),
picked for fit (19 of 30 sampled rows fit it). It reads GitHub and reports, per PR:

- `MERGED_WITHOUT_CLEAN_AT_HEAD`: merged, and the newest grader verdict is not a
  CLEAN naming the full 40-character merged head (sparkz 533: no CLEAN pinned at
  its merged head; its comment list holds only a vercel[bot] comment, with no
  reviews and no review comments, read with gh on 2026-12-14).
- `SHORT_HEAD_CLEAN`: a CLEAN naming a short head (the morning list of Dec 13:
  11 PRs whose only CLEAN named 8 characters).
- `CLEAN_ON_NOT_GREEN:<check>`: the run of that check in force when the CLEAN
  was posted was not green (for a "pending CI" CLEAN: the run in force at the
  merge, or now while open).
- `CLEAN_BEFORE_CI:<check>`: no run of that check had finished when the CLEAN
  was posted, and its first line did not say "pending CI".
- `MERGED_BEFORE_CI:<check>`: no run of that check had finished at the merge.
- `MERGED_RED_CI:<check>=<conclusion>`: the run of that check in force at the
  merge was not green, for example a green run before the CLEAN and a failed
  rerun before the merge. A green rerun after the merge does not clear it.

A "pending CI" CLEAN that passes prints its counts, never a claim: "X of N
check(s) green before it, G of N green at the merge", or on an open PR "G of N
green now, R still running".

Each check is judged by its run history at the head (check runs with
`filter=all`, and the full commit statuses list, both paginated): the run in
force at a moment is the last one completed at or before it. A rerun that ends
after the CLEAN or the merge does not change the result.

```
scripts/verdict-audit/verdict-audit OWNER/REPO N [N ...]
scripts/verdict-audit/verdict-audit OWNER/REPO --merged-since 2026-12-01 [--limit 50]
```

Exit 0 no flag, 1 a flag, 2 a read failed (a partial audit is never "clean").
With `--merged-since`, when more merged PRs exist than `--limit`, the PRs read
are still audited, a `CANNOT_READ ... merged PR list cut at --limit N` line is
printed and the exit is 2. Raise `--limit` to read them all.
It changes nothing on GitHub. Only comments by the grader login (default
`bettercallzaal`) count. Verdicts are parsed by `scripts/ready-merge/verdict_parser.py`;
"Seat evaluator re-verdict" lines are read too, because that parser skips them.

A verdict line that cannot be read, such as "**NOT CLEAN**" or "VERDICT: HOLD",
is not skipped. A seat line must give its verdict right after the colon that
follows the head, so "**NOT CLEAN**, reason: CLEAN was premature" is unreadable too. If it is the newest verdict, the PR reads "newest verdict
UNREADABLE" and an earlier CLEAN does not stand: a merged PR is flagged
`MERGED_WITHOUT_CLEAN_AT_HEAD`, an open one reads OPEN. A readable verdict
posted after it counts again.

A head with no CI is noted, not flagged: its suite evidence is in the verdict
body, which this audit cannot run.

Tests: `python3 scripts/verdict-audit/test_verdict_audit.py` (no network).

## Where the numbers come from

- Family rank (ORD-2408): the Family formula on the Agentic Error Log, counted
  by a SQL mirror of the same rules over 1,011 open rows on 2026-12-14. "Merge
  or verdict before the check ran" had 141 rows, tied second with "Quietly
  stopped" behind "Stated a fact without reading its source" (200). It was
  picked by fit, not size: in a sample of the 30 newest rows of each, 19 of 30
  fit the Merge family and 11 of 30 fit "Stated a fact". The counts and the
  sample are on the ORD-2408 row.
- Merge claim (sparkz 533): this audit run on that one PR
  (`verdict-audit bettercallzaal/sparkz 533`) prints
  `MERGED_WITHOUT_CLEAN_AT_HEAD`, exit 1. It is not in the 60-PR history run
  (the 60 most recent merges since 2026-12-01; 533 merged on 2026-12-04, gh
  merged_at). The root cause is the Error Log row
  "Root cause of sparkz 533" (page id 435074f5adac81c98508e21daf5eb09c).
- Dec 13 tally of 11 PRs: the Error Log row "Desktop coordinator listed 11 PRs
  as READY on the morning merge list whose only CLEAN verdict named a short
  8-char head", created 2026-12-13T14:49:57Z (page id
  435074f5adac812d8ba5e5f1d025411f). The 11 is that row's count, not a
  count made by this audit.
