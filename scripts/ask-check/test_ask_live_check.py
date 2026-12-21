#!/usr/bin/env python3
"""Tests for scripts/ask-check/ask-live-check. No network: gh and zao-merge-ready are injected.

Run: python3 scripts/ask-check/test_ask_live_check.py
Red control: python3 scripts/ask-check/test_ask_live_check.py --against COPY
  runs the same tests on another copy of the script (for example one with the CI gate
  removed), so a reviewer can show the tests fail without the fix. See README.md.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "ask-live-check")
if "--against" in sys.argv:  # red control seam: test another copy of the script
    i = sys.argv.index("--against")
    if i + 1 >= len(sys.argv):
        sys.exit("test_ask_live_check: --against needs a file")
    TARGET = os.path.abspath(sys.argv[i + 1])
    del sys.argv[i:i + 2]
    print(f"testing {TARGET}", file=sys.stderr)
_loader = importlib.machinery.SourceFileLoader("ask_live_check", TARGET)
_spec = importlib.util.spec_from_loader("ask_live_check", _loader)
alc = importlib.util.module_from_spec(_spec)
_loader.exec_module(alc)

HEAD = "a" * 40
GREEN_RUN = [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}]


def fake(pr=None, ready="READY", view_rc=0, ready_rc=None, judged=HEAD, view_raw=None, second=None):
    """A runner that answers gh pr view with `pr` (and the second read with `second`, default
    the same) and zao-merge-ready with `ready` judged at `judged`. ready_rc defaults to the
    real tool's exit: 0 for READY, 1 for any other word. view_raw replaces the JSON text."""
    pr = {"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": GREEN_RUN} if pr is None else pr
    rrc = (0 if ready == "READY" else 1) if ready_rc is None else ready_rc
    calls = []
    views = []

    def runner(cmd):
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            views.append(cmd)
            if view_raw is not None:
                return view_rc, view_raw
            return view_rc, json.dumps(second if (second is not None and len(views) > 1) else pr)
        if cmd[0] == "zao-merge-ready":
            ref = f"{cmd[1]}#{cmd[2]}"
            return rrc, f"{ready:<10} {ref}  CLEAN at {judged}\n"
        raise AssertionError(f"unexpected command {cmd}")
    runner.calls = calls
    return runner


def pr(**kw):
    base = {"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": GREEN_RUN}
    base.update(kw)
    return base


class FindPr(unittest.TestCase):
    def test_url(self):
        self.assertEqual(alc.find_pr("merge https://github.com/bettercallzaal/sparkz/pull/634 now"),
                         ("bettercallzaal", "sparkz", 634))

    def test_full(self):
        self.assertEqual(alc.find_pr("ask 4: bettercallzaal/zaal-dotfiles#1096"), ("bettercallzaal", "zaal-dotfiles", 1096))

    def test_short_gets_default_owner(self):
        self.assertEqual(alc.find_pr("zorca#54 quiet hour"), ("bettercallzaal", "zorca", 54))

    def test_none(self):
        self.assertIsNone(alc.find_pr("approve the VPS trust prompt"))


