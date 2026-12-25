-- Row stall check (ORD-1951, ORD-2234): rows sitting in one status too long.
-- No binding. Returns up to 100 rows past their limit. "Agent" is the owner to wake.
-- Order: by status first (Doing, Claimed, Needs check, Open, Blocked), then Urgent, then the longest-waiting. The
-- rows an owner can be woken for come first, and old Blocked rows can no longer push them off the list.
-- total = how many rows are past their limit in all. status_total = how many of them have this row's status.
-- If total is more than the rows you got, the list is cut: handle them and run it again, never read 100 as the
-- whole backlog. A status whose rows you got fewer of than its status_total is the one that was cut. A whole
-- status can also be missing from a cut list (Blocked comes last), and then no row carries its status_total:
-- only total shows that cut, so look at total first.
-- Columns checked against the live Agent orders schema on 2026-12-25: url, "Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Result",
-- "date:Claimed at:start", "date:Claimed at:is_datetime".
-- Age is time since the newest dated line in "Result", not since the last edit (ORD-2234, Zaal 24 Dec 2026:
-- tidying a row is an edit, and it used to hide the row from this check).
-- A status change: the board has no status-change time (schema read 2026-12-25), and "Last edited time" cannot
-- stand in for one because a tidy moves it too. The one safe signal is "Claimed at", which the rules tell a lane
-- to write when it takes a row (the query cannot see who wrote it or why). When it holds a time (not a bare day),
-- that time counts like a dated line, in every status: the
-- row has changed status at or after it. So a row claimed a few minutes ago with no dated line yet is not flagged.
-- NOT covered, because nothing on the board says when it happened: a row moved to Needs check, Blocked or back to
-- Open with no new dated line and no fresh claim. It is flagged at once if its last dated line (or its Created
-- time) is already past the new status's limit. Write a dated line when you change a status.
-- A dated line holds a time in one of these forms. Only a time in the hours searched is looked for. For the UTC
-- form those are the current UTC clock hour and the 24 before it (24 hours back and the minutes past the hour).
-- For the board form they are those and one hour more (25 hours back and the minutes past the hour).
--   UTC:    2026-12-24T15:04 or 2026-12-24 15:04 (seconds and Z may follow). Read to the minute. This form is
--           always read as UTC: the same text written in local time (15:04 meant as Eastern) is read five (in
--           summer four) hours too early, so a fresh row can be flagged. Write this form in UTC only.
--   Board:  3:17 PM ET Thu Dec 24      the board's own form: 12-hour clock, ET, then the day
--           14:31 ET Wed Dec 23        24-hour clock (two digits for the hour); here, and only here, EST in
--                                      winter time or EDT in summer time is read in place of ET
--           Thu Dec 24, 1:11 PM ET     the day, a comma, then the time ("about" may stand before the time)
--           when the day follows the time it may also be written 24 Dec; the weekday may be left out
--   NOT read, so such a line is not a dated line: the 12-hour clock with EST or EDT (3:17 PM EST), a 12-hour
--   time with a zero in front (03:17 PM ET), lowercase am or pm, a time with seconds, a comma after the weekday
--   when the day follows the time (3:17 PM ET Thu, Dec 24), the day written 24 Dec when it stands before the
--   time (Thu 24 Dec, 1:11 PM ET), and "Dec 02" ("Dec 2" and "02 Dec" are read). A
--   board time is read only when a space stands before it or it is the very start of Result: straight after a
--   line break, a tab, "<br />" or "[" it is not read. These lean toward flagging.
--   The day number is matched whole: on Dec 2, "Dec 22" and "12 Dec" are other days ("02 Dec" is still Dec 2).
--   ET is New York time: UTC-4 from the second Sunday of March 07:00 UTC to the first Sunday of November
--   06:00 UTC, else UTC-5. The offset is worked out for each of the hours, so on a clock-change day a line
--   written before the change is read with the offset it was written in. One case is left on the autumn day
--   and it leans toward hiding, by one hour: 1:00 to 1:59 AM happens twice, and a line that says "ET" (not EDT
--   or EST) in that hour is read as the second one once that second time has come.
-- A day with no time (2026-12-24, or Thu Dec 24) is NOT counted as activity: "due 2026-12-24" in an old line
-- must not hide a stalled row. A time later than now is not counted.
-- LEANS TOWARD HIDING: a clock time that is not
-- an activity stamp (a deadline, a meeting time: "ship by 3:47 PM ET Thu Dec 24", "blocked until 2026-12-24
-- 02:00") counts as activity once it has passed, and can hide a stalled row for up to one limit after that
-- time (1 hour Open or Claimed, 2 Needs check, 6 Doing, 24 Blocked). After that the row is flagged again.
-- The query cannot tell a deadline from a stamp. Write a deadline as a day with no time.
-- ALSO LEANS TOWARD HIDING: the board form carries no year. A year written after the day is not read, and the
-- weekday is not checked. So a board line from an earlier year whose day and clock time fall in the hours
-- searched is read as this year's, and it can hide a stalled row in the same way. The UTC form has its year.
-- Notion's SQL has no recursion, so the text is searched for each of the clock hours named above. For the UTC
-- form, when one hour holds two dated lines written the same way (both with T, or both with a space), only the
-- one that comes first in the text is read. For the board form, a row is
-- searched only if its text names one of the days those hours fall on, then for each clock hour, then for the
-- minutes of an hour that was found; when the same clock time is written twice in the same words (3:17 PM ET
-- and again 3:17 PM ET), only the first is read. These
-- lean toward flagging. (Searching every row for every minute was stopped by Notion as too slow.) That first
-- day search matches the day as plain text, so it can let in a row that names another day; such a row is only
-- searched, and the whole-number day check further down decides.
-- A row with no readable time in the hours searched goes by "Created", or by "Claimed at" when that holds a
-- newer time, and last_line says 'none'. Such a row is flagged as soon as that time is past its limit: a row is
-- never passed as fine because no time could be read.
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
digits AS (
  SELECT 0 AS n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4
  UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL SELECT 8 UNION ALL SELECT 9
),
tens AS (
  SELECT n AS t FROM digits WHERE n < 6
),
offs AS (
  SELECT back,
         CASE WHEN datetime('now', back) >= datetime(date(strftime('%Y', 'now', back) || '-03-08', 'weekday 0'), '+7 hours')
               AND datetime('now', back) <  datetime(date(strftime('%Y', 'now', back) || '-11-01', 'weekday 0'), '+6 hours')
              THEN -4 ELSE -5 END AS off
  FROM (SELECT back FROM hours UNION ALL SELECT '-25 hours')
),
ethours AS (
  SELECT strftime('%Y-%m-%d %H:', 'now', back) AS utc_hour, off,
         CAST(strftime('%H', 'now', back, off || ' hours') AS INTEGER) AS h24,
         strftime('%H', 'now', back, off || ' hours') AS hh,
         substr('JanFebMarAprMayJunJulAugSepOctNovDec',
                CAST(strftime('%m', 'now', back, off || ' hours') AS INTEGER) * 3 - 2, 3) AS mon,
         CAST(strftime('%d', 'now', back, off || ' hours') AS INTEGER) AS day
  FROM offs
),
board AS (
  SELECT utc_hour, ' ' || ((h24 + 11) % 12 + 1) || ':' AS pre, CASE WHEN h24 < 12 THEN ' AM ET' ELSE ' PM ET' END AS post,
         mon || ' ' || day AS md, day || ' ' || mon AS dm
  FROM ethours
  UNION ALL
  SELECT utc_hour, ' ' || hh || ':', ' ET', mon || ' ' || day, day || ' ' || mon FROM ethours
  UNION ALL
  SELECT utc_hour, ' ' || hh || ':', CASE WHEN off = -4 THEN ' EDT' ELSE ' EST' END, mon || ' ' || day, day || ' ' || mon
  FROM ethours
),
live AS (
  SELECT "Order ID", "Order", "Status", "Urgent", "Agent", url, datetime("Created") AS made,
         CASE WHEN "date:Claimed at:is_datetime" = 1 THEN datetime("date:Claimed at:start") END AS claimed,
         COALESCE("Result", '') AS res
  FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
  WHERE "Status" IN ('Open', 'Claimed', 'Doing', 'Needs check', 'Blocked')
),
recent AS (
  SELECT url, ' ' || res AS txt FROM live
  WHERE EXISTS (SELECT 1 FROM ethours
                WHERE instr(live.res, ethours.mon || ' ' || ethours.day) > 0
                   OR instr(live.res, ethours.day || ' ' || ethours.mon) > 0)
),
hit AS (
  SELECT recent.url, recent.txt, board.utc_hour, board.pre, board.post, board.md, board.dm
  FROM recent CROSS JOIN board
  WHERE instr(recent.txt, board.post) > 0 AND instr(recent.txt, board.pre) > 0
),
hit10 AS (
  SELECT hit.url, hit.txt, hit.utc_hour, hit.pre || tens.t AS pre, hit.post, hit.md, hit.dm
  FROM hit CROSS JOIN tens
  WHERE instr(hit.txt, hit.pre || tens.t) > 0
),
found AS (
  SELECT hit10.url, hit10.txt, datetime(hit10.utc_hour || substr(hit10.pre, -1) || digits.n || ':00') AS at, hit10.md, hit10.dm,
         instr(hit10.txt, hit10.pre || digits.n || hit10.post) AS pos, length(hit10.pre || digits.n || hit10.post) AS len
  FROM hit10 CROSS JOIN digits
  WHERE instr(hit10.txt, hit10.pre || digits.n || hit10.post) > 0
),
near AS (
  SELECT url, at, md, dm, substr(txt, pos + len, 12) AS aft,
         substr(txt, CASE WHEN pos > 14 THEN pos - 14 ELSE 1 END, CASE WHEN pos > 14 THEN 14 ELSE pos - 1 END) AS bef
  FROM found
),
spot AS (
  SELECT url, at, md, aft, bef, instr(substr(aft, 1, 11), md) AS pm, instr(substr(aft, 1, 11), dm) AS pd
  FROM near
),
cand AS (
  SELECT url, made AS at, 0 AS dated FROM live WHERE made IS NOT NULL
  UNION ALL
  SELECT url, claimed, 0 FROM live WHERE claimed IS NOT NULL
  UNION ALL
  SELECT live.url, datetime(substr(live.res, instr(live.res, marks.mark), 16)), 1
  FROM live JOIN marks ON instr(live.res, marks.mark) > 0
  UNION ALL
  SELECT url, at, 1 FROM spot
  WHERE (pm > 0 AND substr(aft, pm + length(md), 1) NOT BETWEEN '0' AND '9')
     OR pd = 1
     OR (pd > 1 AND substr(aft, pd - 1, 1) NOT BETWEEN '0' AND '9')
     OR (pd = 2 AND substr(aft, 1, 1) = '0')
     OR (pd > 2 AND substr(aft, pd - 1, 1) = '0' AND substr(aft, pd - 2, 1) NOT BETWEEN '0' AND '9')
     OR instr(bef, md || ',') > 0
),
newest AS (
  SELECT url, MAX(at) AS since, MAX(CASE WHEN dated = 1 THEN at END) AS last_line
  FROM cand
  WHERE at IS NOT NULL AND at <= datetime('now')
  GROUP BY url
)
SELECT live."Order ID", live."Order", live."Status", live."Urgent", live."Agent", live.url,
       COALESCE(newest.last_line, 'none') AS last_line, COUNT(*) OVER () AS total,
       COUNT(*) OVER (PARTITION BY live."Status") AS status_total
FROM live LEFT JOIN newest ON newest.url = live.url
WHERE newest.since IS NULL
   OR (live."Status" = 'Open'        AND newest.since < datetime('now', '-1 hour'))
   OR (live."Status" = 'Claimed'     AND newest.since < datetime('now', '-1 hour'))
   OR (live."Status" = 'Doing'       AND newest.since < datetime('now', '-6 hours'))
   OR (live."Status" = 'Needs check' AND newest.since < datetime('now', '-2 hours'))
   OR (live."Status" = 'Blocked'     AND newest.since < datetime('now', '-24 hours'))
ORDER BY CASE live."Status" WHEN 'Doing' THEN 1 WHEN 'Claimed' THEN 2 WHEN 'Needs check' THEN 3
                             WHEN 'Open' THEN 4 ELSE 5 END,
         live."Urgent" DESC, newest.since ASC
LIMIT 100;
