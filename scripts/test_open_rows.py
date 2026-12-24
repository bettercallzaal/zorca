#!/usr/bin/env python3
"""Tests for scripts/open-rows.sql (ORD-2246). Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_open_rows.py -v

The query runs against an in-memory SQLite table named like the collection.
No network. Row data is synthetic.
"""
import os
import re
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
AGENT = "Desktop coordinator"


def run_all(rows):
    """rows: (id, status, urgent, created_hours_ago, edited_hours_ago, agent)."""
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" INTEGER, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, '
               '"Agent" TEXT, "Created" TEXT, "Last edited time" TEXT, url TEXT)' % TABLE)
    for oid, status, urgent, created, edited, agent in rows:
        db.execute('INSERT INTO "%s" VALUES (?, ?, ?, ?, ?, datetime(\'now\', ?), datetime(\'now\', ?), ?)' % TABLE,
                   (oid, "o", status, "__YES__" if urgent else "__NO__", agent,
                    "-%d hours" % created, "-%d hours" % edited, "u%d" % oid))
    with open(os.path.join(HERE, "open-rows.sql"), encoding="utf-8") as f:
        sql = f.read()
    return list(db.execute(sql, (AGENT,)))


def run_query(rows):
    return [(r[0], r[5]) for r in run_all(rows)]


def totals(rows):
    return [r[6] for r in run_all(rows)]


class OpenRows(unittest.TestCase):
    def test_today_before_backlog(self):
        got = run_query([
            (1, "Open", False, 500, 500, AGENT),   # backlog, oldest
            (2, "Open", False, 100, 100, AGENT),   # backlog, newer
            (3, "Open", False, 2, 2, AGENT),       # today, new
            (4, "Open", True, 900, 72, AGENT),     # today, urgent, edited 3 days ago
            (5, "Open", False, 300, 3, AGENT),     # today, edited recently
        ])
        self.assertEqual(got, [(4, "TODAY"), (3, "TODAY"), (5, "TODAY"), (1, "BACKLOG"), (2, "BACKLOG")])

    def test_urgent_edited_3_days_ago_is_today(self):
        self.assertEqual(run_query([(1, "Open", True, 900, 72, AGENT)]), [(1, "TODAY")])

    def test_urgent_edited_10_days_ago_is_backlog(self):
        # ORD-2347: a stale Urgent row falls to BACKLOG; the flag itself is untouched.
        self.assertEqual(run_query([(1, "Open", True, 900, 240, AGENT)]), [(1, "BACKLOG")])

    def test_not_urgent_created_2h_ago_is_today(self):
        self.assertEqual(run_query([(1, "Open", False, 2, 2, AGENT)]), [(1, "TODAY")])

    def test_stale_urgent_sorts_with_backlog_oldest_first(self):
        got = run_query([
            (1, "Open", True, 400, 240, AGENT),    # stale urgent, newer
            (2, "Open", False, 500, 500, AGENT),   # backlog, oldest
            (3, "Open", False, 2, 2, AGENT),       # today
        ])
        self.assertEqual(got, [(3, "TODAY"), (2, "BACKLOG"), (1, "BACKLOG")])

    def test_only_my_open_rows(self):
        got = run_query([
            (1, "Doing", False, 2, 2, AGENT),
            (2, "Open", False, 2, 2, "Orca orchestrator"),
            (3, "Done", True, 2, 2, AGENT),
            (4, "Open", False, 50, 50, AGENT),
        ])
        self.assertEqual(got, [(4, "BACKLOG")])

    def test_limit_20(self):
        got = run_query([(i, "Open", False, 100 + i, 100 + i, AGENT) for i in range(30)])
        self.assertEqual(len(got), 20)
        self.assertEqual(got[0], (29, "BACKLOG"))

    def test_total_says_when_the_list_is_cut(self):
        # ORD-2234: 20 rows come back, and each one carries the real count, so 20 is never read as all.
        self.assertEqual(totals([(i, "Open", False, 100 + i, 100 + i, AGENT) for i in range(30)]), [30] * 20)
        self.assertEqual(totals([(1, "Open", False, 5, 5, AGENT), (2, "Done", False, 5, 5, AGENT)]), [1])

    def test_columns_are_the_verified_ones(self):
        with open(os.path.join(HERE, "open-rows.sql"), encoding="utf-8") as f:
            sql = f.read()
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        used = set(re.findall(r'"([^"]+)"', body)) - {TABLE}
        self.assertLessEqual(used, {"Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Last edited time"})


if __name__ == "__main__":
    unittest.main()
