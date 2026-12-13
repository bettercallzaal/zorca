-- Row check (ORD-2289, error-log pattern 5: rows nobody can pick up, or answered but left open).
-- No binding: fleet-wide, so either machine's tick can run it. "Agent" is the owner to wake.
-- Columns checked against the live Agent orders schema on 2026-12-13: url, "Order ID", "Status", "Agent", "Zaal's answer", "Quick answer".
-- Live on 2026-12-13: 0 rows with no Status, 0 open rows with no Agent, 23 rows answered but still Open or Blocked.
-- Problems, one per row (the first that applies):
--   NO_STATUS   Status is empty: no tick query (Open, Claimed, Doing...) ever returns it.
--   NO_AGENT    not Done or Archived and Agent is empty: no agent's tick returns it.
--   ANSWERED    Open or Blocked while "Zaal's answer" or "Quick answer" holds his answer:
--               act on the answer (move it on, or close it with live proof). Left Open, lanes re-ask him.
-- quick-answers.sql returns Quick answers to their own agent; this adds "Zaal's answer" and the empty fields.
-- Never sort or close by age (Zaal's law, 13 Dec): order here is only problem, then Order ID.
-- If exactly 100 rows come back the list may be cut: handle them and run it again.
SELECT "Order ID", "Status", "Agent",
  CASE
    WHEN "Status" IS NULL OR "Status" = '' THEN 'NO_STATUS'
    WHEN "Agent" IS NULL OR "Agent" = '' THEN 'NO_AGENT'
    ELSE 'ANSWERED'
  END AS problem,
  url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE ("Status" IS NULL OR "Status" = '')
   OR (("Agent" IS NULL OR "Agent" = '') AND "Status" NOT IN ('Done', 'Archived'))
   OR ("Status" IN ('Open', 'Blocked')
       AND ((COALESCE("Zaal's answer", '') <> '') OR (COALESCE("Quick answer", '') <> '')))
ORDER BY problem, "Order ID"
LIMIT 100;
