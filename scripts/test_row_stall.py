#!/usr/bin/env python3
"""Tests for scripts/row-stall.sql. Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_row_stall.py -v

The query runs against an in-memory SQLite table named like the collection.
No network. Row data is made up.
"""
import datetime as dt
import os
import re
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
NOW = dt.datetime.now(dt.timezone.utc)


def ago(hours=0, minutes=0, fmt="%Y-%m-%dT%H:%M:%SZ"):
    return (NOW - dt.timedelta(hours=hours, minutes=minutes)).strftime(fmt)


def run_query(rows, now=None):
    """rows: (status, result text, created hours ago, edited hours ago, urgent, claimed at). Returns dict rows.

    claimed at: None, or the text Notion would hold, such as "2026-12-24T21:08:00.000Z". A value of 10
    characters is a bare day (is_datetime 0).

    now: a UTC time such as "2026-12-25 05:10:00". The file's own 'now' is then that time, and "Created" is
    30 days before it. This is how midnight, a new month, a new year and summer time are tested.
    """
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" TEXT, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, '
               '"Agent" TEXT, "Created" TEXT, "Last edited time" TEXT, "Result" TEXT, url TEXT, '
               '"date:Claimed at:start" TEXT, "date:Claimed at:is_datetime" INTEGER)' % TABLE)
    for i, row in enumerate(rows):
        status, result, created, edited, urgent, claimed = tuple(row) + (720, 0, False, None)[len(row) - 2:]
        db.execute('INSERT INTO "%s" VALUES (?,?,?,?,?, ?, ?, ?, ?, ?, ?)' % TABLE,
                   ("ORD-%d" % i, "o", status, "__YES__" if urgent else "__NO__", "Desktop coordinator",
                    "2000-01-01 00:00:00Z" if now else ago(created, fmt="%Y-%m-%d %H:%M:%SZ"), ago(edited), result,
                    "u%d" % i, claimed, None if claimed is None else int(len(claimed) > 10)))
    with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
        sql = f.read()
    if now:
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        assert "'now'" in body and "current_" not in body.lower()
        sql = body.replace("'now'", "'%s'" % now)
    cur = db.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur]


def flagged(status, result, created=720, edited=0):
    return bool(run_query([(status, result, created, edited)]))


def line(hours=0, minutes=0, fmt="%Y-%m-%dT%H:%M:%SZ"):
    return "[Worker 1, Desktop] %s did a thing" % ago(hours, minutes, fmt)


