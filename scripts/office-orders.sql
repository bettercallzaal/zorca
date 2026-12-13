-- Office orders feed (ORD-1880): one current order per agent, for scripts/office-view --orders.
-- Run it with the Notion SQL tool, save the rows as a JSON list, then:
--   scripts/office-view --orders orders.json --out office.html
-- Read only. It returns the fields office-view reads: agent, order_id, title, url, status,
-- last_heartbeat.
-- agent: the board's Agent value, with 'Orca orchestrator' renamed to the lane name
--   'Mac orchestrator' that office-view uses.
-- status: 'waiting on Zaal' for a Blocked row (a real ask sits on Waiting on Zaal), 'stuck'
--   for a Doing row with no edit in 2 hours, else the board Status.
-- Per agent it picks the most recently edited Claimed, Doing or Blocked row.
-- Ran live on the Agent orders data source on 2026-12-13 with no errors.
SELECT agent, order_id, title, url, status, last_heartbeat
FROM (
  SELECT
    CASE "Agent" WHEN 'Orca orchestrator' THEN 'Mac orchestrator' ELSE "Agent" END AS agent,
    'ORD-' || "Order ID" AS order_id,
    "Order" AS title,
    url,
    CASE
      WHEN "Status" = 'Blocked' THEN 'waiting on Zaal'
      WHEN "Status" = 'Doing' AND datetime("Last edited time") < datetime('now', '-2 hours') THEN 'stuck'
      ELSE "Status"
    END AS status,
    "Last edited time" AS last_heartbeat,
    ROW_NUMBER() OVER (PARTITION BY "Agent" ORDER BY datetime("Last edited time") DESC) AS rn
  FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
  WHERE "Status" IN ('Claimed', 'Doing', 'Blocked')
    AND "Agent" IS NOT NULL AND "Agent" <> ''
)
WHERE rn = 1
ORDER BY agent
LIMIT 20;
