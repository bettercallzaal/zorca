-- Morning fleet stats (ORD-2233). The first block of the morning brief on the day page, before Zaal's 5 AM block.
-- Zaal, 21:23 Dec 12: "that exact same stat, over the span of the day before, so I get a review of the whole day and the night."
-- Two queries, both run against the Agent orders data source with no parameters. Run each one separately.
-- Columns checked against the live Agent orders schema on 2026-12-13: "Agent", "Status", "Created", "Last edited time".
--
-- Limits, say them in the brief when they matter:
-- - Windows are fixed in UTC for Eastern Standard Time (UTC-5): DAY is 05:00 to 22:00 ET yesterday = 10:00Z yesterday to 03:00Z today;
--   NIGHT is 22:00 to 05:00 ET = 03:00Z to 10:00Z today. During daylight time (UTC-4) they run one hour late. Run the query after 10:00Z
--   for a complete NIGHT; an earlier run shows the night so far.
-- - "Done" is the row's Status now, for rows created in the window. There is no closed-at column, so "took" is "Last edited time"
--   minus "Created", which can only over-state the time.
-- - Machine comes from "Agent": Orca orchestrator = Mac, Desktop coordinator = Desktop, anything else = Other. The "Machine" column is
--   empty on almost every row. 310 Mac rows were moved to Desktop coordinator on Dec 13 (ORD-2315), so older windows lean Desktop.
-- - PREV_DAY and PREV_NIGHT are the same windows one day earlier, for the one-line trend: is the created-vs-done gap closing or growing.

-- Query 1: per window and machine.
WITH w AS (
  SELECT 'DAY' AS win, 1 AS ord, datetime(date('now', '-1 day'), '+10 hours') AS s, datetime(date('now'), '+3 hours') AS e
  UNION ALL SELECT 'NIGHT', 2, datetime(date('now'), '+3 hours'), datetime(date('now'), '+10 hours')
  UNION ALL SELECT 'PREV_DAY', 3, datetime(date('now', '-2 day'), '+10 hours'), datetime(date('now', '-1 day'), '+3 hours')
  UNION ALL SELECT 'PREV_NIGHT', 4, datetime(date('now', '-1 day'), '+3 hours'), datetime(date('now', '-1 day'), '+10 hours')
),
o AS (
  SELECT
    CASE "Agent" WHEN 'Orca orchestrator' THEN 'Mac' WHEN 'Desktop coordinator' THEN 'Desktop' ELSE 'Other' END AS machine,
    "Status" AS st,
    datetime("Created") AS c,
    datetime("Last edited time") AS le
  FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
)
SELECT
  w.win,
  w.s AS window_start_utc,
  o.machine,
  COUNT(*) AS created,
  SUM(CASE WHEN o.st = 'Done' THEN 1 ELSE 0 END) AS done,
  ROUND(100.0 * SUM(CASE WHEN o.st = 'Done' THEN 1 ELSE 0 END) / COUNT(*)) AS done_pct_of_created,
  SUM(CASE WHEN o.st = 'Done' AND (julianday(o.le) - julianday(o.c)) * 24 < 2 THEN 1 ELSE 0 END) AS done_under_2h,
  SUM(CASE WHEN o.st = 'Done' AND (julianday(o.le) - julianday(o.c)) < 1 THEN 1 ELSE 0 END) AS done_under_1d
FROM w JOIN o ON o.c >= w.s AND o.c < w.e
GROUP BY w.win, w.ord, w.s, o.machine
ORDER BY w.ord, o.machine;

-- Query 2: the whole board now.
-- Baseline from Zaal's ask (21:22 Dec 12): 2,232 total, 873 Done, 346 Archived, 1,013 live; last 7 days 485 created, 124 done;
-- idle 897 over 1 day, 741 over 3 days, 101 over 7 days.
SELECT
  COUNT(*) AS total,
  SUM(CASE WHEN "Status" = 'Done' THEN 1 ELSE 0 END) AS done,
  SUM(CASE WHEN "Status" = 'Archived' THEN 1 ELSE 0 END) AS archived,
  SUM(CASE WHEN "Status" NOT IN ('Done', 'Archived') THEN 1 ELSE 0 END) AS live,
  SUM(CASE WHEN "Status" NOT IN ('Done', 'Archived') AND datetime("Last edited time") < datetime('now', '-1 day') THEN 1 ELSE 0 END) AS live_idle_1d,
  SUM(CASE WHEN "Status" NOT IN ('Done', 'Archived') AND datetime("Last edited time") < datetime('now', '-3 day') THEN 1 ELSE 0 END) AS live_idle_3d,
  SUM(CASE WHEN "Status" NOT IN ('Done', 'Archived') AND datetime("Last edited time") < datetime('now', '-7 day') THEN 1 ELSE 0 END) AS live_idle_7d,
  SUM(CASE WHEN "Status" = 'Doing' AND datetime("Last edited time") < datetime('now', '-60 minutes') THEN 1 ELSE 0 END) AS doing_no_edit_60m,
  SUM(CASE WHEN datetime("Created") >= datetime('now', '-7 day') THEN 1 ELSE 0 END) AS created_7d,
  SUM(CASE WHEN "Status" = 'Done' AND datetime("Last edited time") >= datetime('now', '-7 day') THEN 1 ELSE 0 END) AS done_edited_7d
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180";
