-- Fleet grader inputs: one row per agent, counts and times only (no order titles, names or text).
-- Run against the Agent orders data source, no parameters.
-- Columns checked against the live Agent orders schema on 2026-12-12: "Agent", "Status", "Result", "Created", "Last edited time", "date:Claimed at:start".
-- "closed" is Done or Archived. There is no closed-at column, so closed_7d uses "Last edited time" on a closed row as a stand-in and can over-count.
-- Rows with no Agent show as agent NULL. Max chat and Hermes are not Agent options, so they are not graded here.
-- Grade rule (proposal, not yet approved): from closed_7d over opened_7d, hours since the newest claim, and needs_check_empty. Floor is B.
SELECT
  "Agent" AS agent,
  COUNT(*) AS total,
  SUM(CASE WHEN "Status" IN ('Done', 'Archived') THEN 1 ELSE 0 END) AS closed,
  SUM(CASE WHEN "Status" = 'Open' THEN 1 ELSE 0 END) AS open_rows,
  SUM(CASE WHEN datetime("Created") >= datetime('now', '-1 day') THEN 1 ELSE 0 END) AS opened_1d,
  SUM(CASE WHEN datetime("Created") >= datetime('now', '-7 day') THEN 1 ELSE 0 END) AS opened_7d,
  SUM(CASE WHEN "Status" IN ('Done', 'Archived') AND datetime("Last edited time") >= datetime('now', '-1 day') THEN 1 ELSE 0 END) AS closed_1d,
  SUM(CASE WHEN "Status" IN ('Done', 'Archived') AND datetime("Last edited time") >= datetime('now', '-7 day') THEN 1 ELSE 0 END) AS closed_7d,
  SUM(CASE WHEN "Status" = 'Needs check' AND ("Result" IS NULL OR "Result" = '') THEN 1 ELSE 0 END) AS needs_check_empty,
  MIN(CASE WHEN "Status" = 'Open' THEN datetime("Created") END) AS oldest_open_created,
  MAX(datetime("date:Claimed at:start")) AS newest_claim
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
GROUP BY "Agent"
ORDER BY total DESC;
