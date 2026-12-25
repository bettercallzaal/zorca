#!/usr/bin/env python3
"""Tests for scripts/verdict-audit/verdict-audit. No network: gh is faked.

Run: python3 scripts/verdict-audit/test_verdict_audit.py
VERDICT_AUDIT_PATH points the suite at another copy (the red control uses this).
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.environ.get("VERDICT_AUDIT_PATH") or os.path.join(HERE, "verdict-audit")
_ld = importlib.machinery.SourceFileLoader("verdict_audit", TARGET)
VA = importlib.util.module_from_spec(importlib.util.spec_from_loader("verdict_audit", _ld))
_ld.exec_module(VA)

R = "acme/widgets"
H = "a" * 40
H2 = "b" * 40
G = "bettercallzaal"


def verdict(word, head=H, re_=False, extra="", who=G, at="2026-12-10T10:00:00Z", edited=None):
    kind = "re-verdict" if re_ else "verdict"
    return {"user": {"login": who}, "created_at": at, "updated_at": edited or at,
            "body": "Seat evaluator %s (read-only), head %s: **%s**%s\n\nbody" % (kind, head, word, extra)}


def run(name, done="2026-12-10T09:00:00Z", concl="success", status="completed", suite=1):
    return {"name": name, "check_suite": {"id": suite}, "status": status, "conclusion": concl, "completed_at": done}


class FakeGh:
    """Answers gh calls from a dict keyed by API path (pull, comments, check-runs, status)."""

    def __init__(self, pulls, fail=()):
        self.pulls, self.fail, self.calls = pulls, set(fail), []

    def __call__(self, args):
        self.calls.append(args)
        path = args[-1]
        for f in self.fail:
            if f in path:
                return 1, ""
        if args[0] == "pr":  # newest first, and no more than --limit, as gh does
            limit = int(args[args.index("--limit") + 1])
            return 0, json.dumps([{"number": n} for n in sorted(self.pulls, reverse=True)[:limit]])
        n = int(path.split("/")[4].split("?")[0]) if "/pulls/" in path or "/issues/" in path else None
        if "/pulls/" in path:
            p = self.pulls[n]
            return 0, json.dumps({"head": {"sha": p["head"]}, "merged_at": p.get("merged_at")})
        if "/issues/" in path:
            return 0, json.dumps([self.pulls[n].get("comments", [])])
        if "/actions/runs?head_sha=" in path:
            sha = path.split("head_sha=")[1].split("&")[0]
            p = next(v for v in self.pulls.values() if v["head"] == sha)
            return 0, json.dumps([{"workflow_runs": p.get("workflows", [])}])
        sha = path.split("/commits/")[1].split("/")[0]
        p = next(v for v in self.pulls.values() if v["head"] == sha)
        if "/check-runs" in path:
            return 0, json.dumps([{"check_runs": p.get("runs", [])}])
        if "/statuses" in path:
            return 0, json.dumps([p.get("statuses", [])])
        raise AssertionError("unexpected path %s" % path)


def audit(pulls, argv=None, fail=()):
    gh = VA.Gh(FakeGh(pulls, fail))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = VA.main(argv or [R] + [str(n) for n in sorted(pulls)], gh=gh)
    return rc, out.getvalue()


class MergedWithoutClean(unittest.TestCase):
    def test_merged_with_no_verdict_is_flagged(self):
        # sparkz 533 shape: merged, no CLEAN pinned at its merged head (no verdict comment at all).
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z"}})
        self.assertEqual(rc, 1)
        self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD", out)

    def test_merged_with_clean_on_an_older_head_is_flagged(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN", head=H2)]}})
        self.assertEqual(rc, 1)
        self.assertIn("MERGED_WITHOUT_CLEAN_AT_HEAD", out)

    def test_a_clean_from_another_login_does_not_count(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN", who="someone-else")], "runs": [run("ci")]}})
        self.assertEqual(rc, 1)
        self.assertIn("MERGED_WITHOUT_CLEAN_AT_HEAD", out)

    def test_needs_work_re_verdict_after_clean_at_same_head_is_flagged(self):
        # The shared parser skips "re-verdict" lines, so the older CLEAN would stand.
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "runs": [run("ci")],
                             "comments": [verdict("CLEAN"), verdict("NEEDS_WORK", re_=True)]}})
        self.assertEqual(rc, 1)
        self.assertIn("MERGED_WITHOUT_CLEAN_AT_HEAD", out)
        self.assertIn("newest verdict NEEDS_WORK", out)

    def test_clean_re_verdict_at_head_counts(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "runs": [run("ci")],
                             "comments": [verdict("NEEDS_WORK"), verdict("CLEAN", re_=True)]}})
        self.assertEqual(rc, 0, out)
        self.assertIn(" OK ", out)


class ShortHead(unittest.TestCase):
    def test_short_head_clean_is_flagged_even_while_open(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN", head=H[:8])]}})
        self.assertEqual(rc, 1)
        self.assertIn("SHORT_HEAD_CLEAN", out)


class CleanAgainstCi(unittest.TestCase):
    def test_clean_after_green_ci_and_merge_after_is_ok(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN")], "runs": [run("test"), run("build")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("2 check(s) green", out)

    def test_clean_on_red_check_is_flagged(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")],
                             "runs": [run("test", concl="failure")]}})
        self.assertEqual(rc, 1)
        self.assertIn("CLEAN_ON_NOT_GREEN:test=failure", out)

    def test_clean_before_ci_finished_is_flagged(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")],
                             "runs": [run("test", done="2026-12-10T10:30:00Z")]}})
        self.assertEqual(rc, 1)
        self.assertIn("CLEAN_BEFORE_CI:test", out)

    def test_clean_while_ci_still_running_is_flagged(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")],
                             "runs": [run("test", done=None, concl=None, status="in_progress")]}})
        self.assertEqual(rc, 1)
        self.assertIn("CLEAN_BEFORE_CI:test", out)

    def test_clean_pending_ci_is_allowed_if_merge_waits(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN", extra=" pending CI green")],
                             "runs": [run("test", done="2026-12-10T10:30:00Z")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("CLEAN pending CI at head, 0 of 1 check(s) green before it, 1 of 1 green at the merge", out)
        self.assertNotIn("CLEAN at head, 1 check(s) green before it", out)

    def test_merge_before_ci_finished_is_flagged(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T10:20:00Z",
                             "comments": [verdict("CLEAN", extra=" pending CI green")],
                             "runs": [run("test", done="2026-12-10T10:30:00Z")]}})
        self.assertEqual(rc, 1)
        self.assertIn("MERGED_BEFORE_CI:test", out)

    def test_failed_commit_status_is_flagged(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")],
                             "statuses": [{"context": "vercel", "state": "failure", "updated_at": "2026-12-10T09:00:00Z"}]}})
        self.assertEqual(rc, 1)
        self.assertIn("CLEAN_ON_NOT_GREEN:vercel=failure", out)

    def test_no_ci_at_head_is_a_note_not_a_flag(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("no CI at head", out)


class CodexRoundOne(unittest.TestCase):
    """Fixes for the NEEDS_WORK on zorca PR 73 (ORD-2408)."""

    def test_legacy_verdict_line_on_a_short_head_is_short_head_clean(self):
        legacy = {"user": {"login": G}, "created_at": "2026-12-10T10:00:00Z",
                  "updated_at": "2026-12-10T10:00:00Z", "body": "VERDICT: CLEAN at %s\n\nbody" % H[:8]}
        rc, out = audit({1: {"head": H, "comments": [legacy], "runs": [run("test")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("FLAG SHORT_HEAD_CLEAN", out)

    def test_legacy_verdict_line_on_the_full_head_counts_as_clean(self):
        legacy = {"user": {"login": G}, "created_at": "2026-12-10T10:00:00Z",
                  "updated_at": "2026-12-10T10:00:00Z", "body": "VERDICT: CLEAN at %s\n\nbody" % H}
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [legacy], "runs": [run("test")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("OK CLEAN at head", out)

    def test_merge_with_no_clean_is_still_checked_for_ci_timing(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T10:20:00Z",
                             "runs": [run("test", done="2026-12-10T10:30:00Z")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_WITHOUT_CLEAN_AT_HEAD", out)
        self.assertIn("MERGED_BEFORE_CI:test", out)

    def test_merge_with_no_clean_after_ci_has_no_ci_reason(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "runs": [run("test")]}})
        self.assertEqual(rc, 1, out)
        self.assertNotIn("MERGED_BEFORE_CI", out)

    def test_running_the_script_writes_no_bytecode(self):
        import shutil
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "verdict-audit"))
            os.makedirs(os.path.join(d, "ready-merge"))
            shutil.copy(TARGET, os.path.join(d, "verdict-audit", "verdict-audit"))
            shutil.copy(os.path.join(HERE, "..", "ready-merge", "verdict_parser.py"),
                        os.path.join(d, "ready-merge", "verdict_parser.py"))
            env = dict(os.environ)
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            p = subprocess.run([sys.executable, os.path.join(d, "verdict-audit", "verdict-audit"), "bad"],
                               capture_output=True, text=True, env=env, timeout=60)
            self.assertIn("CANNOT_READ args", p.stdout, p.stderr)
            made = [r for r, dirs, _ in os.walk(d) if "__pycache__" in dirs]
            self.assertEqual(made, [], "bytecode written under %s" % made)


class RunHistory(unittest.TestCase):
    """Codex, zorca 73 grade 3: judge each check by its run history, not the latest run."""

    def test_green_before_clean_then_rerun_after_merge_is_not_flagged(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "comments": [verdict("CLEAN")],
                             "runs": [run("test", done="2026-12-10T09:00:00Z"),
                                      run("test", done="2026-12-10T11:30:00Z")]}})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("BEFORE_CI", out)
        self.assertIn("OK CLEAN at head, 1 check(s) green before it", out)

    def test_check_runs_are_read_with_filter_all_and_statuses_list(self):
        fake = FakeGh({1: {"head": H, "comments": [verdict("CLEAN")], "runs": [run("test")]}})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            VA.main([R, "1"], gh=VA.Gh(fake))
        paths = [c[-1] for c in fake.calls]
        self.assertTrue(any("/check-runs" in p and "filter=all" in p for p in paths), paths)
        self.assertTrue(any(p.split("?")[0].endswith("/statuses") for p in paths), paths)

    def test_red_rerun_before_the_clean_is_flagged(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")],
                             "runs": [run("test", done="2026-12-10T08:00:00Z"),
                                      run("test", done="2026-12-10T09:30:00Z", concl="failure")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("CLEAN_ON_NOT_GREEN:test=failure", out)

    def test_green_before_clean_then_red_rerun_before_merge_is_flagged(self):
        # The seat's probe on af2c265f: this printed OK and exited 0.
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "comments": [verdict("CLEAN")],
                             "runs": [run("test", done="2026-12-10T09:00:00Z"),
                                      run("test", done="2026-12-10T10:30:00Z", concl="failure")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_RED_CI:test=failure", out)

    def test_merge_with_no_clean_on_red_ci_is_flagged(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "runs": [run("test", concl="failure")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_RED_CI:test=failure", out)

    def test_pending_clean_then_red_before_merge_is_flagged(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN", extra=" pending CI green")],
                             "runs": [run("test", done="2026-12-10T10:30:00Z", concl="failure")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("CLEAN_ON_NOT_GREEN:test=failure", out)


    def test_red_at_merge_then_green_after_is_flagged(self):
        # Codex, verdict 3 of 3: a later green rerun must not hide a red merge.
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "comments": [verdict("CLEAN")],
                             "runs": [run("test", done="2026-12-10T09:00:00Z"),
                                      run("test", done="2026-12-10T10:30:00Z", concl="failure"),
                                      run("test", done="2026-12-10T12:00:00Z")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_RED_CI:test=failure", out)

    def test_pending_clean_with_mixed_history_never_says_all_green(self):
        # Green before the CLEAN on one check, still running at the CLEAN on the
        # other, then red at the merge: flagged, and no "all green" anywhere.
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z",
                             "comments": [verdict("CLEAN", extra=" pending CI green")],
                             "runs": [run("lint", done="2026-12-10T09:00:00Z"),
                                      run("test", done="2026-12-10T10:30:00Z", concl="failure"),
                                      run("test", done="2026-12-10T12:00:00Z")]}})
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_RED_CI:test=failure", out)
        self.assertNotIn("all green", out)

    def test_pending_clean_open_pr_counts_running_checks(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN", extra=" pending CI green")],
                             "runs": [run("lint", done="2026-12-10T09:00:00Z"),
                                      run("test", done=None, concl=None, status="in_progress")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("CLEAN pending CI at head, 1 of 2 check(s) green before it, 1 of 2 green now, 1 still running", out)


class UnreadableVerdict(unittest.TestCase):
    """zorca 73, 2026-12-20: a retraction that does not parse must not leave an older CLEAN standing."""

    SEAT = "Seat evaluator verdict (read-only), head %s: " % H
    LINES = (
        SEAT + "**NOT CLEAN**",
        SEAT + "NOT **CLEAN** - **NEEDS_WORK**",
        SEAT.replace("verdict", "re-verdict") + "**NOT CLEAN**",
        "VERDICT: HOLD at %s (Codex read-only)" % H,
        "VERDICT: NEEDS_WORK",
        "**VERDICT: NEEDS_WORK at %s**" % H,
        "Desktop coordinator verdict, CORRECTION (read-only), head %s: **NEEDS_WORK**" % H,
    )

    def pr(self, *bodies, merged=True):
        cs = [verdict("CLEAN")] + [
            {"user": {"login": G}, "created_at": "2026-12-10T10:%02d:00Z" % (i + 1),
             "updated_at": "2026-12-10T10:%02d:00Z" % (i + 1), "body": b + "\n\nbody"}
            for i, b in enumerate(bodies)]
        p = {"head": H, "comments": cs, "runs": [run("ci")]}
        if merged:
            p["merged_at"] = "2026-12-10T11:00:00Z"
        return {1: p}

    def test_unreadable_line_after_a_clean_is_flagged_on_a_merged_pr(self):
        for line in self.LINES:
            with self.subTest(line=line):
                rc, out = audit(self.pr(line))
                self.assertEqual(rc, 1, out)
                self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD", out)
                self.assertIn("newest verdict UNREADABLE", out)

    def test_unreadable_line_after_a_clean_is_not_ok_on_an_open_pr(self):
        rc, out = audit(self.pr(self.LINES[0], merged=False))
        self.assertIn("OPEN newest verdict UNREADABLE", out)
        self.assertNotIn(" OK ", out)

    def test_a_readable_verdict_after_the_unreadable_line_counts(self):
        rc, out = audit(self.pr(self.LINES[0], self.SEAT + "**CLEAN**"))
        self.assertEqual(rc, 0, out)
        rc, out = audit(self.pr(self.LINES[0], self.SEAT + "**NEEDS_WORK**"))
        self.assertIn("newest verdict NEEDS_WORK", out)

    def test_a_not_clean_line_that_says_clean_later_is_not_a_clean(self):
        # Mac review, 2026-12-24: the shared parser takes the later ": CLEAN" on this line.
        line = self.SEAT + "**NOT CLEAN**, reason: CLEAN was premature"
        self.assertEqual(VA.parse_line(line), (VA.UNREADABLE, None))
        rc, out = audit(self.pr(line))
        self.assertEqual(rc, 1, out)
        self.assertIn("newest verdict UNREADABLE", out)
        # With no CLEAN before it, the line alone must not count as one.
        p = self.pr(line)
        del p[1]["comments"][0]
        rc, out = audit(p)
        self.assertEqual(rc, 1, out)
        self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD", out)
        # A NEEDS_WORK may carry a reason: it can never read as a CLEAN.
        self.assertEqual(VA.parse_line(self.SEAT + "**NEEDS_WORK**, reason: CLEAN was premature"), ("NEEDS_WORK", H))

    def test_comments_that_are_not_verdict_lines_leave_the_clean_standing(self):
        rc, out = audit(self.pr("Fixed the wording, not a verdict.", "",
                                "Mac second-opinion verdict (not a gate), head %s: **NOT CLEAN**" % H,
                                "> " + self.LINES[0] + "\n\nThis is fixed now."))
        self.assertEqual(rc, 0, out)


class OneStrictShape(unittest.TestCase):
    """zorca 73, 2026-12-24: only one line shape can be a CLEAN; all else that opens like a verdict is UNREADABLE."""

    SEAT = "Seat evaluator verdict (read-only), head %s" % H

    CLEAN_LINES = (  # spellings our graders really used, October to December 2026
        "Seat evaluator verdict (fresh-context subagent (Claude), read-only), head %s: **CLEAN**" % H,
        "Seat evaluator re-verdict 2 (PR evaluator, desktop), head %s: **CLEAN**" % H,
        "Seat evaluator re-verdict (desktop, ORD-1655) at head %s: **CLEAN pending CI green**" % H,
        "Seat evaluator verdict (the merge lane; delta since NEEDS_WORK at c1ee9120 read), head %s: **CLEAN**" % H,
        SEAT + ": **CLEAN** pending CI green",
        SEAT + ": CLEAN.",
        SEAT + ": CLEAN pending CI green.",
        SEAT + ": **CLEAN**\\n\\nThe body, posted with its line ends as text.",
        "VERDICT: CLEAN at %s" % H,
        "VERDICT: CLEAN at %s (Codex read-only, Mac orchestrator, standing grader ORD-1135)" % H,
        "\n\n" + SEAT + ": **CLEAN**\nNotes, with NEEDS_WORK in them.",
    )
    NOT_CLEAN_LINES = (
        # The bracket after the head, and its neighbours.
        "Seat evaluator verdict, head %s (was: CLEAN): NEEDS_WORK" % H,
        SEAT + " (was: CLEAN): **NEEDS_WORK**",
        SEAT + " (was: CLEAN",
        SEAT + " (NOT CLEAN, note: CLEAN earlier): CLEAN",
        SEAT + " (same head): **CLEAN**",
        "Seat evaluator verdict (read-only, head %s: **CLEAN**" % H,
        # CLEAN first, taken back later on the line.
        SEAT + ": CLEAN -> retracted, NEEDS_WORK",
        SEAT + ": CLEAN? No. NEEDS_WORK",
        SEAT + ": **CLEAN** - retracted",
        SEAT + ": **CLEAN** (retracted)",
        SEAT + ": **CLEAN**, no: NEEDS_WORK",
        SEAT + ": **CLEAN** pending CI green, withdrawn",
        SEAT + ": ~~**CLEAN**~~ NEEDS_WORK",
        # A note on line 1: no list of old endings lets it through.
        SEAT + ": **CLEAN** pending CI green (graded without a local run)",
        "VERDICT: CLEAN at %s, retracted" % H,
        "VERDICT: CLEAN at %s (Codex read-only, retracted)" % H,
        "VERDICT: CLEAN at %s (withdrawn)" % H,
        # Other shapes graders have used.
        SEAT + ": **NOT CLEAN**",
        SEAT + ": clean",
        SEAT + " **CLEAN**",
        "Seat evaluator verdict: CLEAN at %s" % H,
        "Seat evaluator verdict above is withdrawn",
        "VERDICT: CLEAN",
        "Verdict: CLEAN at %s" % H,
        "Zaal, " + SEAT + ": **NEEDS_WORK**",
        "~~" + SEAT + ": **CLEAN**~~",
        "NEEDS_WORK %s" % H,
        "CLEAN %s" % H,
        "**NOT CLEAN**",
        "**CLEAN** at head `%s`" % H,
    )

    def test_real_clean_spellings_read_clean(self):
        for line in self.CLEAN_LINES:
            with self.subTest(line=line):
                self.assertEqual(VA.parse_line(line), ("CLEAN", H))

    def test_any_other_shape_is_unreadable_and_flags_the_merge(self):
        for line in self.NOT_CLEAN_LINES:
            with self.subTest(line=line):
                self.assertEqual(VA.parse_line(line), (VA.UNREADABLE, None))
                later = {"user": {"login": G}, "created_at": "2026-12-10T10:01:00Z",
                         "updated_at": "2026-12-10T10:01:00Z", "body": line + "\n\nbody"}
                rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "runs": [run("ci")],
                                     "comments": [verdict("CLEAN"), later]}})
                self.assertEqual(rc, 1, out)
                self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD; newest verdict UNREADABLE", out)

    def test_needs_work_with_any_reason_reads_needs_work(self):
        for end in ("**NEEDS_WORK** (security)", "NEEDS_WORK.", "**NEEDS_WORK**: the CLEAN above was early"):
            with self.subTest(end=end):
                self.assertEqual(VA.parse_line(SEAT_H + end), ("NEEDS_WORK", H))

    def test_ordinary_comments_are_not_verdicts(self):
        for body in ("Clean build now.", "Cleaned up the wording.", "> " + self.SEAT + ": **NOT CLEAN**",
                     "Mac second-opinion verdict, head %s: **NEEDS_WORK**" % H, "", None):
            with self.subTest(body=body):
                self.assertEqual(VA.parse_line(body), (None, None))


SEAT_H = OneStrictShape.SEAT + ": "


class CleanAfterTheMerge(unittest.TestCase):
    """zorca 73, 2026-12-24: a CLEAN posted after the merge read OK and cleared the PR."""

    def pr(self, *comments, runs=(run("ci"),)):
        return {1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "comments": list(comments), "runs": list(runs)}}

    def test_a_clean_posted_after_the_merge_does_not_clear_it(self):
        for runs in ((run("ci"),), ()):
            for at in ("2026-12-10T11:00:01Z", "2026-12-10T12:00:00Z", "2026-12-11T12:00:00Z"):
                with self.subTest(at=at, runs=len(runs)):
                    rc, out = audit(self.pr(verdict("CLEAN", at=at), runs=runs))
                    self.assertEqual(rc, 1, out)
                    self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD; newest verdict UNGRADED at the merge, "
                                  "CLEAN only after it", out)

    def test_needs_work_at_the_merge_is_not_cleared_later(self):
        rc, out = audit(self.pr(verdict("NEEDS_WORK"), verdict("CLEAN", at="2026-12-10T12:00:00Z")))
        self.assertEqual(rc, 1, out)
        self.assertIn("newest verdict NEEDS_WORK at the merge", out)

    def test_a_clean_by_the_merge_stands_when_it_is_repeated_after(self):
        for at in ("2026-12-10T10:00:00Z", "2026-12-10T11:00:00Z"):
            with self.subTest(at=at):
                rc, out = audit(self.pr(verdict("CLEAN", at=at), verdict("CLEAN", at="2026-12-10T12:00:00Z")))
                self.assertEqual(rc, 0, out)

    def test_ci_is_judged_at_the_clean_that_cleared_the_merge(self):
        # The check went green between that CLEAN and the merge; the later CLEAN must not hide it.
        rc, out = audit(self.pr(verdict("CLEAN"), verdict("CLEAN", at="2026-12-10T12:00:00Z"),
                                runs=[run("ci", done="2026-12-10T10:30:00Z")]))
        self.assertEqual(rc, 1, out)
        self.assertIn("CLEAN_BEFORE_CI:ci", out)

    def test_needs_work_after_the_merge_still_flags(self):
        rc, out = audit(self.pr(verdict("CLEAN"), verdict("NEEDS_WORK", at="2026-12-10T12:00:00Z")))
        self.assertEqual(rc, 1, out)
        self.assertIn("newest verdict NEEDS_WORK", out)

    def test_a_clean_with_no_time_does_not_clear_a_merge(self):
        rc, out = audit(self.pr(verdict("CLEAN", at=None)))
        self.assertEqual(rc, 1, out)
        self.assertIn("MERGED_WITHOUT_CLEAN_AT_HEAD", out)


class EditedComment(unittest.TestCase):
    """zorca 73, round 3: a CLEAN written into an existing comment after the merge read OK."""

    LATE = "2026-12-10T12:00:00Z"
    pr = CleanAfterTheMerge.pr

    def test_a_clean_edited_in_after_the_merge_does_not_clear_it(self):
        rc, out = audit(self.pr(verdict("CLEAN", edited=self.LATE)))
        self.assertEqual(rc, 1, out)
        self.assertIn("FLAG MERGED_WITHOUT_CLEAN_AT_HEAD", out)

    def test_ci_is_judged_at_the_edit(self):
        # Red at the edit, green when the comment was created.
        runs = [run("ci"), run("ci", done="2026-12-10T10:20:00Z", concl="failure")]
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN", edited="2026-12-10T10:30:00Z")], "runs": runs}})
        self.assertEqual(rc, 1, out)
        self.assertIn("CLEAN_ON_NOT_GREEN:ci=failure", out)

    def test_a_clean_edited_before_the_merge_still_counts(self):
        rc, out = audit(self.pr(verdict("CLEAN", edited="2026-12-10T10:30:00Z")))
        self.assertEqual(rc, 0, out)

    def test_a_verdict_edited_after_the_merge_does_not_uncover_an_older_clean(self):
        for word in ("NEEDS_WORK", "CLEAN"):
            with self.subTest(word=word):
                rc, out = audit(self.pr(verdict("CLEAN"),
                                        verdict(word, at="2026-12-10T10:05:00Z", edited=self.LATE),
                                        verdict("CLEAN", at="2026-12-10T12:30:00Z")))
                self.assertEqual(rc, 1, out)
                self.assertIn("newest verdict UNREADABLE at the merge", out)

    def test_an_ordinary_comment_edited_after_the_merge_changes_nothing(self):
        note = dict(verdict("CLEAN", edited=self.LATE), body="Thanks, merged.")
        rc, out = audit(self.pr(verdict("CLEAN"), note))
        self.assertEqual(rc, 0, out)

    def test_a_comment_with_no_updated_at_does_not_clear_a_merge(self):
        c = verdict("CLEAN")
        del c["updated_at"]
        rc, out = audit(self.pr(c))
        self.assertEqual(rc, 1, out)


class SameNameChecks(unittest.TestCase):
    """zorca 73, round 3: two different checks with one name were read as one history."""

    GREEN_LATER = "2026-12-10T09:05:00Z"

    def check(self, runs, statuses=()):
        return audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z", "comments": [verdict("CLEAN")],
                          "runs": runs, "statuses": list(statuses)}})

    def test_green_in_one_suite_does_not_cover_red_in_another(self):
        rc, out = self.check([run("build", concl="failure", suite=1), run("build", done=self.GREEN_LATER, suite=2)])
        self.assertEqual(rc, 1, out)
        self.assertIn("CLEAN_ON_NOT_GREEN:build=failure", out)
        self.assertIn("MERGED_RED_CI:build=failure", out)

    def test_a_status_and_a_check_run_do_not_cover_each_other(self):
        status = lambda state, at: {"context": "build", "state": state, "updated_at": at}
        for runs, st in (([run("build", concl="failure")], status("success", self.GREEN_LATER)),
                         ([run("build", done=self.GREEN_LATER)], status("failure", "2026-12-10T09:00:00Z"))):
            with self.subTest(status=st["state"]):
                rc, out = self.check(runs, [st])
                self.assertEqual(rc, 1, out)
                self.assertIn("CLEAN_ON_NOT_GREEN:build=failure", out)

    def test_a_green_rerun_in_the_same_suite_counts(self):
        rc, out = self.check([run("build", concl="failure"), run("build", done=self.GREEN_LATER)])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 check(s) green before it", out)

    def test_a_check_run_with_no_suite_is_cannot_read(self):
        rc, out = self.check([dict(run("build"), check_suite=None)])
        self.assertEqual(rc, 2, out)
        self.assertIn("CANNOT_READ check-runs (no check suite id)", out)


def workflow(suite, at, wf=7, event="pull_request"):
    return {"check_suite_id": suite, "workflow_id": wf, "event": event, "created_at": at}


class TextEdited(unittest.TestCase):
    """zorca 73, round 5: editing a PR's text starts the same workflow again at the same head."""

    CLEAN_AT, MERGE = "2026-12-10T10:00:00Z", "2026-12-10T11:00:00Z"
    FIRST = "2026-12-10T08:59:00Z"

    def edited(self, began, done, first=None, second=None, merged=MERGE, extra="", concl="success", fail=()):
        """One check that ran on opening (suite 1) and again on the edit (suite 2)."""
        return audit({1: {"head": H, "merged_at": merged, "comments": [verdict("CLEAN", extra=extra)],
                          "runs": [first or run("privacy"),
                                   run("privacy", done=done, suite=2, concl=concl if done else None,
                                       status="completed" if done else "in_progress")],
                          "workflows": [workflow(1, self.FIRST), second or workflow(2, began)]}}, fail=fail)

    def test_text_edited_after_the_clean_and_before_the_merge_is_ok(self):
        rc, out = self.edited("2026-12-10T10:30:00Z", "2026-12-10T10:31:00Z")
        self.assertEqual(rc, 0, out)
        self.assertIn("OK CLEAN at head, 1 check(s) green before it\n", out)

    def test_text_edited_after_the_merge_is_ok(self):
        for concl in ("success", "failure"):
            with self.subTest(concl=concl):
                rc, out = self.edited("2026-12-10T11:30:00Z", "2026-12-10T11:31:00Z", concl=concl)
                self.assertEqual(rc, 0, out)
                self.assertIn("OK CLEAN at head, 1 check(s) green before it\n", out)

    def test_text_edited_after_a_pending_ci_merge_is_not_counted(self):
        rc, out = self.edited("2026-12-10T11:30:00Z", "2026-12-10T11:31:00Z", extra=" pending CI green",
                              first=run("privacy", done="2026-12-10T10:30:00Z"))
        self.assertEqual(rc, 0, out)
        self.assertIn("1 of 1 green at the merge", out)

    def test_a_check_that_never_finished_before_still_flags(self):
        # The first run finished only after the merge: the edit's run is no repeat.
        rc, out = self.edited("2026-12-10T11:30:00Z", "2026-12-10T11:31:00Z",
                              first=run("privacy", done="2026-12-10T11:40:00Z"))
        self.assertEqual(rc, 1, out)
        self.assertEqual(out.count("CLEAN_BEFORE_CI:privacy"), 2, out)
        self.assertEqual(out.count("MERGED_BEFORE_CI:privacy"), 2, out)

    def test_a_same_named_check_that_is_no_repeat_still_flags(self):
        late = "2026-12-10T11:30:00Z"
        for why, second in (("another workflow", workflow(2, late, wf=8)),
                            ("another event", workflow(2, late, event="push")),
                            ("not from Actions", workflow(3, late)),
                            ("queued before the CLEAN", workflow(2, self.FIRST))):
            with self.subTest(why=why):
                rc, out = self.edited(late, "2026-12-10T11:31:00Z", second=second)
                self.assertEqual(rc, 1, out)
                self.assertIn("CLEAN_BEFORE_CI:privacy; MERGED_BEFORE_CI:privacy", out)

    def test_a_repeat_red_or_unfinished_at_the_merge_still_flags(self):
        for done, concl, reason in (("2026-12-10T10:31:00Z", "failure", "MERGED_RED_CI:privacy=failure"),
                                    ("2026-12-10T11:01:00Z", "success", "MERGED_BEFORE_CI:privacy")):
            with self.subTest(reason=reason):
                rc, out = self.edited("2026-12-10T10:30:00Z", done, concl=concl)
                self.assertEqual(rc, 1, out)
                self.assertIn(reason, out)

    def test_on_an_open_pr_a_repeat_must_be_green_now(self):
        began, done = "2026-12-10T10:30:00Z", "2026-12-10T10:31:00Z"
        rc, out = self.edited(began, done, merged=None)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 check(s) green before it, 2 of 2 green now, 0 still running", out)
        for at, concl in ((done, "failure"), (None, None)):
            with self.subTest(concl=concl):
                rc, out = self.edited(began, at, merged=None, concl=concl)
                self.assertEqual(rc, 1, out)
                self.assertIn("CLEAN_BEFORE_CI:privacy", out)

    def test_an_unreadable_workflow_list_is_cannot_read(self):
        rc, out = self.edited("2026-12-10T11:30:00Z", "2026-12-10T11:31:00Z", fail=("/actions/runs",))
        self.assertEqual(rc, 2, out)
        self.assertIn("CANNOT_READ workflow runs", out)


