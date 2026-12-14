-- 10-minute check: my Open Urgent rows, any age, by priority (ORD-2286: age never decides eligibility).
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- Columns checked against the live Agent orders schema on 2026-12-06: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created". "Project" (used for the priority order) is in the live schema read 2026-12-14.
SELECT "Order ID", "Order", "Status", "Urgent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = ?
  AND "Status" = 'Open'
  AND "Urgent" = '__YES__'
ORDER BY CASE "Project" WHEN 'Sparkz' THEN 1 WHEN 'Fleet' THEN 2 WHEN 'FarmDrop' THEN 3 WHEN 'Respect' THEN 4 ELSE 5 END, "Order ID"
LIMIT 20;
