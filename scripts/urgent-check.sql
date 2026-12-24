-- On demand (no 10-minute check, Zaal, 17 Dec 2026): my Open Urgent rows created in the last 24 hours.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- Columns checked against the live Agent orders schema on 2026-12-06: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created".
-- The Desktop's [IMan] lane rows are left out: scripts/iman-lanes.sql lists every one of them (ORD-2180).
SELECT "Order ID", "Order", "Status", "Urgent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
  AND NOT ("Agent" = 'Desktop coordinator'
           AND (COALESCE("Order", '') LIKE '[IMan] OPEN LANE:%' OR COALESCE("Order", '') LIKE '[IMan] CLOSE LANE:%'))
  AND "Urgent" = '__YES__'
  AND datetime("Created") >= datetime('now', '-1 day')
ORDER BY datetime("Created") DESC
LIMIT 20;
