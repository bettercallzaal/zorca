"""Tests for scripts/grader/grade-queue (ORD-2229). Standard library only."""
import importlib.machinery
import importlib.util
import io
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("grade_queue", os.path.join(HERE, "grade-queue"))
_spec = importlib.util.spec_from_loader("grade_queue", _loader)
gq = importlib.util.module_from_spec(_spec)
_loader.exec_module(gq)

NOW = "2026-12-13T00:00:00Z"
H1 = "a" * 40
H2 = "b" * 40


def pr(num, head=H1, branch="mac/x", body="", comments=None, draft=False, title="t"):
    return {"repo": "o/r", "number": num, "headRefOid": head, "isDraft": draft, "title": title,
            "updatedAt": "2026-12-12T23:00:00Z", "comments": comments or [],
            "headRefName": branch, "body": body}


def verdict(sha, word="CLEAN", at="2026-12-12T23:30:00Z"):
    return {"body": "VERDICT: %s at %s (x)" % (word, sha), "createdAt": at}


def run_queue(prs, run=None):
    out, err = io.StringIO(), io.StringIO()
    path = os.path.join(HERE, "_fixture_tmp.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(prs, f)
    try:
        rc = gq.main(["--from-json", path, "--now", NOW], run=run, out=out, err=err)
    finally:
        os.remove(path)
    return rc, (json.loads(out.getvalue()) if out.getvalue() else None), err.getvalue()


class LaneTests(unittest.TestCase):
    def test_lanes(self):
        self.assertEqual(gq.lane_of("desktop/ord-1", ""), "desktop")
        self.assertEqual(gq.lane_of("ord-2054-x", "Author lane: Desktop coordinator"), "desktop")
        self.assertEqual(gq.lane_of("mac/ord-1", ""), "mac")
        self.assertEqual(gq.lane_of("feat/x", "[Orca orchestrator, Mac] built"), "mac")
        self.assertEqual(gq.lane_of("feat/x", ""), "unknown")
        self.assertEqual(gq.lane_of("desktop/x", "Author lane: Mac"), "unknown")
        self.assertEqual(gq.lane_of("ws/x", "", {"login": "ZAODEVZ"}), "outside")
        self.assertEqual(gq.lane_of("ws/x", "", {"login": "bettercallzaal"}), "unknown")
        self.assertEqual(gq.lane_of("ws/x", "", None), "unknown")
        self.assertEqual(gq.lane_of("desktop/x", "", {"login": "ZAODEVZ"}), "desktop")


class QueueTests(unittest.TestCase):
    def test_mac_ungraded_is_graded_here(self):
        rc, res, _ = run_queue([pr(1)])
        self.assertEqual(rc, 1)
        self.assertEqual([e["number"] for e in res["grade"]], [1])
        self.assertEqual(res["grade"][0]["head"], H1)

    def test_desktop_pr_never_graded_here(self):
        rc, res, _ = run_queue([pr(2, branch="desktop/ord-2229")])
        self.assertEqual(rc, 0)
        self.assertEqual(res["grade"], [])
        self.assertEqual([e["number"] for e in res["to_mac"]], [2])

    def test_unknown_lane_goes_to_ask(self):
        rc, res, _ = run_queue([pr(3, branch="feat/x")])
        self.assertEqual(rc, 0)
        self.assertEqual([e["number"] for e in res["ask"]], [3])

    def test_outside_author_is_graded_here(self):
        p = pr(9, branch="ws/songchainn-signal")
        p["author"] = {"login": "ZAODEVZ"}
        rc, res, _ = run_queue([p])
        self.assertEqual(rc, 1)
        self.assertEqual([e["number"] for e in res["grade"]], [9])
        self.assertEqual(res["grade"][0]["lane"], "outside")

    def test_clean_at_head_and_draft_left_out(self):
        rc, res, _ = run_queue([pr(4, comments=[verdict(H1)]), pr(5, draft=True)])
        self.assertEqual(rc, 0)
        self.assertEqual(res["grade"] + res["to_mac"] + res["ask"], [])

    def test_verdict_on_old_head_needs_regrade(self):
        rc, res, _ = run_queue([pr(6, head=H2, comments=[verdict(H1, "NEEDS_WORK")])])
        self.assertEqual(rc, 1)
        self.assertEqual(res["grade"][0]["state"], "NEEDS_REGRADE")

    def test_three_verdicts_in_24h_is_capped(self):
        old = [verdict(H1, "NEEDS_WORK", "2026-12-12T2%d:00:00Z" % i) for i in (1, 2, 3)]
        rc, res, _ = run_queue([pr(7, head=H2, comments=old)])
        self.assertEqual(rc, 0)
        self.assertEqual([e["number"] for e in res["capped"]], [7])

    def test_lane_read_from_gh_when_missing(self):
        p = pr(8)
        del p["headRefName"], p["body"]
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            return 0, json.dumps({"headRefName": "mac/y", "body": ""})
        rc, res, _ = run_queue([p], run=run)
        self.assertEqual(rc, 1)
        self.assertIn("headRefName,body,author", calls[0])

    def test_empty_is_not_clean(self):
        rc, res, err = run_queue([])
        self.assertEqual(rc, 2)
        self.assertIn("not a clean bill", err)


if __name__ == "__main__":
    unittest.main()
