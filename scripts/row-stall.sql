-- Row stall check (ORD-1951): rows sitting in one status too long.
-- No binding. Returns every row past its limit; "Agent" is the owner to wake.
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
ORDER BY "Urgent" DESC, datetime("Created") ASC
LIMIT 20;
