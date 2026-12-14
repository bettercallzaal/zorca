# verdict-audit

A read-only audit for the top family in the Agentic Error Log, "Merge or verdict
before the check ran" (ORD-2408). It reads GitHub and reports, per PR:

- `MERGED_WITHOUT_CLEAN_AT_HEAD`: merged, and the newest grader verdict is not a
  CLEAN naming the full 40-character merged head (sparkz 533: merged with no
  grade on the PR).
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
