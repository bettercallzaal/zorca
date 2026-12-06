-- 10-minute check: my Open Urgent rows created in the last 24 hours.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
SELECT "Order ID", "Order", "Status", "Urgent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
  AND "Urgent" = '__YES__'
  AND datetime("Created") >= datetime('now', '-1 day')
ORDER BY datetime("Created") DESC
LIMIT 20;
