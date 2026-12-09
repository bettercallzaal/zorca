#!/usr/bin/env python3
"""Tests for scripts/precheck/pane-reset. No orca call: the runner is injected.

Run: python3 scripts/precheck/test_pane_reset.py
"""
import contextlib
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("pane_reset", os.path.join(HERE, "pane-reset"))
_spec = importlib.util.spec_from_loader("pane_reset", _loader)
pr = importlib.util.module_from_spec(_spec)
_loader.exec_module(pr)

NOON = datetime.datetime(2026, 12, 9, 12, 0, 0)
MIDNIGHT = datetime.datetime(2026, 12, 9, 0, 30, 0)
PATH = "/w/zorca"
TITLE = "Mac orchestrator hourly tick ORD-1901"


def pane(handle, title, state="WAITING FOR YOU", ctx=63, path=PATH, agent="claude"):
    preview = "old line\n  [%s] Mac  tick  ctx %d%%  week 50%%\n  auto mode on" % (state, ctx)
    return {"handle": handle, "title": title, "worktreePath": path,
            "agentIdentity": agent, "preview": preview}


class Orca:
    """A fake orca. Each `terminal list` returns the next snapshot; sends and closes are recorded."""

    def __init__(self, snapshots, send_code=0, list_code=0, close_code=0):
        self.snapshots = list(snapshots)
        self.sends = []
        self.closes = []
        self.send_code = send_code
        self.list_code = list_code
        self.close_code = close_code

    def __call__(self, args):
        if args[:2] == ["terminal", "list"]:
            snap = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
            return self.list_code, json.dumps({"result": {"terminals": snap}})
        if args[:2] == ["terminal", "send"]:
            self.sends.append(args)
            return self.send_code, "{}"
        if args[:2] == ["terminal", "close"]:
            self.closes.append(args)
            return self.close_code, "{}"
        raise AssertionError("unexpected orca call: %r" % (args,))

    @property
    def acts(self):
        return self.sends + self.closes


def run(orca, extra=(), now=NOON):
    buf = io.StringIO()
    argv = ["x", "--title", TITLE, "--path", PATH] + list(extra)
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = pr.main(argv, run=orca, now=now, sleep=lambda s: None, settle=4)
    return code, buf.getvalue()


class ReadState(unittest.TestCase):
    def test_reads_state_and_ctx(self):
        self.assertEqual(pr.read_state("x\n [WAITING FOR YOU] Mac  t  ctx 57%  week 1%"),
                         ("WAITING FOR YOU", 57))

    def test_last_status_line_wins(self):
        text = "[WORKING] Mac a ctx 10%\nmore\n[WAITING FOR YOU] Mac a ctx 70%"
        self.assertEqual(pr.read_state(text), ("WAITING FOR YOU", 70))

    def test_none_when_absent(self):
        self.assertIsNone(pr.read_state("a codex pane with no status line"))
        self.assertIsNone(pr.read_state(None))


