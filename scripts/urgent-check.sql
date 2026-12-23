-- 10-minute check: my Open Urgent rows created in the last 24 hours.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- Columns checked against the live Agent orders schema on 2026-12-06: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created".
-- [IMan] lane rows are left out: only roles/iman-lanes.md handles them (ORD-2180).
SELECT "Order ID", "Order", "Status", "Urgent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
  AND COALESCE("Order", '') NOT LIKE '[IMan] OPEN LANE:%'
  AND COALESCE("Order", '') NOT LIKE '[IMan] CLOSE LANE:%'
  AND "Urgent" = '__YES__'
  AND datetime("Created") >= datetime('now', '-1 day')
ORDER BY datetime("Created") DESC
LIMIT 20;