class RunningNow(unittest.TestCase):
    """zorca 73, round 5: "0 still running" was printed while a rerun was in progress."""

    LATER = "2026-12-10T10:30:00Z"

    def open_pr(self, extra=" pending CI green", **pull):
        rc, out = audit({1: dict({"head": H, "comments": [verdict("CLEAN", extra=extra)]}, **pull)})
        self.assertEqual(rc, 0, out)
        return out

    def test_a_rerun_in_progress_counts_as_running(self):
        rerun = run("test", done=None, concl=None, status="in_progress")
        self.assertIn("0 of 1 green now, 1 still running", self.open_pr(runs=[run("test", done=self.LATER), rerun]))

    def test_a_rerun_after_a_plain_clean_is_counted_too(self):
        rerun = run("test", done=None, concl=None, status="in_progress")
        self.assertIn("0 of 1 green now, 1 still running", self.open_pr(extra="", runs=[run("test"), rerun]))

    def test_a_commit_status_back_to_pending_counts_as_running(self):
        entry = lambda state, at: {"context": "vercel", "state": state, "updated_at": at}
        first, green = entry("pending", "2026-12-10T10:20:00Z"), entry("success", self.LATER)
        again = entry("pending", "2026-12-10T10:40:00Z")  # GitHub lists the newest first
        self.assertIn("0 of 1 green now, 1 still running", self.open_pr(statuses=[again, green, first]))
        self.assertIn("1 of 1 green now, 0 still running", self.open_pr(statuses=[green, first]))


