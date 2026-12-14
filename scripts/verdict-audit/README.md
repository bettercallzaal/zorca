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
- `CLEAN_ON_NOT_GREEN:<check>`: a check at the graded head did not end green.
- `CLEAN_BEFORE_CI:<check>`: the CLEAN was posted before that check finished,
  and its first line did not say "pending CI".
- `MERGED_BEFORE_CI:<check>`: merged before that check finished.

```
scripts/verdict-audit/verdict-audit OWNER/REPO N [N ...]
scripts/verdict-audit/verdict-audit OWNER/REPO --merged-since 2026-12-01 [--limit 50]
```

Exit 0 no flag, 1 a flag, 2 a read failed (a partial audit is never "clean").
It changes nothing on GitHub. Only comments by the grader login (default
`bettercallzaal`) count. Verdicts are parsed by `scripts/ready-merge/verdict_parser.py`;
"Seat evaluator re-verdict" lines are read too, because that parser skips them.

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
- Merge claim (sparkz 533): this audit run on bettercallzaal/sparkz PRs merged
  since 2026-12-01 (60 PRs: 26 FLAG, 34 OK, 0 CANNOT_READ) printed
  `MERGED_WITHOUT_CLEAN_AT_HEAD` for 533. The root cause is the Error Log row
  "Root cause of sparkz 533" (page id 435074f5adac81c98508e21daf5eb09c).
- Dec 13 tally of 11 PRs: the Error Log row "Desktop coordinator listed 11 PRs
  as READY on the morning merge list whose only CLEAN verdict named a short
  8-char head", created 2026-12-13T14:49:57Z (page id
  435074f5adac812d8ba5e5f1d025411f). The 11 is that row's count, not a
  count made by this audit.