class Reset(unittest.TestCase):
    def test_idle_at_or_over_threshold_closes_the_pane(self):
        orca = Orca([[pane("term_a", TITLE, ctx=63)], []])
        code, out = run(orca)
        self.assertEqual(code, 0)
        self.assertEqual(orca.sends, [])
        self.assertEqual(orca.closes, [["terminal", "close", "--terminal", "term_a", "--json"]])
        self.assertIn("closed the old pane; this run starts a new session", out)

    def test_never_sends_clear(self):
        # Zaal, 06:30 EST Wed Dec 9 2026, ORD-1980: "NO /clear."
        cases = ([pane("term_a", TITLE, ctx=90)],
                 [pane("term_a", TITLE, state="WORKING", ctx=90)],
                 [pane("term_a", TITLE, ctx=12)])
        for snap in cases:
            for extra, now in (((), NOON), (["--nightly-hour", "0"], MIDNIGHT)):
                orca = Orca([snap, []])
                run(orca, extra, now=now)
                for call in orca.acts:
                    self.assertNotIn("/clear", call)

    def test_close_never_takes_the_whole_tab(self):
        # A person may have split the tab: close the one pane, not its neighbours.
        orca = Orca([[pane("term_a", TITLE, ctx=90)], []])
        run(orca)
        self.assertNotIn("--tab", orca.closes[0])
        self.assertNotIn("--all", orca.closes[0])

    def test_exactly_at_threshold_closes(self):
        orca = Orca([[pane("term_a", TITLE, ctx=55)], []])
        run(orca)
        self.assertEqual(len(orca.closes), 1)

    def test_under_threshold_does_nothing(self):
        orca = Orca([[pane("term_a", TITLE, ctx=54)]])
        code, out = run(orca)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("under 55%", out)

    def test_threshold_flag(self):
        orca = Orca([[pane("term_a", TITLE, ctx=30)], []])
        run(orca, ["--threshold", "20"])
        self.assertEqual(len(orca.closes), 1)

    def test_working_pane_over_threshold_gets_compact_and_stays_open(self):
        orca = Orca([[pane("term_a", TITLE, state="WORKING", ctx=90)]])
        code, out = run(orca)
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertEqual(len(orca.sends), 1)
        self.assertEqual(orca.sends[0][2:7], ["--terminal", "term_a", "--text", "/compact", "--enter"])
        self.assertIn("sent /compact, left it open", out)

    def test_working_pane_under_threshold_is_left_alone(self):
        orca = Orca([[pane("term_a", TITLE, state="WORKING", ctx=54)]])
        code, out = run(orca)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("working", out)

    def test_nightly_never_touches_a_working_pane(self):
        orca = Orca([[pane("term_a", TITLE, state="WORKING", ctx=12)]])
        code, out = run(orca, ["--nightly-hour", "0"], now=MIDNIGHT)
        self.assertEqual((code, orca.acts), (0, []))

    def test_unknown_state_does_nothing(self):
        for state in ("REFRESH", "COMPACTING", "STARTING", "SOME NEW STATE"):
            orca = Orca([[pane("term_a", TITLE, state=state, ctx=90)]])
            code, out = run(orca)
            self.assertEqual((code, orca.acts), (0, []), state)
            self.assertIn("not a known state", out)

    def test_no_pane(self):
        orca = Orca([[pane("term_b", "Cleanup bot ORD-1905", ctx=90)]])
        code, out = run(orca)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("no matching pane", out)

    def test_longer_or_different_title_resets_nothing(self):
        # Grader blocker on #26: the title was a substring, case-blind match,
        # so a person's pane that only contained the order id was acted on.
        for state in ("WAITING FOR YOU", "WORKING"):
            for title in (TITLE + "1 human", "my notes about " + TITLE + " thinking",
                          "ORD-1901", "ORD-19011 human", TITLE.lower(), TITLE + " ", " " + TITLE,
                          "Mac orchestrator hourly tick ORD.1901", ""):
                orca = Orca([[pane("term_a", title, state=state, ctx=90)]])
                code, out = run(orca)
                self.assertEqual((code, orca.acts), (0, []), title)
                self.assertIn("no matching pane", out)

    def test_title_is_not_a_pattern(self):
        orca = Orca([[pane("term_a", "anything at all", ctx=90)]])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = pr.main(["x", "--title", ".*", "--path", PATH], run=orca, now=NOON,
                           sleep=lambda s: None, settle=4)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("no matching pane", buf.getvalue())

    def test_two_panes_resets_none(self):
        orca = Orca([[pane("term_a", TITLE, ctx=90), pane("term_b", TITLE, ctx=90)]])
        code, out = run(orca)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("2 panes match", out)

    def test_other_worktree_and_other_agent_ignored(self):
        orca = Orca([[pane("term_a", TITLE, ctx=90, path="/w/other"),
                      pane("term_b", TITLE, ctx=90, agent="codex")]])
        code, out = run(orca)
        self.assertEqual(orca.acts, [])
        self.assertIn("no matching pane", out)

    def test_unreadable_preview_does_nothing(self):
        term = pane("term_a", TITLE)
        term["preview"] = "no status line here"
        orca = Orca([[term]])
        code, out = run(orca)
        self.assertEqual((code, orca.acts), (0, []))
        self.assertIn("could not read", out)

    def test_nightly_closes_an_idle_pane_under_threshold(self):
        orca = Orca([[pane("term_a", TITLE, ctx=12)], []])
        code, out = run(orca, ["--nightly-hour", "0"], now=MIDNIGHT)
        self.assertEqual(len(orca.closes), 1)
        self.assertIn("nightly", out)

    def test_nightly_other_hour_does_nothing(self):
        orca = Orca([[pane("term_a", TITLE, ctx=12)]])
        run(orca, ["--nightly-hour", "0"], now=NOON)
        self.assertEqual(orca.acts, [])

    def test_nightly_empty_pane_does_nothing(self):
        orca = Orca([[pane("term_a", TITLE, ctx=0)]])
        run(orca, ["--nightly-hour", "0"], now=MIDNIGHT)
        self.assertEqual(orca.acts, [])

    def test_close_that_does_not_land_is_reported(self):
        same = [pane("term_a", TITLE, ctx=63)]
        orca = Orca([same, same, same])
        code, out = run(orca)
        self.assertEqual(code, 0)
        self.assertIn("still listed", out)


class FailOpen(unittest.TestCase):
    def test_list_failure_exits_0(self):
        code, out = run(Orca([[]], list_code=1))
        self.assertEqual(code, 0)
        self.assertIn("could not run", out)

    def test_send_failure_exits_0(self):
        orca = Orca([[pane("term_a", TITLE, state="WORKING", ctx=80)]], send_code=1)
        code, out = run(orca)
        self.assertEqual(code, 0)
        self.assertIn("send exited 1", out)

    def test_close_failure_exits_0(self):
        orca = Orca([[pane("term_a", TITLE, ctx=80)]], close_code=1)
        code, out = run(orca)
        self.assertEqual(code, 0)
        self.assertIn("close exited 1", out)

    def test_bad_arguments_exit_2(self):
        for argv in (["x"], ["x", "--path", PATH],
                     ["x", "--title", "a", "--threshold", "abc"],
                     ["x", "--title", "a", "--nightly-hour", "24"],
                     ["x", "--title", "a", "--nope", "1"]):
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                self.assertEqual(pr.main(argv, run=Orca([[]])), 2, argv)


if __name__ == "__main__":
    unittest.main()
