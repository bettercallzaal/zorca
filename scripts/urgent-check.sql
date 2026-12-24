-- On demand (no 10-minute check, Zaal, 17 Dec 2026): my Open Urgent rows, of any age (ORD-2234: a row older than
-- 24 hours used to be skipped, so the longest-waiting urgent rows were the ones never seen).
-- total = how many rows match in all. Up to 100 come back, oldest first, so a cut never drops the longest wait.
-- If total is more than the rows you got, the list is cut: say so, and never read 100 as the whole list.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- Columns checked against the live Agent orders schema on 2026-12-06: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created".
-- The Desktop's [IMan] lane rows are left out: scripts/iman-lanes.sql lists every one of them (ORD-2180).
SELECT "Order ID", "Order", "Status", "Urgent", url, COUNT(*) OVER () AS total
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
  AND NOT ("Agent" = 'Desktop coordinator'
           AND (COALESCE("Order", '') LIKE '[IMan] OPEN LANE:%' OR COALESCE("Order", '') LIKE '[IMan] CLOSE LANE:%'))
  AND "Urgent" = '__YES__'
ORDER BY datetime("Created") ASC
LIMIT 100;
