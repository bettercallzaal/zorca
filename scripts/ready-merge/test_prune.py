#!/usr/bin/env python3
"""Tests for scripts/ready-merge/prune. No network: gh is injected.

Run: python3 scripts/ready-merge/test_prune.py
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("prune", os.path.join(HERE, "prune"))
_spec = importlib.util.spec_from_loader("prune", _loader)
P = importlib.util.module_from_spec(_spec)
_loader.exec_module(P)

H1 = "a" * 40
H2 = "b" * 40


def line(num, head=H1, repo="acme/widgets"):
    return "READY | %s | https://github.com/%s/pull/%d | %s | zao-merge %s %d --head %s" % (
        repo, repo, num, head, repo, num, head)


def fake(states):
    """states: {number: (state, head) or an exception or an int exit code}."""
    def run(cmd, timeout):
        num = int(cmd[3])
        v = states[num]
        if isinstance(v, Exception):
            raise v
        if isinstance(v, int):
            return v, ""
        comments = v[2] if len(v) > 2 else [{"body": "VERDICT: CLEAN at %s (checks)" % v[1]}]
        return 0, json.dumps({"state": v[0], "headRefOid": v[1], "comments": comments})
    return run


def go(lines, states, which=lambda n: "/usr/bin/gh"):
    out, err = io.StringIO(), io.StringIO()
    rc = P.main([], run=fake(states), which=which, stdin=io.StringIO("\n".join(lines)), out=out, err=err)
    return rc, (json.loads(out.getvalue()) if out.getvalue() else None), err.getvalue()


class PruneTests(unittest.TestCase):
    def test_merged_is_removed(self):
        rc, res, _ = go([line(1)], {1: ("MERGED", H1)})
        self.assertEqual(rc, 1)
        self.assertEqual(res["remove"], [line(1)])

    def test_open_same_head_is_kept(self):
        rc, res, _ = go([line(1)], {1: ("OPEN", H1)})
        self.assertEqual(rc, 0)
        self.assertEqual(res["keep"], [line(1)])
        self.assertEqual(res["remove"], [])

    def test_open_moved_head_is_stale_not_removed(self):
        rc, res, _ = go([line(1)], {1: ("OPEN", H2)})
        self.assertEqual(rc, 0)
        self.assertEqual(res["stale"][0]["reason"], "head moved")
        self.assertEqual(res["remove"], [])

    def test_closed_unmerged_is_stale(self):
        rc, res, _ = go([line(1)], {1: ("CLOSED", H1)})
        self.assertEqual(res["stale"][0]["reason"], "closed without merge")
        self.assertEqual(res["remove"], [])

    def test_mixed_block(self):
        rc, res, _ = go([line(1), line(2), "not a ready line"], {1: ("MERGED", H1), 2: ("OPEN", H1)})
        self.assertEqual(rc, 1)
        self.assertEqual((res["checked"], len(res["remove"]), len(res["keep"])), (2, 1, 1))

    def test_gh_failure_is_unreadable_never_removed(self):
        rc, res, _ = go([line(1), line(2)], {1: 1, 2: ("OPEN", H1)})
        self.assertEqual(res["unreadable"][0]["line"], line(1))
        self.assertEqual(res["remove"], [])

    def test_timeout_is_unreadable(self):
        rc, res, _ = go([line(1), line(2)], {1: subprocess.TimeoutExpired("gh", 1), 2: ("OPEN", H1)})
        self.assertEqual(res["unreadable"][0]["reason"], "pr view timed out")

    def test_malformed_line_is_unreadable(self):
        rc, res, _ = go(["READY | acme/widgets | nonsense", line(2)], {2: ("OPEN", H1)})
        self.assertEqual(len(res["unreadable"]), 1)

    def test_short_head_is_unreadable(self):
        rc, res, _ = go([line(1, head="abc1234"), line(2)], {2: ("OPEN", H1)})
        self.assertEqual(len(res["unreadable"]), 1)

    def test_repo_link_mismatch_is_unreadable(self):
        bad = line(1).replace("pull/1 ", "pull/1 ").replace("https://github.com/acme/widgets", "https://github.com/acme/other")
        rc, res, _ = go([bad, line(2)], {2: ("OPEN", H1)})
        self.assertEqual(res["unreadable"][0]["reason"], "repo and link disagree")

    def test_empty_block_cannot_run(self):
        rc, res, err = go(["nothing here"], {})
        self.assertEqual(rc, 2)
        self.assertIn("no READY lines", err)

    def test_all_unreadable_cannot_run(self):
        rc, res, err = go([line(1)], {1: 1})
        self.assertEqual(rc, 2)

    def test_no_gh_cannot_run(self):
        rc, res, err = go([line(1)], {}, which=lambda n: None)
        self.assertEqual(rc, 2)

    def test_full_head_clean_is_kept(self):
        c = [{"body": "VERDICT: CLEAN at %s (ok)" % H1}]
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, c)})
        self.assertEqual(res["keep"], [line(1)])
        self.assertEqual(res["not_ready"], [])

    def test_short_head_clean_is_not_ready(self):
        c = [{"body": "VERDICT: CLEAN at %s" % H1[:8]}]
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, c)})
        self.assertEqual(rc, 0)
        self.assertEqual(res["keep"], [])
        self.assertTrue(res["not_ready"][0]["reason"].startswith("SHORT_SHA"))
        self.assertEqual(res["remove"], [])

    def test_needs_work_after_clean_is_not_ready(self):
        c = [{"body": "VERDICT: CLEAN at %s" % H1}, {"body": "VERDICT: NEEDS_WORK at %s" % H1}]
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, c)})
        self.assertEqual(res["not_ready"][0]["reason"], "latest verdict is NEEDS_WORK")

    def test_clean_at_old_head_is_not_ready(self):
        c = [{"body": "VERDICT: CLEAN at %s" % H2}]
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, c)})
        self.assertIn("different head", res["not_ready"][0]["reason"])

    def test_seat_line_format_full_head_is_kept(self):
        c = [{"body": "Seat evaluator verdict (x), head %s: **CLEAN**" % H1}]
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, c)})
        self.assertEqual(res["keep"], [line(1)])

    def test_no_verdict_is_not_ready(self):
        rc, res, _ = go([line(1)], {1: ("OPEN", H1, [{"body": "looks fine"}])})
        self.assertEqual(res["not_ready"][0]["reason"], "no verdict")

    def test_merged_still_removed_without_verdict(self):
        rc, res, _ = go([line(1)], {1: ("MERGED", H1, [])})
        self.assertEqual(rc, 1)
        self.assertEqual(res["remove"], [line(1)])


def check(ln, states, which=lambda n: "/usr/bin/gh"):
    out, err = io.StringIO(), io.StringIO()
    rc = P.main(["--check-line", ln], run=fake(states), which=which, stdin=io.StringIO(""), out=out, err=err)
    return rc, out.getvalue(), err.getvalue()


class CheckLineTests(unittest.TestCase):
    def test_ready_line_exits_0(self):
        rc, out, _ = check(line(1), {1: ("OPEN", H1)})
        self.assertEqual((rc, json.loads(out)["outcome"]), (0, "keep"))

    def test_short_head_exits_1(self):
        c = [{"body": "VERDICT: CLEAN at %s" % H1[:8]}]
        rc, out, err = check(line(1), {1: ("OPEN", H1, c)})
        self.assertEqual(rc, 1)
        self.assertIn("SHORT_SHA", err)

    def test_no_verdict_exits_1(self):
        rc, _, _ = check(line(1), {1: ("OPEN", H1, [])})
        self.assertEqual(rc, 1)

    def test_moved_head_exits_1(self):
        rc, _, _ = check(line(1), {1: ("OPEN", H2)})
        self.assertEqual(rc, 1)

    def test_merged_exits_1(self):
        rc, _, _ = check(line(1), {1: ("MERGED", H1)})
        self.assertEqual(rc, 1)

    def test_malformed_exits_2(self):
        rc, _, _ = check("READY | nonsense", {})
        self.assertEqual(rc, 2)

    def test_gh_failure_exits_2(self):
        rc, _, _ = check(line(1), {1: 1})
        self.assertEqual(rc, 2)

    def test_no_gh_exits_2(self):
        rc, _, _ = check(line(1), {}, which=lambda n: None)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
