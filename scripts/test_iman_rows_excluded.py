#!/usr/bin/env python3
"""[IMan] lane rows (ORD-2180): the Desktop's normal, urgent and Quick answer queries leave them out,
and scripts/iman-lanes.sql lists every one of them, so none is left with nobody.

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


def run(script, rows, params=()):
    """rows: (title, agent, kind, who, status). Returns the query's rows as dicts."""
    db = sqlite3.connect(":memory:")
    db.execute('CREATE TABLE "%s" ("Order ID" INTEGER, "Order" TEXT, "Status" TEXT, "Urgent" TEXT, "Agent" TEXT, '
               '"Kind" TEXT, "Who" TEXT, "Details" TEXT, "Created" TEXT, "Last edited time" TEXT, '
               '"Quick answer" TEXT, url TEXT)' % TABLE)
    for oid, (title, agent, kind, who, status) in enumerate(rows):
        db.execute('INSERT INTO "%s" VALUES (?, ?, ?, \'__YES__\', ?, ?, ?, \'brief\', datetime(\'now\'), '
                   'datetime(\'now\'), \'Yes\', \'u\')' % TABLE, (oid, title, status, agent, kind, who))
    with open(os.path.join(HERE, script), encoding="utf-8") as f:
        cur = db.execute(f.read(), params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur]


def lane(title, agent=AGENT, kind="Lane", who="IMan + agent", status="Open"):
    return (title, agent, kind, who, status)


def titles(script, agent=AGENT):
    rows = [lane(t, agent=agent) for t in LANE_TITLES + OTHER_TITLES]
    return sorted(str(row["Order"]) for row in run(script, rows, (agent,)))


class ImanRowsExcluded(unittest.TestCase):
    def check(self, script):
        self.assertEqual(titles(script), sorted(str(t) for t in OTHER_TITLES))
        # Another agent's row with a lane title is not the lane query's, so its own queries keep it.
        self.assertEqual(titles(script, "Orca orchestrator"),
                         sorted(str(t) for t in LANE_TITLES + OTHER_TITLES))

    def test_open_rows(self):
        self.check("open-rows.sql")

    def test_urgent_check(self):
        self.check("urgent-check.sql")

    def test_quick_answers(self):
        self.check("quick-answers.sql")


class ImanLanesQuery(unittest.TestCase):
    def problems(self, rows):
        return {row["Order"]: row["Problem"] for row in run("iman-lanes.sql", rows)}

    def test_good_rows_have_no_problem(self):
        good = ["[IMan] OPEN LANE: docs", "[IMan] CLOSE LANE: docs", "[IMan] OPEN LANE: 9-a",
                "[IMan] OPEN LANE: " + "a" * 40]
        self.assertEqual(self.problems([lane(t) for t in good]), {t: None for t in good})

    def test_bad_names_are_listed_with_a_problem(self):
        bad = ["[IMan] OPEN LANE:", "[IMan] OPEN LANE:foo", "[IMan] CLOSE LANE:foo", "[IMan] OPEN LANE: ",
               "[IMan] OPEN LANE:  docs", "[IMan] OPEN LANE: two words", "[IMan] CLOSE LANE: -x",
               "[IMan] OPEN LANE: it's", "[IMan] CLOSE LANE: a_b", "[IMan] OPEN LANE: " + "a" * 41]
        self.assertEqual(self.problems([lane(t) for t in bad]), {t: "bad lane name" for t in bad})

    def test_wrong_or_empty_kind_and_who_are_listed_with_a_problem(self):
        rows = [lane("[IMan] OPEN LANE: a", kind=None), lane("[IMan] OPEN LANE: b", kind="Task"),
                lane("[IMan] CLOSE LANE: c", who=None), lane("[IMan] CLOSE LANE: d", who="Zaal")]
        self.assertEqual(self.problems(rows), {
            "[IMan] OPEN LANE: a": "Kind is not Lane", "[IMan] OPEN LANE: b": "Kind is not Lane",
            "[IMan] CLOSE LANE: c": "Who is not IMan + agent", "[IMan] CLOSE LANE: d": "Who is not IMan + agent"})

    def test_other_rows_are_not_listed(self):
        rows = [lane(t) for t in OTHER_TITLES]
        rows.append(lane("[IMan] OPEN LANE: mac", agent="Orca orchestrator"))
        rows += [lane("[IMan] OPEN LANE: s", status=s) for s in ("Claimed", "Doing", "Blocked", "Done")]
        self.assertEqual(self.problems(rows), {})

    def test_every_open_desktop_row_has_exactly_one_reader(self):
        rows = []
        for n, title in enumerate(LANE_TITLES + OTHER_TITLES):
            for kind in ("Lane", None):
                for who in ("IMan + agent", None):
                    rows.append(lane(title, kind=kind, who=who))
        for start in range(0, len(rows), 20):
            batch = rows[start:start + 20]
            seen = [r["Order"] for r in run("open-rows.sql", batch, (AGENT,))]
            seen += [r["Order"] for r in run("iman-lanes.sql", batch)]
            self.assertEqual(sorted(map(str, seen)), sorted(str(r[0]) for r in batch))


class CoordinatorPointer(unittest.TestCase):
    def test_coordinator_role_runs_the_lane_query(self):
        with open(os.path.join(HERE, "..", "roles", "coordinator.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("scripts/iman-lanes.sql", text)
        self.assertIn("roles/iman-lanes.md", text)


if __name__ == "__main__":
    unittest.main()
