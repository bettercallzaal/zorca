-- Bounded job (no hourly tick, Zaal, 17 Dec 2026): my Open rows, TODAY first, then BACKLOG oldest first (ORD-2246, laws.md "today and backlog").
-- Bind ?1 to the agent name: 'Orca orchestrator' (Mac) or 'Desktop coordinator' (Desktop).
-- TODAY = Urgent and edited in the last 7 days, or created in the last 24 hours, or edited in the last 24 hours (UTC).
-- An Urgent row not edited for 7 days falls to BACKLOG and keeps its Urgent flag: this query never changes a flag
-- (ORD-2347, Zaal: "don't unflag; use the 7-day TODAY fix on PR 56").
-- "Last edited time" stands in for "Status changed": the board has no status-change time.
-- BACKLOG = every other Open row. TODAY sorts Urgent first, then newest; BACKLOG sorts oldest first.
-- The Agent orders views TODAY and BACKLOG show the same split, in whole days.
-- Nothing is closed for age: the bucket only sets the pull order.
-- total = how many Open rows are mine in all (ORD-2234). Up to 20 come back. If total is more than the rows you got,
-- the list is cut: say so, and never read 20 as the whole list.
-- Columns checked against the live Agent orders schema on 2026-12-13: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Last edited time".
-- The Desktop's [IMan] lane rows are left out: scripts/iman-lanes.sql lists every one of them (ORD-2180).
WITH mine AS (
  SELECT "Order ID", "Order", "Status", "Urgent", url, "Created",
         CASE WHEN ("Urgent" = '__YES__'
                 AND datetime("Last edited time") >= datetime('now', '-7 days'))
                OR datetime("Created") >= datetime('now', '-24 hours')
                OR datetime("Last edited time") >= datetime('now', '-24 hours')
              THEN 'TODAY' ELSE 'BACKLOG' END AS bucket
  FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
  WHERE "Agent" = ?
    AND "Status" = 'Open'
    AND NOT ("Agent" = 'Desktop coordinator'
             AND (COALESCE("Order", '') LIKE '[IMan] OPEN LANE:%' OR COALESCE("Order", '') LIKE '[IMan] CLOSE LANE:%'))
)
SELECT "Order ID", "Order", "Status", "Urgent", url, bucket, COUNT(*) OVER () AS total
FROM mine
ORDER BY bucket = 'BACKLOG',
         CASE WHEN bucket = 'TODAY' THEN "Urgent" END DESC,
         CASE WHEN bucket = 'TODAY' THEN datetime("Created") END DESC,
         datetime("Created") ASC
LIMIT 20;