class OpenAndFailClosed(unittest.TestCase):
    def test_an_open_row_exits_0_so_the_text_must_ask_a_gate_for_ok(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("NEEDS_WORK")]}})
        self.assertEqual(rc, 0, out)
        self.assertIn("OPEN newest verdict NEEDS_WORK", out)
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            readme = " ".join(f.read().split())
        for text in (readme, " ".join(VA.__doc__.split())):
            self.assertIn("require exit 0 and a row that reads", text)

    def test_open_ungraded_is_not_a_fault(self):
        rc, out = audit({1: {"head": H}})
        self.assertEqual(rc, 0)
        self.assertIn("OPEN newest verdict UNGRADED", out)

    def test_unreadable_comments_is_cannot_read_not_ok(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z"}}, fail=["/issues/"])
        self.assertEqual(rc, 2)
        self.assertIn("CANNOT_READ comments", out)

    def test_unreadable_checks_is_cannot_read(self):
        rc, out = audit({1: {"head": H, "comments": [verdict("CLEAN")]}}, fail=["/check-runs"])
        self.assertEqual(rc, 2)
        self.assertIn("CANNOT_READ check-runs", out)

    def test_cannot_read_outranks_a_flag(self):
        rc, out = audit({1: {"head": H, "merged_at": "2026-12-10T11:00:00Z"},
                         2: {"head": H2, "comments": [verdict("CLEAN", head=H2)]}}, fail=["/issues/2/"])
        self.assertEqual(rc, 2)
        self.assertIn("1 flag, 1 cannot read", out)

    def test_merged_since_reads_the_list(self):
        rc, out = audit({7: {"head": H, "merged_at": "2026-12-10T11:00:00Z"}},
                        argv=[R, "--merged-since", "2026-12-01"])
        self.assertEqual(rc, 1)
        self.assertIn("acme/widgets#7 FLAG", out)

    def test_a_merged_list_cut_at_the_limit_is_cannot_read_not_clean(self):
        # Mac review, 2026-12-24: three merges, the oldest with no verdict, --limit 2 read as clean.
        ok = lambda h: {"head": h, "merged_at": "2026-12-10T11:00:00Z", "comments": [verdict("CLEAN", head=h)],
                        "runs": [run("ci")]}
        pulls = {1: {"head": "c" * 40, "merged_at": "2026-12-10T11:00:00Z"}, 2: ok(H), 3: ok(H2)}
        rc, out = audit(pulls, argv=[R, "--merged-since", "2026-12-01", "--limit", "2"])
        self.assertEqual(rc, 2, out)
        self.assertIn("CANNOT_READ acme/widgets merged PR list cut at --limit 2", out)
        self.assertIn("acme/widgets#2 OK", out)
        self.assertIn("acme/widgets#3 OK", out)
        self.assertNotIn("acme/widgets#1 ", out)
        self.assertIn("checked 2: 0 flag, 0 cannot read", out)
        rc, out = audit(pulls, argv=[R, "--merged-since", "2026-12-01", "--limit", "2", "--json"])
        self.assertEqual((rc, json.loads(out)["exit"]), (2, 2))
        self.assertIn("cut at --limit 2", json.loads(out)["cannot_read"])
        # A list of exactly the limit is whole: the faulty PR is read and flagged.
        rc, out = audit(pulls, argv=[R, "--merged-since", "2026-12-01", "--limit", "3"])
        self.assertEqual(rc, 1, out)
        self.assertIn("acme/widgets#1 FLAG", out)
        self.assertNotIn("CANNOT_READ", out)

    def test_a_bad_merged_since_date_is_refused_before_any_read(self):
        for since in ("2026-13-01", "2026-02-30", "2026-12-1", "12/01/2026", "yesterday", "2026-12-01 ", "9999-01-01"):
            with self.subTest(since=since):
                fake, out = FakeGh({}), io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = VA.main([R, "--merged-since", since], gh=VA.Gh(fake))
                self.assertEqual(rc, 2, out.getvalue())
                self.assertIn("CANNOT_READ args: --merged-since", out.getvalue())
                self.assertEqual(fake.calls, [])

    def test_bad_args_refused(self):
        self.assertEqual(audit({}, argv=["not-a-repo", "1"])[0], 2)
        self.assertEqual(audit({}, argv=[R])[0], 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
