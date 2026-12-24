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


def run_query(rows):
    """rows: (status, result text, created hours ago, edited hours ago, urgent). Returns dict rows."""
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" TEXT, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, '
               '"Agent" TEXT, "Created" TEXT, "Last edited time" TEXT, "Result" TEXT, url TEXT)' % TABLE)
    for i, row in enumerate(rows):
        status, result, created, edited, urgent = tuple(row) + (720, 0, False)[len(row) - 2:]
        db.execute('INSERT INTO "%s" VALUES (?,?,?,?,?, ?, ?, ?, ?)' % TABLE,
                   ("ORD-%d" % i, "o", status, "__YES__" if urgent else "__NO__", "Desktop coordinator",
                    ago(created, fmt="%Y-%m-%d %H:%M:%SZ"), ago(edited), result, "u%d" % i))
    with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
        cur = db.execute(f.read())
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

    def test_a_day_with_no_time_counts_as_the_start_of_that_day(self):
        today = "[Worker 1] %s moved from the Mac" % NOW.strftime("%Y-%m-%d")
        self.assertFalse(flagged("Blocked", today))
        if NOW.hour >= 2:
            self.assertTrue(flagged("Open", today))
        yesterday = "[Worker 1] %s moved" % (NOW - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertTrue(flagged("Open", yesterday))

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

    def test_columns_are_the_verified_ones(self):
        with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
            sql = f.read()
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        used = set(re.findall(r'"([^"]+)"', body)) - {TABLE}
        self.assertLessEqual(used, {"Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Result"})
        self.assertNotIn("RECURSIVE", body.upper())  # Notion's SQL refuses it (checked live 2026-12-24)


if __name__ == "__main__":
    unittest.main()
