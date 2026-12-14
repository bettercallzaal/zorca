#!/usr/bin/env python3
"""Tests for scripts/name-canary. Standard library only. No network, no panes.

Run from the repo root:  python3 scripts/test_name_canary.py -v
"""
import importlib.machinery
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("name_canary", os.path.join(HERE, "name-canary"))
_spec = importlib.util.spec_from_loader("name_canary", _loader)
nc = importlib.util.module_from_spec(_spec)
_loader.exec_module(nc)

B = "●"
GOOD = ["  some output", B + " Zaal, ORD-2415 is claimed.", "  Called Notion", "❯ "]
BAD = ["  some output", B + " ORD-2415 is claimed.", "  Called Notion", "❯ "]


class LatestReply(unittest.TestCase):
    def test_tagged_reply_is_ok(self):
        self.assertEqual(nc.verdict(GOOD)[0], "ok")

    def test_missing_tag_is_a_miss(self):
        self.assertEqual(nc.verdict(BAD), ("miss", "ORD-2415 is claimed."))

    def test_tool_call_and_notices_are_not_replies(self):
        lines = [B + " Zaal, done.", B + " Bash(git status)", B + ' Agent "x" finished',
                 B + ' Task "y" completed in background', B + " notion-fetch(id)"]
        self.assertEqual(nc.verdict(lines), ("ok", "Zaal, done."))

    def test_no_reply_on_screen(self):
        self.assertEqual(nc.verdict(["  Called Notion", "❯ "])[0], "noreply")

    def test_mac_bullet(self):
        self.assertEqual(nc.verdict(["⏺ Zaal, hi"])[0], "ok")

    def test_status_bar_and_elapsed_notices_are_not_replies(self):
        lines = [B + " Zaal, real reply", "  " + B + " main", B + " Running red controls \u00b7 2m 0s",
                 B + " Running 1 shell command \u00b7 7s \u2193"]
        self.assertEqual(nc.verdict(lines), ("ok", "Zaal, real reply"))

    def test_latest_reply_wins(self):
        self.assertEqual(nc.verdict([B + " Zaal, old", B + " new without tag"])[0], "miss")


class Step(unittest.TestCase):
    def test_one_miss_does_not_flag_two_do(self):
        st = {}
        self.assertFalse(nc.step(st, "p", ("miss", "a"), 1000))
        self.assertTrue(nc.step(st, "p", ("miss", "b"), 1600))

    def test_same_reply_seen_twice_is_one_miss(self):
        st = {}
        nc.step(st, "p", ("miss", "a"), 1000)
        self.assertFalse(nc.step(st, "p", ("miss", "a"), 1600))

    def test_tagged_reply_resets(self):
        st = {}
        nc.step(st, "p", ("miss", "a"), 1000)
        nc.step(st, "p", ("ok", "Zaal, b"), 1100)
        self.assertFalse(nc.step(st, "p", ("miss", "c"), 1200))

    def test_at_most_once_an_hour(self):
        st = {}
        nc.step(st, "p", ("miss", "a"), 0)
        self.assertTrue(nc.step(st, "p", ("miss", "b"), 10))
        self.assertFalse(nc.step(st, "p", ("miss", "c"), 20))
        self.assertTrue(nc.step(st, "p", ("miss", "d"), 10 + nc.HOUR))

    def test_noreply_never_flags(self):
        st = {}
        for t in range(5):
            self.assertFalse(nc.step(st, "p", ("noreply", None), t))


if __name__ == "__main__":
    unittest.main()
