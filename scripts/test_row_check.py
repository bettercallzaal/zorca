#!/usr/bin/env python3
"""Tests for scripts/row-check.sql. Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_row_check.py -v

The query runs against an in-memory SQLite table named like the collection.
No network. Row data is synthetic.
"""
import os
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
A = "Desktop coordinator"


def run_query(rows):
    """rows: (order_id, status, agent, zaals_answer, quick_answer). Returns {id: problem}."""
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" INTEGER, "Status" TEXT, "Agent" TEXT, '
               '"Zaal\'s answer" TEXT, "Quick answer" TEXT, url TEXT)' % TABLE)
    for r in rows:
        db.execute('INSERT INTO "%s" VALUES (?,?,?,?,?,?)' % TABLE, r + ("u%d" % r[0],))
    with open(os.path.join(HERE, "row-check.sql"), encoding="utf-8") as f:
        sql = f.read()
    return {r[0]: r[3] for r in db.execute(sql)}


class RowCheck(unittest.TestCase):
    def test_no_status(self):
        self.assertEqual(run_query([(1, None, A, None, None)]), {1: "NO_STATUS"})
        self.assertEqual(run_query([(2, "", A, None, None)]), {2: "NO_STATUS"})

    def test_no_status_wins_over_no_agent(self):
        self.assertEqual(run_query([(3, None, None, None, None)]), {3: "NO_STATUS"})

    def test_no_agent_on_live_rows_only(self):
        for st in ("Open", "Claimed", "Doing", "Needs check", "Blocked"):
            self.assertEqual(run_query([(4, st, None, None, None)]), {4: "NO_AGENT"}, st)
            self.assertEqual(run_query([(5, st, "", None, None)]), {5: "NO_AGENT"}, st)
        for st in ("Done", "Archived"):
            self.assertEqual(run_query([(6, st, None, None, None)]), {}, st)

    def test_answered_but_open(self):
        self.assertEqual(run_query([(7, "Open", A, "go", None)]), {7: "ANSWERED"})
        self.assertEqual(run_query([(8, "Blocked", A, None, "Yes")]), {8: "ANSWERED"})
        self.assertEqual(run_query([(9, "Open", A, "", "")]), {})

    def test_answered_elsewhere_not_flagged(self):
        for st in ("Claimed", "Doing", "Needs check", "Done", "Archived"):
            self.assertEqual(run_query([(10, st, A, "go", "Yes")]), {}, st)

    def test_clean_rows_pass(self):
        self.assertEqual(run_query([(11, "Open", A, None, None), (12, "Doing", "Orca orchestrator", None, None)]), {})

    def test_never_ordered_by_age(self):
        with open(os.path.join(HERE, "row-check.sql"), encoding="utf-8") as f:
            sql = f.read()
        order = sql[sql.index("ORDER BY"):]
        for word in ("Created", "Last edited", "datetime"):
            self.assertNotIn(word, order)

    def test_capped(self):
        rows = [(i, "Open", A, "go", None) for i in range(150)]
        self.assertEqual(len(run_query(rows)), 100)


if __name__ == "__main__":
    unittest.main()
