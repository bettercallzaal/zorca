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
TARGET = os.environ.get("GRADE_DROP_TARGET", os.path.join(HERE, "grade-drop"))
_loader = importlib.machinery.SourceFileLoader("grade_drop", TARGET)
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
    return {"repo": "acme/widgets", "number": number, "head": head, "dispatched_at": ago(age),
            "pane": "grader", "author_id": "session:builder", "proposer_id": "session:proposer",
            "reviewer_id": "session:grader", "author_login": "builder",
            "proposer_login": "proposer", "reviewer_login": "grader"}


def pr(number=1, head=HEAD, state="OPEN", comments=None):
    return {"repo": "acme/widgets", "number": number, "headRefOid": head, "state": state,
            "author": {"login": "builder"}, "comments": comments or []}


def verdict(sha=HEAD, v="CLEAN", login="grader", reviewer_id="session:grader"):
    return {"body": "VERDICT: %s at %s (checks ran)\nReviewer-ID: %s" % (v, sha, reviewer_id),
            "createdAt": ago(1), "author": {"login": login}}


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

    def test_verdict_from_before_dispatch_does_not_answer(self):
        old = verdict()
        old["createdAt"] = ago(3 * 24 * 60)
        rc, res, _ = run_main([rec(60)], [pr(comments=[old])])
        self.assertEqual(rc, 1)
        self.assertEqual(res["flagged"][0]["number"], 1)

    def test_preexisting_needs_work_survives_same_head_redispatch(self):
        old = verdict(v="NEEDS_WORK")
        old["createdAt"] = ago(3 * 24 * 60)
        rc, res, _ = run_main([rec(60)], [pr(comments=[old])])
        self.assertEqual(rc, 0)
        self.assertEqual(res["answered"], 1)

    def test_older_malformed_dispatch_does_not_mask_newer_valid_record(self):
        older = rec(500)
        older["head"] = HEAD[:12]
        rc, res, _ = run_main([older, rec(5)], [pr()])
        self.assertEqual(rc, 0)
        self.assertEqual(res["unreadable"], [])
        self.assertEqual(res["young"], 1)

    def test_flagged_record_reports_full_head_sha(self):
        rc, res, _ = run_main([rec(16)], [pr()])
        self.assertEqual(rc, 1)
        self.assertEqual(res["flagged"][0]["head"], HEAD)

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

    def test_short_sha_in_record_is_unreadable(self):
        rc, res, _ = run_main([rec(60, head=HEAD[:8])], [pr()])
        self.assertEqual(rc, 2)

    def test_short_sha_verdict_does_not_answer(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(HEAD[:10])])])
        self.assertEqual(rc, 1)

    def test_other_reviewer_comment_does_not_answer(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(login="other")])])
        self.assertEqual(rc, 1)

    def test_wrong_reviewer_session_marker_does_not_answer(self):
        rc, res, _ = run_main([rec(60)], [pr(comments=[verdict(reviewer_id="session:someone-else")])])
        self.assertEqual(rc, 1)

    def test_verdict_after_first_line_does_not_answer(self):
        comment = verdict()
        comment["body"] = "A summary before the verdict\n" + comment["body"]
        rc, res, _ = run_main([rec(60)], [pr(comments=[comment])])
        self.assertEqual(rc, 1)

    def test_reviewer_same_as_proposer_is_unreadable(self):
        r = rec(60)
        r["reviewer_id"] = r["proposer_id"]
        rc, res, _ = run_main([r], [pr()])
        self.assertEqual(rc, 2)

    def test_author_and_proposer_session_must_be_distinct(self):
        r = rec(60)
        r["author_id"] = r["proposer_id"]
        rc, _, _ = run_main([r], [pr()])
        self.assertEqual(rc, 2)

    def test_reviewer_account_same_as_pr_author_is_unreadable(self):
        r = rec(60)
        r["reviewer_login"] = "builder"
        rc, res, _ = run_main([r], [pr()])
        self.assertEqual(rc, 2)

    def test_reviewer_account_same_as_proposer_is_unreadable(self):
        r = rec(60)
        r["reviewer_login"] = r["proposer_login"]
        rc, res, _ = run_main([r], [pr()])
        self.assertEqual(rc, 2)

    def test_recorded_author_must_match_pr_author(self):
        r = rec(60)
        r["author_login"] = "someone-else"
        rc, res, _ = run_main([r], [pr()])
        self.assertEqual(rc, 2)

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
