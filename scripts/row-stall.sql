-- Row stall check (ORD-1951, ORD-2234): rows sitting in one status too long.
-- No binding. Returns up to 100 rows past their limit, Urgent first and then the longest-waiting first, so a backlog can never starve the stalest rows. "Agent" is the owner to wake.
-- total = how many rows are past their limit in all. If total is more than the rows you got, the list is cut: handle them and run it again, never read 100 as the whole backlog.
-- Columns checked against the live Agent orders schema on 2026-12-24: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Result".
-- Age is time since the newest dated line in "Result", not since the last edit (ORD-2234, Zaal 24 Dec 2026:
-- tidying a row is an edit, and it used to hide the row from this check).
-- A dated line holds a UTC time written as 2026-12-24T15:04 or 2026-12-24 15:04 (seconds and Z may follow), or just
-- the day, 2026-12-24. A day with no time counts as the start of that day. A time later than now is not counted.
-- Notion's SQL has no recursion, so the text is searched for each of the last 25 clock hours. When one hour holds
-- two dated lines, the one that comes first in the text is used.
-- A row with no readable date from the last 25 hours goes by "Created", and last_line says 'none'. Such a row is
-- flagged as soon as it is older than its limit: no readable date is never read as fine.
-- Limits: Open 1 hour, Claimed 1 hour, Doing 6 hours, Needs check 2 hours, Blocked 24 hours. No limit may pass 24
-- hours without more hours being added to the list below.
-- Owner rule: if "Agent" is Zaal, add one line to Waiting on Zaal instead of waking an agent.
WITH hours AS (
  SELECT '-0 hours' AS back
  UNION ALL SELECT '-1 hours'
  UNION ALL SELECT '-2 hours'
  UNION ALL SELECT '-3 hours'
  UNION ALL SELECT '-4 hours'
  UNION ALL SELECT '-5 hours'
  UNION ALL SELECT '-6 hours'
  UNION ALL SELECT '-7 hours'
  UNION ALL SELECT '-8 hours'
  UNION ALL SELECT '-9 hours'
  UNION ALL SELECT '-10 hours'
  UNION ALL SELECT '-11 hours'
  UNION ALL SELECT '-12 hours'
  UNION ALL SELECT '-13 hours'
  UNION ALL SELECT '-14 hours'
  UNION ALL SELECT '-15 hours'
  UNION ALL SELECT '-16 hours'
  UNION ALL SELECT '-17 hours'
  UNION ALL SELECT '-18 hours'
  UNION ALL SELECT '-19 hours'
  UNION ALL SELECT '-20 hours'
  UNION ALL SELECT '-21 hours'
  UNION ALL SELECT '-22 hours'
  UNION ALL SELECT '-23 hours'
  UNION ALL SELECT '-24 hours'
),
marks AS (
  SELECT strftime('%Y-%m-%dT%H:', 'now', back) AS mark FROM hours
  UNION ALL
  SELECT strftime('%Y-%m-%d %H:', 'now', back) FROM hours
),
live AS (
  SELECT "Order ID", "Order", "Status", "Urgent", "Agent", url, datetime("Created") AS made,
         COALESCE("Result", '') AS res
  FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
  WHERE "Status" IN ('Open', 'Claimed', 'Doing', 'Needs check', 'Blocked')
),
cand AS (
  SELECT url, made AS at, 0 AS dated FROM live WHERE made IS NOT NULL
  UNION ALL
  SELECT live.url, datetime(substr(live.res, instr(live.res, marks.mark), 16)), 1
  FROM live JOIN marks ON instr(live.res, marks.mark) > 0
  UNION ALL
  SELECT url, datetime('now', 'start of day'), 1 FROM live
  WHERE instr(res, strftime('%Y-%m-%d', 'now')) > 0
),
newest AS (
  SELECT url, MAX(at) AS since, MAX(CASE WHEN dated = 1 THEN at END) AS last_line
  FROM cand
  WHERE at IS NOT NULL AND at <= datetime('now')
  GROUP BY url
)
SELECT live."Order ID", live."Order", live."Status", live."Urgent", live."Agent", live.url,
       COALESCE(newest.last_line, 'none') AS last_line, COUNT(*) OVER () AS total
FROM live LEFT JOIN newest ON newest.url = live.url
WHERE newest.since IS NULL
   OR (live."Status" = 'Open'        AND newest.since < datetime('now', '-1 hour'))
   OR (live."Status" = 'Claimed'     AND newest.since < datetime('now', '-1 hour'))
   OR (live."Status" = 'Doing'       AND newest.since < datetime('now', '-6 hours'))
   OR (live."Status" = 'Needs check' AND newest.since < datetime('now', '-2 hours'))
   OR (live."Status" = 'Blocked'     AND newest.since < datetime('now', '-24 hours'))
ORDER BY live."Urgent" DESC, newest.since ASC
LIMIT 100;
