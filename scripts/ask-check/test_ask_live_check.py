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


def fake(pr=None, ready="READY", view_rc=0, ready_rc=0):
    """A runner that answers gh pr view with `pr` and zao-merge-ready with `ready`."""
    pr = {"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": GREEN_RUN} if pr is None else pr
    calls = []

    def runner(cmd):
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "view"]:
            return view_rc, json.dumps(pr)
        if cmd[0] == "zao-merge-ready":
            ref = f"{cmd[1]}#{cmd[2]}"
            return ready_rc, f"{ready:<10} {ref}  detail\n"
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
