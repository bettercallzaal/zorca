#!/usr/bin/env python3
"""[IMan] lane rows stay out of the normal, urgent and Quick answer queries (ORD-2180).

Run from the repo root:  python3 -m unittest scripts/test_iman_rows_excluded.py -v

Each query runs against an in-memory SQLite table named like the collection.
No network. Row data is synthetic.
"""
import os
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
AGENT = "Desktop coordinator"

LANE_TITLES = [
    "[IMan] OPEN LANE: docs",
    "[IMan] CLOSE LANE: docs",
    "[IMan] OPEN LANE: two words",  # bad name: nothing may act on it
    "[IMan] CLOSE LANE:foo",
    "[IMan] OPEN LANE:",
]
OTHER_TITLES = ["Fix the docs", "[IMan] review the docs", "Note on [IMan] OPEN LANE: docs", None]


def titles(script):
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" INTEGER, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, "Agent" TEXT, '
               '"Created" TEXT, "Last edited time" TEXT, "Quick answer" TEXT, url TEXT)' % TABLE)
    for oid, title in enumerate(LANE_TITLES + OTHER_TITLES):
        db.execute('INSERT INTO "%s" VALUES (?, ?, \'Open\', \'__YES__\', ?, datetime(\'now\'), datetime(\'now\'), '
                   '\'Yes\', \'u\')' % TABLE, (oid, title, AGENT))
    with open(os.path.join(HERE, script), encoding="utf-8") as f:
        cur = db.execute(f.read(), (AGENT,))
    col = [d[0] for d in cur.description].index("Order")
    return sorted(str(row[col]) for row in cur)


class ImanRowsExcluded(unittest.TestCase):
    def check(self, script):
        self.assertEqual(titles(script), sorted(str(t) for t in OTHER_TITLES))

    def test_open_rows(self):
        self.check("open-rows.sql")

    def test_urgent_check(self):
        self.check("urgent-check.sql")

    def test_quick_answers(self):
        self.check("quick-answers.sql")


if __name__ == "__main__":
    unittest.main()
