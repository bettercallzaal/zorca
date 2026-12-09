#!/usr/bin/env python3
"""Tests for scripts/watcher/grade-drop. Standard library only, no network.

Run from the repo root:  python3 -m unittest scripts/watcher/test_grade_drop.py -v
"""
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("grade_drop", os.path.join(HERE, "grade-drop"))
_spec = importlib.util.spec_from_loader("grade_drop", _loader)
G = importlib.util.module_from_spec(_spec)
_loader.exec_module(G)

HEAD = "aaaa1111bbbb2222cccc3333dddd4444eeee5555"
OTHER = "9999888877776666555544443333222211110000"
NOW = "2026-12-09T12:00:00Z"


def ago(minutes):
    t = G.PS.parse_time(NOW) - datetime.timedelta(minutes=minutes)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def rec(age, number=1, head=HEAD):
    return {"repo": "acme/widgets", "number": number, "head": head, "dispatched_at": ago(age), "pane": "grader"}


def pr(number=1, head=HEAD, state="OPEN", comments=None):
    return {"repo": "acme/widgets", "number": number, "headRefOid": head, "state": state, "comments": comments or []}


def verdict(sha=HEAD, v="CLEAN", login="bettercallzaal"):
    return {"body": "VERDICT: %s at %s (checks ran)" % (v, sha), "createdAt": ago(1), "author": {"login": login}}


def run_main(recs, prs, *extra):
    paths = []
    for data in (recs, prs):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(data, f)
        f.close()
        paths.append(f.name)
    out, err = io.StringIO(), io.StringIO()
    try:
        rc = G.main(["--dispatches", paths[0], "--prs", paths[1], "--now", NOW] + list(extra), out=out, err=err)
    finally:
        for p in paths:
            os.unlink(p)
    return rc, (json.loads(out.getvalue()) if out.getvalue() else None), err.getvalue()


class GradeDropTests(unittest.TestCase):
    def test_no_verdict_after_16_minutes_is_flagged(self):
        rc, res, _ = run_main([rec(16)], [pr()])
        self.assertEqual(rc, 1)
        self.assertEqual(res["flagged"][0]["number"], 1)
        self.assertEqual(res["flagged"][0]["age_minutes"], 16)

    def test_exactly_15_minutes_is_not_flagged(self):
        rc, res, _ = run_main([rec(15)], [pr()])
        self.assertEqual(rc, 0)
        self.assertEqual(res["young"], 1)

    def test_verdict_at_head_answers(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict()])])
        self.assertEqual(rc, 0)
        self.assertEqual(res["answered"], 1)

    def test_needs_work_verdict_also_answers(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(v="NEEDS_WORK")])])
        self.assertEqual(res["answered"], 1)

    def test_verdict_at_other_head_does_not_answer(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(OTHER)])])
        self.assertEqual(rc, 1)

    def test_verdict_from_another_account_does_not_answer(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(login="stranger")])])
        self.assertEqual(rc, 1)

    def test_verdict_with_no_author_does_not_answer(self):
        c = verdict()
        del c["author"]
        rc, res, _ = run_main([rec(60)], [pr(comments=[c])])
        self.assertEqual(rc, 1)

    def test_sentence_mentioning_clean_does_not_answer(self):
        c = {"body": "this looks CLEAN to me at %s" % HEAD, "createdAt": ago(1)}
        rc, res, _ = run_main([rec(60)], [pr(comments=[c])])
        self.assertEqual(rc, 1)

    def test_moved_head_is_superseded(self):
        rc, res, _ = run_main([rec(60)], [pr(head=OTHER)])
        self.assertEqual(rc, 0)
        self.assertEqual(res["superseded"], 1)

    def test_closed_pr_is_superseded(self):
        rc, res, _ = run_main([rec(60)], [pr(state="MERGED")])
        self.assertEqual(res["superseded"], 1)

    def test_short_sha_in_record_matches(self):
        rc, res, _ = run_main([rec(60, head=HEAD[:8])], [pr(comments=[verdict(HEAD[:10])])])
        self.assertEqual(res["answered"], 1)

    def test_missing_pr_is_unreadable_not_clean(self):
        rc, res, _ = run_main([rec(60, 1), rec(60, 2)], [pr(2, comments=[verdict()])])
        self.assertEqual(res["unreadable"][0]["number"], 1)
        self.assertEqual(rc, 0)

    def test_bad_dispatched_at_is_unreadable(self):
        r = rec(60)
        r["dispatched_at"] = "yesterday"
        rc, res, _ = run_main([r, rec(60, 2)], [pr(), pr(2)])
        self.assertEqual(len(res["unreadable"]), 1)
        self.assertEqual(res["flagged"][0]["number"], 2)

    def test_empty_records_cannot_run(self):
        rc, res, err = run_main([], [pr()])
        self.assertEqual(rc, 2)

    def test_all_unreadable_cannot_run(self):
        rc, res, err = run_main([rec(60)], [])
        self.assertEqual(rc, 2)

    def test_gh_path_uses_pr_view(self):
        calls = []

        def fake(cmd, timeout):
            calls.append(cmd)
            return 0, json.dumps(pr(comments=[]))
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump([rec(30)], f)
        f.close()
        out = io.StringIO()
        try:
            rc = G.main(["--dispatches", f.name, "--now", NOW], run=fake, which=lambda n: "gh", out=out, err=io.StringIO())
        finally:
            os.unlink(f.name)
        self.assertEqual(rc, 1)
        self.assertEqual(calls[0][:3], ["gh", "pr", "view"])


if __name__ == "__main__":
    unittest.main()
