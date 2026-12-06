-- Hourly full tick: my Open rows, Urgent first, newest first.
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
SELECT "Order ID", "Order", "Status", "Urgent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
ORDER BY "Urgent" DESC, datetime("Created") DESC
LIMIT 20;
