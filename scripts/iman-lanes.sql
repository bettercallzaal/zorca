-- IMan lane control (ORD-2180): rows IMan files to open or close a lane on the Desktop.
-- The Desktop coordinator runs this every tick. Read only; see roles/iman-lanes.md for what to do with each row.
-- Order titles start "[IMan] OPEN LANE: " or "[IMan] CLOSE LANE: ".
-- Columns and the option values 'Lane' and 'IMan + agent' confirmed in the live Agent orders schema on 2026-12-13.
SELECT "Order ID", "Order", "Status", "Who", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Agent" = 'Desktop coordinator'
  AND "Kind" = 'Lane'
  AND "Who" = 'IMan + agent'
  AND ("Order" LIKE '[IMan] OPEN LANE:%' OR "Order" LIKE '[IMan] CLOSE LANE:%')
  AND "Status" NOT IN ('Done', 'Archived', 'Blocked')
ORDER BY datetime("Created") ASC
LIMIT 20;