class CheckLine(unittest.TestCase):
    def test_ready_open_green_passes(self):
        word, ref, why = alc.check_line("merge sparkz#634", runner=fake())
        self.assertEqual((word, ref), ("PASS", "bettercallzaal/sparkz#634"))
        self.assertIn(HEAD, why)

    # The dotfiles 1096 case from ORD-2393: failed checks, still asked.
    def test_red_ci_drops(self):
        run = fake(pr(statusCheckRollup=[{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]))
        word, _, why = alc.check_line("zaal-dotfiles#1096", runner=run)
        self.assertEqual(word, "DROP")
        self.assertIn("CI red", why)

    def test_running_ci_drops(self):
        run = fake(pr(statusCheckRollup=[{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": None}]))
        self.assertIn("CI running", alc.check_line("zorca#54", runner=run)[2])

    def test_no_ci_drops(self):
        self.assertIn("CI none", alc.check_line("zorca#54", runner=fake(pr(statusCheckRollup=[])))[2])

    def test_red_status_context_drops(self):
        run = fake(pr(statusCheckRollup=[{"__typename": "StatusContext", "state": "ERROR"}]))
        self.assertEqual(alc.check_line("zorca#54", runner=run)[0], "DROP")

    def test_not_ready_drops_and_names_the_word(self):
        word, _, why = alc.check_line("sparkz#609", runner=fake(ready="NEEDS_WORK"))
        self.assertEqual(word, "DROP")
        self.assertTrue(why.startswith("NEEDS_WORK"))

    def test_draft_drops_before_any_grade_read(self):
        run = fake(pr(isDraft=True))
        self.assertEqual(alc.check_line("zorca#64", runner=run)[0], "DROP")
        self.assertFalse(any(c[0] == "zao-merge-ready" for c in run.calls))

    def test_merged_drops(self):
        self.assertIn("MERGED", alc.check_line("zorca#44", runner=fake(pr(state="MERGED")))[2])

    def test_gh_failure_is_unknown(self):
        self.assertEqual(alc.check_line("zorca#54", runner=fake(view_rc=1))[0], "UNKNOWN")

    def test_ready_tool_failure_is_unknown(self):
        self.assertEqual(alc.check_line("zorca#54", runner=fake(ready_rc=2))[0], "UNKNOWN")

    def test_ready_tool_unstartable_is_unknown(self):
        def runner(cmd):
            if cmd[0] == "zao-merge-ready":
                return None, ""
            return 0, json.dumps(pr())
        self.assertEqual(alc.check_line("zorca#54", runner=runner)[0], "UNKNOWN")

    # The ORD-2388 case: hands-on work asked for after it was done.
    def test_order_without_pr_is_row_check(self):
        word, ref, why = alc.check_line("ORD-2388: run the VPS steps", runner=fake())
        self.assertEqual((word, ref), ("ROW-CHECK", "ORD-2388"))
        self.assertIn("Result", why)

    def test_plain_ask_is_manual(self):
        self.assertEqual(alc.check_line("pick a date for the call", runner=fake())[0], "MANUAL")


class OddReads(unittest.TestCase):
    """Every odd read is UNKNOWN, never DROP, PASS or a crash (zorca 71 grade 2)."""

    def unknown(self, run):
        word, _, why = alc.check_line("zorca#54", runner=run)
        self.assertEqual(word, "UNKNOWN", why)
        return why

    def test_empty_object_is_unknown(self):
        self.unknown(fake(view_raw="{}"))

    def test_json_null_is_unknown(self):
        self.unknown(fake(view_raw="null"))

    def test_json_list_is_unknown(self):
        self.unknown(fake(view_raw="[]"))

    def test_unknown_state_is_unknown(self):
        self.unknown(fake(pr(state="LOCKED")))

    def test_missing_draft_flag_is_unknown(self):
        p = pr()
        del p["isDraft"]
        self.unknown(fake(p))

    def test_short_head_is_unknown(self):
        self.unknown(fake(pr(headRefOid="abc123")))

    def test_rollup_not_a_list_is_unknown(self):
        self.unknown(fake(pr(statusCheckRollup=None)))

    def test_rollup_at_the_cap_is_unknown(self):
        self.assertIn("cut", self.unknown(fake(pr(statusCheckRollup=GREEN_RUN * 100))))

    def test_ready_with_exit_1_is_unknown(self):
        self.unknown(fake(ready_rc=1))

    def test_not_ready_with_exit_0_is_unknown(self):
        self.unknown(fake(ready="NEEDS_WORK", ready_rc=0))

    def test_garbage_word_with_exit_2_is_unknown(self):
        self.unknown(fake(ready="GARBAGE", ready_rc=2))


class HeadMatch(unittest.TestCase):
    def test_ready_for_another_head_is_unknown(self):
        word, _, why = alc.check_line("zorca#54", runner=fake(judged="b" * 40))
        self.assertEqual(word, "UNKNOWN")
        self.assertIn("b" * 40, why)

    def test_ready_with_no_head_is_unknown(self):
        self.assertEqual(alc.check_line("zorca#54", runner=fake(judged="the head"))[0], "UNKNOWN")

    def test_push_during_the_check_is_unknown(self):
        run = fake(second=pr(headRefOid="c" * 40))
        self.assertEqual(alc.check_line("zorca#54", runner=run)[0], "UNKNOWN")

    def test_draft_flip_during_the_check_is_unknown(self):
        self.assertEqual(alc.check_line("zorca#54", runner=fake(second=pr(isDraft=True)))[0], "UNKNOWN")

    def test_merge_during_the_check_is_unknown(self):
        self.assertEqual(alc.check_line("zorca#54", runner=fake(second=pr(state="MERGED")))[0], "UNKNOWN")

    def test_pass_reads_the_pr_twice(self):
        run = fake()
        self.assertEqual(alc.check_line("zorca#54", runner=run)[0], "PASS")
        self.assertEqual(sum(1 for c in run.calls if c[:3] == ["gh", "pr", "view"]), 2)


class MissingTools(unittest.TestCase):
    """No gh or zao-merge-ready on PATH: each PR line is UNKNOWN, the list still runs."""

    def test_each_pr_line_unknown_order_line_still_checked(self):
        saved = alc.tool_cmd
        alc.tool_cmd = lambda name: None
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = alc.main([], stdin=io.StringIO("zorca#54\nORD-2388 VPS\npick a date\n"))
        finally:
            alc.tool_cmd = saved
        lines = out.getvalue().splitlines()
        self.assertEqual(rc, 2)
        self.assertEqual([ln.split()[1] for ln in lines], ["UNKNOWN", "ROW-CHECK", "MANUAL"])


class Main(unittest.TestCase):
    def run_main(self, text, runner):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = alc.main([], runner=runner, stdin=io.StringIO(text))
        return rc, out.getvalue()

    def test_all_pass_is_0(self):
        rc, out = self.run_main("sparkz#634\n# a comment\n\nzorca#54\n", fake())
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("PASS"), 2)

    def test_any_drop_is_1(self):
        self.assertEqual(self.run_main("sparkz#634\nORD-2388 VPS\n", fake())[0], 1)

    def test_any_unknown_is_2(self):
        self.assertEqual(self.run_main("sparkz#634\n", fake(view_rc=1))[0], 2)

    def test_empty_input_is_2(self):
        self.assertEqual(self.run_main("\n# only a comment\n", fake())[0], 2)

    def test_each_line_keeps_the_ask(self):
        _, out = self.run_main("ask 1: sparkz#634 merge\n", fake())
        self.assertTrue(out.startswith("1. PASS"))
        self.assertIn("| ask 1: sparkz#634 merge", out)


if __name__ == "__main__":
    unittest.main()
