-- Row stall check (ORD-1951): rows sitting in one status too long.
-- No binding. Returns up to 100 rows past their limit, Urgent first and then the longest-untouched first, so a backlog can never starve the stalest rows. "Agent" is the owner to wake.
-- If exactly 100 rows come back the list may be cut: handle them and run it again, never read 100 as the whole backlog.
-- Columns checked against the live Agent orders schema on 2026-12-06: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Last edited time".
-- Age is time since "Last edited time" (used by the hourly checker query since
-- 2026-12-08). Any edit resets it, so a row with a fresh line on it is not flagged.
-- Limits: Open 1 hour, Claimed 1 hour, Doing 6 hours, Needs check 2 hours, Blocked 24 hours.
-- Owner rule: if "Agent" is Zaal, add one line to Waiting on Zaal instead of waking an agent.
SELECT "Order ID", "Order", "Status", "Urgent", "Agent", url
FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
WHERE ("Status" = 'Open'        AND datetime("Last edited time") < datetime('now', '-1 hour'))
   OR ("Status" = 'Claimed'     AND datetime("Last edited time") < datetime('now', '-1 hour'))
   OR ("Status" = 'Doing'       AND datetime("Last edited time") < datetime('now', '-6 hours'))
   OR ("Status" = 'Needs check' AND datetime("Last edited time") < datetime('now', '-2 hours'))
   OR ("Status" = 'Blocked'     AND datetime("Last edited time") < datetime('now', '-24 hours'))
ORDER BY "Urgent" DESC, datetime("Last edited time") ASC
LIMIT 100;
