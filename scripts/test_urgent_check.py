#!/usr/bin/env python3
"""Tests for scripts/urgent-check.sql (ORD-2234). Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_urgent_check.py -v

The query runs against an in-memory SQLite table named like the collection.
No network. Row data is made up.
"""
import os
import re
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
AGENT = "Desktop coordinator"


def run_query(rows):
    """rows: (id, status, urgent, created_hours_ago, agent). Returns (id, total) pairs."""
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" INTEGER, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, '
               '"Agent" TEXT, "Created" TEXT, url TEXT)' % TABLE)
    for oid, status, urgent, created, agent in rows:
        db.execute('INSERT INTO "%s" VALUES (?, ?, ?, ?, ?, datetime(\'now\', ?), ?)' % TABLE,
                   (oid, "o", status, "__YES__" if urgent else "__NO__", agent, "-%d hours" % created, "u%d" % oid))
    with open(os.path.join(HERE, "urgent-check.sql"), encoding="utf-8") as f:
        cur = db.execute(f.read(), (AGENT,))
    cols = [d[0] for d in cur.description]
    return [(r[cols.index("Order ID")], r[cols.index("total")]) for r in cur]


class UrgentCheck(unittest.TestCase):
    def test_rows_older_than_24_hours_are_not_skipped(self):
        got = run_query([(1, "Open", True, 2, AGENT), (2, "Open", True, 30, AGENT), (3, "Open", True, 24 * 40, AGENT)])
        self.assertEqual(got, [(1, 3), (2, 3), (3, 3)])

    def test_only_my_open_urgent_rows(self):
        got = run_query([(1, "Open", False, 2, AGENT), (2, "Doing", True, 2, AGENT),
                         (3, "Open", True, 2, "Orca orchestrator"), (4, "Open", True, 900, AGENT)])
        self.assertEqual(got, [(4, 1)])

    def test_total_says_when_the_list_is_cut(self):
        got = run_query([(i, "Open", True, 100 + i, AGENT) for i in range(52)])
        self.assertEqual(len(got), 20)
        self.assertEqual({total for _, total in got}, {52})
        self.assertEqual(got[0][0], 0)  # newest first

    def test_nothing_urgent_is_an_empty_list(self):
        self.assertEqual(run_query([(1, "Open", False, 2, AGENT)]), [])

    def test_columns_are_the_verified_ones(self):
        with open(os.path.join(HERE, "urgent-check.sql"), encoding="utf-8") as f:
            sql = f.read()
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        used = set(re.findall(r'"([^"]+)"', body)) - {TABLE}
        self.assertLessEqual(used, {"Order ID", "Order", "Status", "Urgent", "Agent", "Created"})


if __name__ == "__main__":
    unittest.main()
