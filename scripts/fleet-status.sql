-- Fleet status (live) page, rewritten every hour at the same URL (ORD-2279).
-- Page: https://app.notion.com/p/434074f5adac8160a2a9cf76adf6d0e7
-- Agent orders table: collection://41f074f5-adac-813b-98fe-000b6b8e7180
-- Error Log table: collection://41e074f5-adac-81aa-b828-000be9ad25dc
-- Run each query on its own (the Notion SQL tool rejects very long inputs).
-- First line of the page: "updated <time from date> by <machine>".
-- Done windows use "Last edited time", so a later edit to an old Done row moves it forward.

-- Q1: live orders by status and urgent, idle buckets, cleanup left (live and created over 7 days ago).
SELECT 'status' AS k, "Status" AS a, "Urgent" AS b, COUNT(*) AS c
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" NOT IN ('Done', 'Archived') GROUP BY 2, 3
UNION ALL
SELECT 'idle',
  CASE WHEN julianday('now') - julianday("Last edited time") >= 7 THEN '7+'
       WHEN julianday('now') - julianday("Last edited time") >= 3 THEN '3-7'
       WHEN julianday('now') - julianday("Last edited time") >= 1 THEN '1-3'
       ELSE 'under1' END, '', COUNT(*)
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" NOT IN ('Done', 'Archived') GROUP BY 2
UNION ALL
SELECT 'old_live', "Status", '', COUNT(*)
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" NOT IN ('Done', 'Archived')
  AND julianday('now') - julianday("Created") > 7 GROUP BY 2;

-- Q2: made vs done per agent, 24 hours and 1 to 7 days.
SELECT 'made' AS k, COALESCE("Agent", 'none') AS a,
  CASE WHEN julianday('now') - julianday("Created") <= 1 THEN '24h' ELSE '1to7d' END AS b, COUNT(*) AS c
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE julianday('now') - julianday("Created") <= 7 GROUP BY 2, 3
UNION ALL
SELECT 'done', COALESCE("Agent", 'none'),
  CASE WHEN julianday('now') - julianday("Last edited time") <= 1 THEN '24h' ELSE '1to7d' END, COUNT(*)
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" = 'Done' AND julianday('now') - julianday("Last edited time") <= 7 GROUP BY 2, 3;

-- Q3: Done quality in the last 24 hours (proof link, made in 7 days, Project set), and Blocked by Who and Tier.
-- Blocked on Zaal = Tier 'C: needs Zaal' plus Who containing Zaal.
SELECT 'done24q' AS k,
  CASE WHEN "Result" LIKE '%http%' THEN 'link' ELSE 'nolink' END AS a,
  CASE WHEN julianday('now') - julianday("Created") <= 7 THEN 'new' ELSE 'old' END AS b,
  CASE WHEN "Project" IS NULL OR "Project" = '' THEN 'noproj' ELSE 'proj' END AS d, COUNT(*) AS c
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" = 'Done' AND julianday('now') - julianday("Last edited time") <= 1 GROUP BY 2, 3, 4
UNION ALL
SELECT 'blocked', COALESCE("Who", ''), COALESCE("Tier", ''), '', COUNT(*)
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE "Status" = 'Blocked' GROUP BY 2, 3;

-- Q4: Error Log, new in 24 hours, open (open, logged, Proposed), Enforced, total.
SELECT 'new24h' AS k, COUNT(*) AS c FROM "collection://41e074f5-adac-81aa-b828-000be9ad25dc"
WHERE julianday('now') - julianday(createdTime) <= 1
UNION ALL
SELECT 'open', COUNT(*) FROM "collection://41e074f5-adac-81aa-b828-000be9ad25dc"
WHERE "Status" IN ('open', 'logged', 'Proposed')
UNION ALL
SELECT 'enforced', COUNT(*) FROM "collection://41e074f5-adac-81aa-b828-000be9ad25dc"
WHERE "Status" = 'Enforced'
UNION ALL
SELECT 'total', COUNT(*) FROM "collection://41e074f5-adac-81aa-b828-000be9ad25dc";