class RowStall(unittest.TestCase):
    def test_limits_go_by_the_last_dated_result_line(self):
        cases = [("Open", 2, True), ("Open", 0, False),
                 ("Claimed", 2, True), ("Claimed", 0, False), ("Doing", 5, False), ("Doing", 7, True),
                 ("Needs check", 3, True), ("Needs check", 1, False),
                 ("Blocked", 22, False), ("Blocked", 26, True)]
        for status, hours, want in cases:
            self.assertEqual(flagged(status, line(hours, 5)), want, "%s %dh" % (status, hours))

    def test_a_fresh_edit_does_not_hide_a_stalled_row(self):
        # Edited a minute ago (a tidy), but the last dated Result line is 9 hours old.
        self.assertTrue(flagged("Doing", line(9), edited=0))
        self.assertTrue(flagged("Open", line(3), edited=0))

    def test_an_old_edit_does_not_flag_a_row_with_a_fresh_line(self):
        self.assertFalse(flagged("Doing", line(1), edited=200))

    def test_no_readable_date_is_stalled_not_fine(self):
        for result in (None, "", "worked on it, looks good", "13:41 UTC Sun 13 Dec. Read the PR.",
                       "done 24/12/2026 15:04", "2026-99-99T99:99 nonsense"):
            got = run_query([("Doing", result)])
            self.assertEqual(len(got), 1, result)
            self.assertEqual(got[0]["last_line"], "none", result)

    def test_a_new_row_with_no_line_yet_goes_by_created(self):
        self.assertFalse(flagged("Open", None, created=0))
        self.assertTrue(flagged("Open", None, created=2))

    def test_the_newest_of_several_lines_counts(self):
        both = line(30) + "<br />" + line(2) + "<br />" + line(50)
        self.assertFalse(flagged("Doing", both))
        self.assertTrue(flagged("Needs check", both.replace(line(2), line(4))))

    def test_other_date_shapes(self):
        self.assertFalse(flagged("Doing", line(2, fmt="%Y-%m-%d %H:%M UTC")))
        self.assertFalse(flagged("Doing", line(2, fmt="%Y-%m-%dT%H:%M")))
        self.assertTrue(flagged("Doing", line(8, fmt="%Y-%m-%d %H:%M UTC")))

    def test_a_day_with_no_time_is_not_activity(self):
        # The review's made-up row: an old Blocked row whose Result says "due <today>" was not flagged that day.
        for text in ("old line; due %s" % NOW.strftime("%Y-%m-%d"), "[Worker 1] %s moved" % NOW.strftime("%Y-%m-%d")):
            for status in ("Blocked", "Open", "Doing"):
                got = run_query([(status, text)])
                self.assertEqual([r["last_line"] for r in got], ["none"], (status, text))
        for text in ("[Mac orchestrator, Mac] Thu Dec 24. The split is done", "[Desktop Lead] Thu Dec 24: seven done"):
            got = run_query([("Blocked", text)], now="2026-12-24 20:00:00")
            self.assertEqual([r["last_line"] for r in got], ["none"], text)

    def test_a_time_later_than_now_is_not_counted(self):
        future = "[Worker 1] %s planned" % (NOW + dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertTrue(flagged("Doing", future))
        self.assertTrue(flagged("Doing", "due 2031-01-01T10:00:00Z"))

    def test_done_never_flagged(self):
        self.assertEqual(run_query([("Done", None), ("Archived", None)]), [])

    def test_total_says_when_the_list_is_cut(self):
        got = run_query([("Doing", None)] * 130)
        self.assertEqual(len(got), 100)
        self.assertEqual({r["total"] for r in got}, {130})
        self.assertEqual(run_query([("Doing", None)] * 3)[0]["total"], 3)

    def test_urgent_first_then_longest_waiting(self):
        got = run_query([("Doing", line(8)), ("Doing", line(20)), ("Doing", line(7), 720, 0, True)])
        self.assertEqual([r["Order ID"] for r in got], ["ORD-2", "ORD-1", "ORD-0"])

    def test_status_comes_first_then_urgent_then_longest_waiting(self):
        rows = [("Blocked", None, 900, 0, True), ("Open", None, 800), ("Needs check", None, 700),
                ("Claimed", None, 600), ("Doing", None, 50), ("Doing", None, 500), ("Doing", None, 10, 0, True),
                ("Open", None, 5, 0, True), ("Blocked", None, 950)]
        got = run_query(rows)
        self.assertEqual([(r["Status"], r["Order ID"]) for r in got], [
            ("Doing", "ORD-6"), ("Doing", "ORD-5"), ("Doing", "ORD-4"), ("Claimed", "ORD-3"),
            ("Needs check", "ORD-2"), ("Open", "ORD-7"), ("Open", "ORD-1"), ("Blocked", "ORD-0"), ("Blocked", "ORD-8")])

    def test_old_blocked_rows_cannot_hide_the_rows_an_owner_can_be_woken_for(self):
        # Live on 24 Dec: 72 of the 100 rows were Blocked, 1 was Doing and no Claimed row showed.
        rows = [("Blocked", None, 2000 + i, 0, True) for i in range(120)]
        rows += [("Doing", None, 30), ("Claimed", None, 3), ("Needs check", None, 4), ("Open", None, 2)]
        got = run_query(rows)
        self.assertEqual(len(got), 100)
        self.assertEqual([r["Status"] for r in got[:4]], ["Doing", "Claimed", "Needs check", "Open"])
        self.assertEqual({r["total"] for r in got}, {124})

    def test_status_total_says_which_status_was_cut(self):
        rows = [("Doing", None)] * 3 + [("Claimed", None)] * 2 + [("Open", None)] * 60 + [("Blocked", None)] * 70
        got = run_query(rows)
        self.assertEqual(len(got), 100)
        self.assertEqual({(r["Status"], r["status_total"]) for r in got},
                         {("Doing", 3), ("Claimed", 2), ("Open", 60), ("Blocked", 70)})
        self.assertEqual(sum(1 for r in got if r["Status"] == "Blocked"), 35)  # 35 of 70: this is the cut one
        self.assertEqual({r["total"] for r in got}, {135})


class StatusChange(unittest.TestCase):
    """Review problem 2: a row that just changed status. "Claimed at" is the only safe signal on the board."""

    NOW = "2026-12-24 21:10:00"

    def one(self, status, result, claimed):
        got = run_query([(status, result, 720, 0, False, claimed)], now=self.NOW)
        return (True, got[0]["last_line"]) if got else (False, None)

    def test_a_row_claimed_minutes_ago_with_no_dated_line_is_not_flagged(self):
        # created 26 years before "now", claimed two minutes ago, nothing written in Result yet
        self.assertEqual(self.one("Claimed", None, "2026-12-24T21:08:00.000Z"), (False, None))
        self.assertEqual(self.one("Claimed", "taking this one", "2026-12-24T16:08:00.000-05:00"), (False, None))
        self.assertEqual(self.one("Doing", None, "2026-12-24T16:00:00.000Z"), (False, None))  # 5 h 10 min
        # an old dated line does not undo a fresh claim
        self.assertEqual(self.one("Claimed", "[A] 9:41 AM ET Wed Dec 23. x", "2026-12-24T21:08:00.000Z"), (False, None))

    def test_a_claim_past_the_limit_is_flagged_and_is_not_a_dated_line(self):
        self.assertEqual(self.one("Claimed", None, "2026-12-24T20:05:00.000Z"), (True, "none"))  # 65 minutes
        self.assertEqual(self.one("Doing", None, "2026-12-24T15:00:00.000Z"), (True, "none"))  # 6 h 10 min
        self.assertEqual(self.one("Claimed", "[A] 2:41 PM ET Thu Dec 24. x", "2026-12-24T20:05:00.000Z"),
                         (True, "2026-12-24 19:41:00"))

    def test_a_bare_day_or_a_time_later_than_now_in_claimed_at_does_not_count(self):
        self.assertEqual(self.one("Claimed", None, "2026-12-24"), (True, "none"))
        self.assertEqual(self.one("Claimed", None, "2026-12-25"), (True, "none"))
        self.assertEqual(self.one("Claimed", None, "2026-12-24T23:00:00.000Z"), (True, "none"))
        self.assertEqual(self.one("Claimed", None, None), (True, "none"))

    def test_a_fresh_claim_holds_in_every_status(self):
        old_line = "[A] 1:05 PM ET Thu Dec 24. x"  # 3 h 5 min before now
        for status in ("Open", "Needs check", "Blocked", "Doing"):
            self.assertEqual(self.one(status, old_line, "2026-12-24T20:40:00.000Z"), (False, None), status)

    def test_the_stated_limit_a_status_change_with_no_dated_line_and_no_fresh_claim(self):
        # The board has no status-change time. A row moved to Needs check a minute ago whose last dated line is
        # 3 hours old, claimed 4 hours ago, is flagged at once. The file's header and the role files say so.
        got = self.one("Needs check", "[A] 1:05 PM ET Thu Dec 24. x", "2026-12-24T17:00:00.000Z")
        self.assertEqual(got, (True, "2026-12-24 18:05:00"))
        with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
            self.assertIn("NOT covered", f.read())

    def test_an_edit_still_does_not_count(self):
        got = run_query([("Doing", line(9), 720, 0, False, None)])  # edited now, line 9 hours old, never claimed
        self.assertEqual(len(got), 1)


def last(status, result, now):
    """(flagged, last_line) for one made-up row at a pinned UTC time."""
    got = run_query([(status, result)], now=now)
    return (True, got[0]["last_line"]) if got else (False, None)


class BoardForm(unittest.TestCase):
    """The board's own way of writing a time: "3:17 PM ET Thu Dec 24" (ORD-2234, review blocker 2)."""

    def test_the_board_form_is_read_to_the_minute(self):
        now = "2026-12-24 21:10:00"  # 4:10 PM ET Thu Dec 24
        text = "[Mac ZOE lane, Mac] 3:17 PM ET Thu Dec 24 (from date). Did a thing."
        self.assertEqual(last("Open", text, now), (False, None))  # 53 minutes ago
        self.assertEqual(last("Open", text, "2026-12-24 21:18:00"), (True, "2026-12-24 20:17:00"))  # 61 minutes
        self.assertEqual(last("Doing", text, "2026-12-25 02:16:00"), (False, None))  # 5 h 59 min
        self.assertEqual(last("Doing", text, "2026-12-25 02:18:00"), (True, "2026-12-24 20:17:00"))

    def test_close_variants_found_in_live_rows(self):
        now = "2026-12-24 23:30:00"  # 6:30 PM ET Thu Dec 24
        for text, want in (
                ("[Mac orchestrator, Mac] 12:53 AM ET Thu Dec 24 2026. Mac", "2026-12-24 05:53:00"),
                ("[Desktop coordinator] 11:14 AM ET Thu Dec 24, free", "2026-12-24 16:14:00"),
                ("[Dream Loops lane, Desktop] 8:59 AM ET Thu Dec 24: order", "2026-12-24 13:59:00"),
                ("[Mac orchestrator, Mac] 12:00 PM ET Thu Dec 24. The", "2026-12-24 17:00:00"),
                ("[Mac orchestrator, Mac] Thu Dec 24, 1:11 PM ET. The split", "2026-12-24 18:11:00"),
                ("[Mac orchestrator, Mac] Thu Dec 24, about 1:10 PM ET. 5 of", "2026-12-24 18:10:00"),
                ("[Mac orchestrator, Mac] 14:31 ET Thu Dec 24: tested", "2026-12-24 19:31:00"),
                ("[Mac orchestrator, Mac] 09:02 EST Thu Dec 24: tested", "2026-12-24 14:02:00"),
                ("[Desktop] 08:10 EST Thu 24 Dec (date)", "2026-12-24 13:10:00"),
                ("[Desktop] 10:42 EST 24 Dec (date) step 4", "2026-12-24 15:42:00"),
                ("3:17 PM ET Thu Dec 24", "2026-12-24 20:17:00"),
                ("[Max] 7:02 PM ET Wed Dec 23. Zaal", "2026-12-24 00:02:00")):
            self.assertEqual(last("Blocked", text, "2026-12-25 22:00:00")[1], "none", text)  # out of the 25 hours
            got = run_query([("Needs check", text)], now=now)
            self.assertEqual([r["last_line"] for r in got], [want], text)

    def test_the_newest_of_several_board_lines_counts_wherever_it_stands(self):
        now = "2026-12-24 21:10:00"
        top = "[A] 3:55 PM ET Thu Dec 24. new<br />[A] 9:41 AM ET Thu Dec 24. old<br />[A] 6:49 PM ET Wed Dec 23. older"
        bottom = "[A] 6:49 PM ET Wed Dec 23. older<br />[A] 9:41 AM ET Thu Dec 24. old<br />[A] 3:55 PM ET Thu Dec 24. new"
        for text in (top, bottom):
            self.assertEqual(last("Open", text, now), (False, None), text)
            self.assertEqual(last("Open", text, "2026-12-24 22:10:00"), (True, "2026-12-24 20:55:00"), text)

    def test_a_board_line_and_a_utc_line_together(self):
        now = "2026-12-24 21:10:00"
        self.assertEqual(last("Needs check", "[W] 2026-12-24T20:40:00Z x<br />[M] 9:41 AM ET Thu Dec 24. y", now), (False, None))
        self.assertEqual(last("Needs check", "[W] 2026-12-24T14:40:00Z x<br />[M] 3:41 PM ET Thu Dec 24. y", now), (False, None))
        self.assertEqual(last("Needs check", "[W] 2026-12-24T14:40:00Z x<br />[M] 9:41 AM ET Thu Dec 24. y", now)[0], True)

    def test_midnight_in_et(self):
        now = "2026-12-25 05:10:00"  # 12:10 AM ET Fri Dec 25
        self.assertEqual(last("Open", "[A] 11:55 PM ET Thu Dec 24. x", now), (False, None))
        self.assertEqual(last("Open", "[A] 12:05 AM ET Fri Dec 25. x", now), (False, None))
        self.assertEqual(last("Open", "[A] 10:05 PM ET Thu Dec 24. x", now), (True, "2026-12-25 03:05:00"))
        # 12:05 AM on Thursday was a day ago, not five minutes ago
        self.assertEqual(last("Open", "[A] 12:05 AM ET Thu Dec 24. x", now), (True, "2026-12-24 05:05:00"))
        # ET is still on the 24th while UTC is already on the 25th
        self.assertEqual(last("Open", "[A] 7:30 PM ET Thu Dec 24. x", "2026-12-25 00:40:00"), (False, None))
        self.assertEqual(last("Open", "[A] 7:30 PM ET Thu Dec 24. x", "2026-12-25 01:40:00"), (True, "2026-12-25 00:30:00"))

    def test_a_new_month_and_a_new_year(self):
        now = "2027-01-01 05:30:00"  # 12:30 AM ET Fri Jan 1
        self.assertEqual(last("Open", "[A] 11:40 PM ET Thu Dec 31. x", now), (False, None))
        self.assertEqual(last("Open", "[A] 12:10 AM ET Fri Jan 1. x", now), (False, None))
        self.assertEqual(last("Doing", "[A] 3:00 PM ET Thu Dec 31. x", now), (True, "2026-12-31 20:00:00"))
        now = "2026-12-01 14:00:00"  # 9:00 AM ET Tue Dec 1
        self.assertEqual(last("Open", "[A] 8:30 AM ET Tue Dec 1. x", now), (False, None))
        self.assertEqual(last("Doing", "[A] 9:30 PM ET Mon Nov 30. x", now), (True, "2026-12-01 02:30:00"))

    def test_summer_time(self):
        now = "2026-07-10 18:00:00"  # 2:00 PM ET, which is UTC-4 in July
        self.assertEqual(last("Open", "[A] 1:30 PM ET Fri Jul 10. x", now), (False, None))
        self.assertEqual(last("Needs check", "[A] 11:30 AM ET Fri Jul 10. x", now), (True, "2026-07-10 15:30:00"))
        self.assertEqual(last("Needs check", "[A] 11:30 EDT Fri Jul 10. x", now), (True, "2026-07-10 15:30:00"))
        # the change itself: second Sunday of March 07:00 UTC, first Sunday of November 06:00 UTC
        self.assertEqual(last("Needs check", "[A] 9:00 PM ET Sat Mar 7. x", "2026-03-08 06:59:00")[1], "2026-03-08 02:00:00")
        self.assertEqual(last("Needs check", "[A] 3:30 AM ET Sun Mar 8. x", "2026-03-08 15:00:00")[1], "2026-03-08 07:30:00")
        self.assertEqual(last("Needs check", "[A] 9:00 PM ET Sat Oct 31. x", "2026-11-01 05:59:00")[1], "2026-11-01 01:00:00")
        self.assertEqual(last("Needs check", "[A] 4:00 AM ET Sun Nov 1. x", "2026-11-01 16:00:00")[1], "2026-11-01 09:00:00")

    def test_the_25_hours(self):
        now = "2026-12-24 21:10:00"  # 4:10 PM ET Thu Dec 24
        self.assertEqual(last("Blocked", "[A] 4:30 PM ET Wed Dec 23. x", now), (False, None))  # 23 h 40 min
        self.assertEqual(last("Blocked", "[A] 3:40 PM ET Wed Dec 23. x", now), (True, "2026-12-23 20:40:00"))  # 24 h 30
        self.assertEqual(last("Blocked", "[A] 2:00 PM ET Wed Dec 23. x", now), (True, "none"))  # past the 25 hours

    def test_a_time_later_than_now_is_not_counted(self):
        now = "2026-12-24 19:00:00"  # 2:00 PM ET Thu Dec 24
        self.assertEqual(last("Open", "next check 5:00 PM ET Thu Dec 24", now), (True, "none"))
        # 11:11 PM tonight must not be read as 1:11 PM today
        self.assertEqual(last("Open", "ship by 11:11 PM ET Thu Dec 24", now), (True, "none"))
        self.assertEqual(last("Open", "ship by 12:30 PM ET Fri Dec 25", now), (True, "none"))

    def test_text_that_is_not_a_dated_line(self):
        now = "2026-12-24 21:10:00"
        for text in ("3:17 PM ET", "at 3:17 PM ET. Thu Dec 24 was the day", "3:17 PM Thu Dec 24", "3:17 PM ET Thu Dec 17",
                     "Thu Dec 24. [A] 3:17 PM ET Wed Dec 16", "resets Thu Dec 24 at 5 PM", "13:41 UTC Thu 24 Dec"):
            self.assertEqual(last("Open", text, now), (True, "none"), text)

    def test_the_first_days_of_a_month_match_the_whole_day_number(self):
        # Review problem 1: on Dec 2, "Dec 2" was found inside "Dec 22" and "2 Dec" inside "12 Dec", so a later
        # date with a clock time already past today was read as activity today and hid a stalled row.
        now = "2026-12-02 21:10:00"  # 4:10 PM ET Wed Dec 2
        for text in ("ship by 3:17 PM ET Tue Dec 22", "ship by 3:17 PM ET Dec 20", "3:17 PM ET Tue Dec 29 2026.",
                     "15:17 EST Sat 12 Dec", "15:17 EST 22 Dec (date)", "3:17 PM ET 12 Dec", "15:17 ET Thu 102 Dec"):
            self.assertEqual(last("Open", text, now), (True, "none"), text)
        for text in ("[A] 3:17 PM ET Wed Dec 2. x", "[A] 3:17 PM ET Wed Dec 2 2026: x", "3:17 PM ET Dec 2",
                     "[A] 15:17 EST Wed 2 Dec (date)", "[A] 15:17 EST 2 Dec", "[A] 15:17 EST Wed 02 Dec. x",
                     "[A] 15:17 EST 02 Dec", "[A] Wed Dec 2, 3:17 PM ET. x"):
            self.assertEqual(last("Open", text, now), (False, None), text)  # 53 minutes ago, the real day
            self.assertEqual(last("Open", text, "2026-12-02 21:18:00"), (True, "2026-12-02 20:17:00"), text)
        for now, texts in (("2026-12-01 21:10:00", ("3:17 PM ET Dec 10", "3:17 PM ET Sat Dec 19", "15:17 EST 11 Dec",
                                                    "15:17 EST Thu 31 Dec")),
                           ("2026-12-03 21:10:00", ("3:17 PM ET Wed Dec 30", "3:17 PM ET Dec 31", "15:17 EST 23 Dec")),
                           ("2026-12-09 21:10:00", ("15:17 EST Sat 19 Dec", "15:17 EST 29 Dec"))):
            for text in texts:
                self.assertEqual(last("Open", text, now), (True, "none"), (now, text))

    def test_the_autumn_clock_change_day(self):
        # Review problem 3: the change is Sun Nov 1 2026 at 06:00 UTC (2:00 AM EDT becomes 1:00 AM EST). One offset
        # for all 25 hours read a line written before the change one hour too new.
        after = "2026-11-01 16:00:00"  # 11:00 AM EST
        self.assertEqual(last("Needs check", "[A] 9:00 PM ET Sat Oct 31. x", after)[1], "2026-11-01 01:00:00")
        self.assertEqual(last("Needs check", "[A] 12:30 AM ET Sun Nov 1. x", after)[1], "2026-11-01 04:30:00")
        self.assertEqual(last("Needs check", "[A] 23:30 EDT Sat Oct 31. x", after)[1], "2026-11-01 03:30:00")
        self.assertEqual(last("Needs check", "[A] 4:00 AM ET Sun Nov 1. x", after)[1], "2026-11-01 09:00:00")
        self.assertEqual(last("Needs check", "[A] 03:15 EST Sun Nov 1. x", after)[1], "2026-11-01 08:15:00")
        # the hiding case: 12:30 AM EDT is 6 h 50 min before 6:20 AM EST, past the Doing limit of 6 hours
        self.assertEqual(last("Doing", "[A] 12:30 AM ET Sun Nov 1. x", "2026-11-01 11:20:00"), (True, "2026-11-01 04:30:00"))
        self.assertEqual(last("Doing", "[A] 12:30 AM ET Sun Nov 1. x", "2026-11-01 10:20:00"), (False, None))
        # the hour that happens twice: EDT and EST tell them apart, a bare "ET" is read as the second (stated limit)
        self.assertEqual(last("Needs check", "[A] 01:30 EDT Sun Nov 1. x", after)[1], "2026-11-01 05:30:00")
        self.assertEqual(last("Needs check", "[A] 01:30 EST Sun Nov 1. x", after)[1], "2026-11-01 06:30:00")
        self.assertEqual(last("Needs check", "[A] 1:30 AM ET Sun Nov 1. x", after)[1], "2026-11-01 06:30:00")
        # the day after, the whole window is EST again
        self.assertEqual(last("Blocked", "[A] 9:00 AM ET Sun Nov 1. x", "2026-11-02 13:30:00"), (False, None))
        # spring, Sun Mar 8 2026 at 07:00 UTC: a line from before the change is read in EST
        self.assertEqual(last("Needs check", "[A] 9:00 PM ET Sat Mar 7. x", "2026-03-08 15:00:00")[1], "2026-03-08 02:00:00")
        self.assertEqual(last("Needs check", "[A] 21:00 EST Sat Mar 7. x", "2026-03-08 15:00:00")[1], "2026-03-08 02:00:00")

    def test_columns_are_the_verified_ones(self):
        with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
            sql = f.read()
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        used = set(re.findall(r'"([^"]+)"', body)) - {TABLE}
        self.assertLessEqual(used, {"Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Result",
                                    "date:Claimed at:start", "date:Claimed at:is_datetime"})
        self.assertNotIn("Last edited", body)  # a tidy is an edit: it must never count (Zaal, 24 Dec 2026)
        self.assertNotIn("RECURSIVE", body.upper())  # Notion's SQL refuses it (checked live 2026-12-24)


if __name__ == "__main__":
    unittest.main()
