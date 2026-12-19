#!/usr/bin/env python3
"""Tests for scripts/watcher/pr-stall. Standard library only.

Run from the repo root:  python3 -m unittest scripts/watcher/test_pr_stall.py -v

No test touches the network or runs gh: input comes from fixture objects
written to a temp file, or from a fake runner. Names and shas are synthetic.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def _load(path=None):
    target = path or os.environ.get("PR_STALL_TARGET") or os.path.join(HERE, "pr-stall")
    loader = importlib.machinery.SourceFileLoader("pr_stall", target)
    spec = importlib.util.spec_from_loader("pr_stall", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


P = _load()
HEAD = "aaaa1111bbbb2222cccc3333dddd4444eeee5555"
OLD = "9999888877776666555544443333222211110000"
NOW = "2026-12-08T12:00:00Z"


def ago(minutes):
    import datetime
    t = P.parse_time(NOW) - datetime.timedelta(minutes=minutes)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def pr(number=1, title="fix thing", draft=False, head=HEAD, comments=None, push_age=120, commits=True, **extra):
    d = {"repo": "acme/widgets", "number": number, "title": title, "isDraft": draft,
         "headRefOid": head, "updatedAt": ago(push_age), "comments": comments or [],
         "author": {"login": "builder"}}
    if commits:
        d["commits"] = [{"committedDate": ago(push_age + 500)}, {"committedDate": ago(push_age)}]
        d["statusCheckRollup"] = [{"startedAt": ago(push_age)}, {"startedAt": ago(push_age - 1)}]
    d.update(extra)
    return d


def cm(body, age=10):
    return {"body": body + "\nReviewer-ID: reviewer-session", "createdAt": ago(age),
            "author": {"login": "grader"}}


def dispatch(p, age=300, head=None):
    return {"repo": p["repo"], "number": p["number"], "head": head or p["headRefOid"],
            "dispatched_at": ago(age), "pane": "grader",
            "author_id": "builder-session", "proposer_id": "proposer-session",
            "reviewer_id": "reviewer-session", "author_login": "builder",
            "proposer_login": "proposer", "reviewer_login": "grader"}


def run_main(prs, *extra, dispatches=None):
    if dispatches is None:
        dispatches = [dispatch(p) for p in prs
                      if isinstance(p, dict) and isinstance(p.get("repo"), str)
                      and isinstance(p.get("number"), int)
                      and isinstance(p.get("headRefOid"), str)]
    paths = []
    for data in (prs, dispatches):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            path = f.name
        paths.append(path)
    try:
        out, err = io.StringIO(), io.StringIO()
        code = P.main(["--from-json", paths[0], "--dispatches", paths[1], "--now", NOW] + list(extra), out=out, err=err)
    finally:
        for path in paths:
            os.unlink(path)
    text = out.getvalue()
    return code, (json.loads(text) if text.strip() else None), err.getvalue()


def one_state(p, *extra, dispatch_age=300):
    code, res, _ = run_main([p], *extra, dispatches=[dispatch(p, age=dispatch_age)])
    return code, res


class States(unittest.TestCase):
    def test_waiting_on_grade(self):
        code, res = one_state(pr())
        self.assertEqual(code, 1)
        f = res["flagged"][0]
        self.assertEqual(f["state"], "WAITING_ON_GRADE")
        self.assertEqual(f["head"], HEAD)
        self.assertEqual(f["age_source"], "updatedAt")
        self.assertEqual(f["age_minutes"], 120)
        self.assertEqual(res["checked"], 1)

    def test_needs_regrade_other_sha(self):
        p = pr()
        code, res, _ = run_main([p], dispatches=[dispatch(p, head=OLD)])
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "NEEDS_REGRADE")

    def test_matching_prefix_is_not_a_full_head_verdict(self):
        code, res = one_state(pr(comments=[cm("VERDICT: CLEAN at %s" % HEAD[:12])]))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_pr_author_verdict_does_not_count(self):
        comment = cm("VERDICT: CLEAN at %s" % HEAD)
        comment["author"]["login"] = "builder"
        code, res = one_state(pr(comments=[comment]))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_verdict_after_first_line_does_not_count(self):
        body = "Summary first\nVERDICT: CLEAN at %s" % HEAD
        code, res = one_state(pr(comments=[cm(body)]))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_no_dispatch_means_comment_cannot_clear_review(self):
        p = pr(comments=[cm("VERDICT: CLEAN at %s" % HEAD)])
        code, res, _ = run_main([p], dispatches=[])
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"], [])
        self.assertEqual(res["blocked"][0]["state"], "REVIEWER_IDENTITY_BLOCKED")

    def test_unassigned_commenter_cannot_clear_review(self):
        p = pr(comments=[cm("VERDICT: NEEDS_WORK at %s" % HEAD, age=90)])
        result = P.classify(p, P.parse_time(NOW), 60)
        self.assertEqual(result["state"], "REVIEWER_IDENTITY_BLOCKED")

    def test_reviewer_same_account_is_blocked_not_queued_for_redo(self):
        p = pr(comments=[cm("VERDICT: CLEAN at %s" % HEAD)])
        d = dispatch(p)
        d["reviewer_login"] = d["author_login"]
        code, res, _ = run_main([p], dispatches=[d])
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"], [])
        self.assertEqual(res["blocked"][0]["reason"],
                         "reviewer GitHub account matches author or proposer")

    def test_older_malformed_dispatch_does_not_mask_newer_valid_record(self):
        p = pr()
        old = dispatch(p, age=500)
        old["head"] = HEAD[:12]
        new = dispatch(p, age=300)
        code, res, _ = run_main([p], dispatches=[old, new])
        self.assertEqual(code, 1)
        self.assertEqual(res["unreadable"], [])
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_needs_work_from_before_redispatch_still_routes_to_builder(self):
        p = pr(push_age=500, comments=[cm("VERDICT: NEEDS_WORK at %s" % HEAD, age=90)])
        code, res = one_state(p, dispatch_age=10)
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "NEEDS_WORK_NO_MOVE")

    def test_wrong_reviewer_session_marker_does_not_count(self):
        comment = cm("VERDICT: CLEAN at %s" % HEAD).copy()
        comment["body"] = "VERDICT: CLEAN at %s\nReviewer-ID: other-session" % HEAD
        code, res = one_state(pr(comments=[comment]))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_short_pr_head_is_unreadable(self):
        self.assertEqual(one_state(pr(head=HEAD[:12]))[0], 2)

    def test_needs_regrade_no_sha(self):
        code, res = one_state(pr(comments=[cm("VERDICT: CLEAN")]))
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_needs_work_no_move_uses_comment_age(self):
        p = pr(push_age=500, comments=[cm("Verdict: NEEDS_WORK at %s" % HEAD, age=90)])
        code, res = one_state(p)
        f = res["flagged"][0]
        self.assertEqual(f["state"], "NEEDS_WORK_NO_MOVE")
        self.assertEqual(f["age_minutes"], 90)
        self.assertEqual(f["age_source"], "verdict")

    def test_needs_work_recent_comment_not_flagged(self):
        p = pr(push_age=500, comments=[cm("Verdict: NEEDS_WORK at %s" % HEAD, age=10)])
        self.assertEqual(one_state(p)[0], 0)

    def test_latest_verdict_wins(self):
        cs = [cm("VERDICT: NEEDS_WORK at %s" % HEAD, age=200), cm("VERDICT: CLEAN at %s" % HEAD, age=100)]
        self.assertEqual(one_state(pr(comments=cs))[0], 0)
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=200), cm("VERDICT: NEEDS_WORK at %s" % HEAD, age=100)]
        self.assertEqual(one_state(pr(comments=cs))[1]["flagged"][0]["state"], "NEEDS_WORK_NO_MOVE")

    def test_updated_at_fallback(self):
        code, res = one_state(pr(commits=False))
        self.assertEqual(res["flagged"][0]["age_source"], "updatedAt")

    def test_old_commit_and_old_checks_never_age_a_fresh_push(self):
        # commit days old, checks from an earlier push of the same sha, pushed 10 minutes ago
        p = pr(commits=False, push_age=10)
        p["commits"] = [{"committedDate": ago(5000)}]
        p["statusCheckRollup"] = [{"startedAt": ago(4000)}]
        self.assertEqual(one_state(p)[0], 0)

    def test_quiet_pr_ages_from_updated_at(self):
        p = pr(commits=False, push_age=90)
        p["commits"] = [{"committedDate": ago(5)}]
        code, res = one_state(p)
        self.assertEqual(res["flagged"][0]["age_source"], "updatedAt")
        self.assertEqual(res["flagged"][0]["age_minutes"], 90)


class Allowed(unittest.TestCase):
    def test_draft(self):
        self.assertEqual(one_state(pr(draft=True))[0], 0)

    def test_hold_title(self):
        self.assertEqual(one_state(pr(title="HOLD: wait for owner"))[0], 0)
        self.assertEqual(one_state(pr(title="fix (HOLD)"))[0], 0)

    def test_clean_at_head(self):
        self.assertEqual(one_state(pr(comments=[cm("VERDICT: CLEAN at %s" % HEAD)]))[0], 0)


class Owners(unittest.TestCase):
    def test_owner_per_state(self):
        self.assertEqual(one_state(pr())[1]["flagged"][0]["owner"], "grader")
        cs = [cm("VERDICT: CLEAN at %s" % OLD[:12])]
        self.assertEqual(one_state(pr(comments=cs))[1]["flagged"][0]["owner"], "grader")
        cs = [cm("Verdict: NEEDS_WORK at %s" % HEAD, age=90)]
        self.assertEqual(one_state(pr(comments=cs))[1]["flagged"][0]["owner"], "builder")

    def test_clean_sitting_a_day_wakes_zaal(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        code, res = one_state(pr(comments=cs), dispatch_age=2000)
        f = res["flagged"][0]
        self.assertEqual((code, f["state"], f["owner"]), (1, "CLEAN_WAITING_ON_ZAAL", "zaal"))

    def test_clean_with_failed_check_goes_to_builder_not_zaal(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        p = pr(comments=cs, statusCheckRollup=[{"conclusion": "SUCCESS", "status": "COMPLETED"},
                                              {"conclusion": "FAILURE", "status": "COMPLETED"}])
        code, res = one_state(p, dispatch_age=2000)
        f = res["flagged"][0]
        self.assertEqual((code, f["state"], f["owner"]), (1, "CLEAN_CI_RED", "builder"))

    def test_clean_with_pending_check_not_flagged(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        p = pr(comments=cs, statusCheckRollup=[{"status": "IN_PROGRESS", "conclusion": ""}])
        self.assertEqual(one_state(p, dispatch_age=2000)[0], 0)

    def test_clean_with_green_checks_still_wakes_zaal(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        p = pr(comments=cs, statusCheckRollup=[{"conclusion": "SUCCESS", "status": "COMPLETED"}])
        self.assertEqual(one_state(p, dispatch_age=2000)[1]["flagged"][0]["state"], "CLEAN_WAITING_ON_ZAAL")

    def test_clean_without_check_status_is_unreadable_not_zaals(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        p = pr(comments=cs)
        del p["statusCheckRollup"]
        self.assertEqual(one_state(p, dispatch_age=2000)[0], 2)

    def test_clean_with_empty_check_list_is_unreadable_not_zaals(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1500)]
        p = pr(comments=cs, statusCheckRollup=[])
        self.assertEqual(one_state(p, dispatch_age=2000)[0], 2)

    def test_clean_under_a_day_not_flagged(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=1400)]
        self.assertEqual(one_state(pr(comments=cs), dispatch_age=2000)[0], 0)

    def test_clean_minutes_flag(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=200)]
        self.assertEqual(one_state(pr(comments=cs), "--clean-minutes", "100")[0], 1)

    def test_hold_clean_never_flagged(self):
        cs = [cm("VERDICT: CLEAN at %s" % HEAD, age=5000)]
        self.assertEqual(one_state(pr(title="HOLD x", comments=cs))[0], 0)


class VerdictFormats(unittest.TestCase):
    def test_seat_evaluator_form(self):
        body = "Seat evaluator verdict (read-only code review), head %s: **CLEAN**\n\nnotes" % HEAD
        self.assertEqual(P.parse_verdict(body), ("CLEAN", HEAD))
        body = "Seat evaluator verdict (read-only code review), head %s: **NEEDS_WORK**" % HEAD
        self.assertEqual(P.parse_verdict(body), ("NEEDS_WORK", HEAD))

    def test_verdict_at_form(self):
        self.assertEqual(P.parse_verdict("VERDICT: CLEAN at abcdef1 (all green)"), ("CLEAN", "abcdef1"))
        self.assertEqual(P.parse_verdict("Verdict: NEEDS_WORK at abcdef1"), ("NEEDS_WORK", "abcdef1"))

    def test_bare_line_form(self):
        self.assertEqual(P.parse_verdict("NEEDS_WORK abcdef12\nmore"), ("NEEDS_WORK", "abcdef12"))
        self.assertEqual(P.parse_verdict("CLEAN abcdef12"), ("CLEAN", "abcdef12"))

    def test_old_form_no_sha(self):
        self.assertEqual(P.parse_verdict("VERDICT: NEEDS_WORK"), ("NEEDS_WORK", None))

    def test_prose_is_not_a_verdict(self):
        for body in ("this is not CLEAN yet",
                     "Correction: the CLEAN verdict was posted on the wrong PR, ignore it",
                     "I think it will be CLEAN abcdef1 soon",
                     "see the verdict: it is bad",
                     "CLEAN",
                     "CLEAN abc"):
            self.assertIsNone(P.parse_verdict(body), body)

    def test_prose_comment_leaves_pr_waiting(self):
        code, res = one_state(pr(comments=[cm("this is not CLEAN yet")]))
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")

    def test_short_sha_prefix_does_not_count(self):
        code, res = one_state(pr(comments=[cm("CLEAN %s" % HEAD[:7])]))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")
        # same length, one character different: not the head
        wrong = HEAD[:6] + "0"
        code, res = one_state(pr(comments=[cm("CLEAN %s" % wrong)]))
        self.assertEqual(res["flagged"][0]["state"], "WAITING_ON_GRADE")


class Threshold(unittest.TestCase):
    def test_exactly_sixty_not_flagged(self):
        self.assertEqual(one_state(pr(push_age=60))[0], 0)

    def test_sixty_one_flagged(self):
        code, res = one_state(pr(push_age=61))
        self.assertEqual(code, 1)
        self.assertEqual(res["flagged"][0]["age_minutes"], 61)

    def test_minutes_flag(self):
        self.assertEqual(one_state(pr(push_age=20), "--minutes", "10")[0], 1)
        self.assertEqual(one_state(pr(push_age=20), "--minutes", "30")[0], 0)


class Exits(unittest.TestCase):
    def test_all_unreadable_is_two(self):
        code, res, err = run_main([{"repo": "acme/widgets", "number": 1, "title": "x"}])
        self.assertEqual(code, 2)
        self.assertIsNone(res)
        self.assertIn("unreadable", err)

    def test_some_unreadable_listed(self):
        code, res, _ = run_main([pr(1, draft=True), {"repo": "acme/widgets", "number": 2}])
        self.assertEqual(code, 0)
        self.assertEqual(res["checked"], 2)
        self.assertEqual(res["unreadable"][0]["number"], 2)

    def test_zero_prs_is_two(self):
        self.assertEqual(run_main([])[0], 2)

    def test_bad_input_is_two(self):
        self.assertEqual(run_main({"not": "a list"})[0], 2)

    def test_title_cut(self):
        res = one_state(pr(title="t" * 200))[1]
        self.assertEqual(len(res["flagged"][0]["title"]), 80)

    def test_never_prints_comment_body(self):
        secret = "SECRET-BODY-TEXT"
        code, res, err = run_main([pr(comments=[cm("VERDICT: NEEDS_WORK at %s\n%s" % (HEAD, secret), age=300)])])
        self.assertNotIn(secret, json.dumps(res) + err)

    def test_parses_seat_evaluator_re_verdict(self):
        line = "Seat evaluator re-verdict (fresh-context, read-only), head %s: **CLEAN**" % HEAD
        self.assertEqual(P.parse_verdict(line), ("CLEAN", HEAD))

    def test_real_run_forces_utf8_encoding_for_windows(self):
        captured = {}

        class FakeProc:
            returncode = 0
            stdout = "ok"

        orig_run = P.subprocess.run

        def fake_subproc(cmd, **kwargs):
            captured.update(kwargs)
            return FakeProc()

        P.subprocess.run = fake_subproc
        try:
            rc, out = P.real_run(["gh", "--version"], 5)
        finally:
            P.subprocess.run = orig_run
        self.assertEqual((rc, out), (0, "ok"))
        self.assertEqual(captured.get("encoding"), "utf-8")
        self.assertEqual(captured.get("errors"), "replace")


class FakeGh(unittest.TestCase):
    def runner(self, search, views):
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            self.assertIsInstance(timeout, (int, float))
            if cmd[1] == "search":
                return search(cmd)
            return views(cmd)
        run.calls = calls
        return run

    def go(self, run, which=lambda n: "/x/gh"):
        out, err = io.StringIO(), io.StringIO()
        code = P.main(["--now", NOW], run=run, which=which, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_default_owners_and_flow(self):
        rows = [{"repository": {"nameWithOwner": "acme/widgets"}, "number": 7}]
        run = self.runner(lambda c: (0, json.dumps(rows)),
                          lambda c: (0, json.dumps(pr(7, head=HEAD))))
        code, out, _ = self.go(run)
        self.assertEqual(code, 1)
        owners = [c[c.index("--owner") + 1] for c in run.calls if c[1] == "search"]
        self.assertEqual(owners, ["bettercallzaal", "ZAODEVZ"])
        self.assertTrue(all(c[0] == "gh" for c in run.calls))

    def test_zero_prs_every_owner_is_two(self):
        run = self.runner(lambda c: (0, "[]"), lambda c: (1, ""))
        self.assertEqual(self.go(run)[0], 2)

    def test_search_failure_is_two(self):
        run = self.runner(lambda c: (1, ""), lambda c: (1, ""))
        self.assertEqual(self.go(run)[0], 2)

    def test_gh_missing_is_two(self):
        run = self.runner(lambda c: (0, "[]"), lambda c: (1, ""))
        self.assertEqual(self.go(run, which=lambda n: None)[0], 2)

    def test_view_failure_unreadable_all_is_two(self):
        rows = [{"repository": {"nameWithOwner": "acme/widgets"}, "number": 7}]
        run = self.runner(lambda c: (0, json.dumps(rows)), lambda c: (1, ""))
        self.assertEqual(self.go(run)[0], 2)

    def test_view_timeout_marks_unreadable(self):
        rows = [{"repository": {"nameWithOwner": "acme/widgets"}, "number": n} for n in (7, 8)]

        def views(cmd):
            if cmd[3] == "7":
                raise subprocess.TimeoutExpired(cmd, 1)
            return 0, json.dumps(pr(8, draft=True))
        run = self.runner(lambda c: (0, json.dumps(rows)), views)
        out, err = io.StringIO(), io.StringIO()
        code = P.main(["--now", NOW, "--owner", "o1"], run=run, which=lambda n: "gh", out=out, err=err)
        res = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(res["unreadable"][0]["number"], 7)


if __name__ == "__main__":
    unittest.main()
