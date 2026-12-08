#!/usr/bin/env python3
"""Tests for scripts/row-stall.sql. Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_row_stall.py -v

The query runs against an in-memory SQLite table named like the collection.
No network. Row data is synthetic.
"""
import os
import re
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"


def run_query(rows):
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" TEXT, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, '
               '"Agent" TEXT, "Created" TEXT, "Last edited time" TEXT, url TEXT)' % TABLE)
    for i, (status, hours) in enumerate(rows):
        db.execute('INSERT INTO "%s" VALUES (?,?,?,?,?, datetime(\'now\', \'-30 days\'), datetime(\'now\', ?), ?)' % TABLE,
                   ("ORD-%d" % i, "o", status, "__NO__", "Desktop coordinator", "-%d hours" % hours, "u"))
    with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
        sql = f.read()
    return [r[0] for r in db.execute(sql)]


class RowStall(unittest.TestCase):
    def test_limits(self):
        cases = [("Open", 2, True), ("Open", 0, False),
                 ("Claimed", 2, True), ("Doing", 5, False), ("Doing", 7, True),
                 ("Needs check", 3, True), ("Needs check", 1, False),
                 ("Blocked", 23, False), ("Blocked", 25, True)]
        for status, hours, flagged in cases:
            got = run_query([(status, hours)])
            self.assertEqual(bool(got), flagged, "%s %dh" % (status, hours))

    def test_done_never_flagged(self):
        self.assertEqual(run_query([("Done", 500)]), [])

    def test_columns_are_the_verified_ones(self):
        with open(os.path.join(HERE, "row-stall.sql"), encoding="utf-8") as f:
            sql = f.read()
        body = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))
        used = set(re.findall(r'"([^"]+)"', body)) - {TABLE}
        self.assertLessEqual(used, {"Order ID", "Order", "Status", "Urgent", "Agent", "Created", "Last edited time"})


if __name__ == "__main__":
    unittest.main()
