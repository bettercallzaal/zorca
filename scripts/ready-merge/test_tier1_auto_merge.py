#!/usr/bin/env python3
"""Offline unit tests for scripts/ready-merge/tier1-auto-merge.

Supports `--against FILE` for red-control verification.
"""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "tier1-auto-merge")
H1 = "c" * 40


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("tier1_auto_merge_ut", path)
    spec = importlib.util.spec_from_loader("tier1_auto_merge_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


t1 = None


def make_pr(number=10, title="docs: tidy readme", head=H1, verdict=None, labels=None, draft=False, base="main", mergeable="MERGEABLE"):
    if verdict is None:
        verdict = f"Seat evaluator verdict (read-only), head {head}: **CLEAN**\n"
    return {
        "number": number,
        "title": title,
        "isDraft": draft,
        "baseRefName": base,
        "headRefOid": head,
        "mergeable": mergeable,
        "labels": [{"name": l} for l in (labels or [])],
        "comments": [{"body": verdict}] if verdict else [],
        "url": f"https://github.com/bettercallzaal/zao-vault/pull/{number}",
    }


class Tier1AutoMergeTests(unittest.TestCase):
    def test_refuses_non_class3_held_short_sha_and_non_tier1_repos(self):
        def fake_runner(cmd, env=None, timeout=30):
            if "zao-pr-class" in cmd[0]:
                num = cmd[2]
                return (0, "1\n", "") if num == "11" else (0, "3\n", "")
            return 0, "", ""

        # Non-Tier1 public repo refused
        ok, why, _ = t1.evaluate_candidate("bettercallzaal/sparkz", make_pr(10), runner=fake_runner)
        self.assertFalse(ok)
        self.assertIn("TIER1_REPOS", why)

        # Class 1 (app code) refused even inside Tier1 repo
        ok, why, _ = t1.evaluate_candidate("bettercallzaal/zao-vault", make_pr(11), runner=fake_runner)
        self.assertFalse(ok)
        self.assertIn("Class 3", why)

        # HOLD: title refused
        ok, why, _ = t1.evaluate_candidate("bettercallzaal/zao-vault", make_pr(12, title="HOLD: wait on Zaal"), runner=fake_runner)
        self.assertFalse(ok)
        self.assertIn("held", why)

        # hold: label refused
        ok, why, _ = t1.evaluate_candidate("bettercallzaal/zao-vault", make_pr(13, labels=["hold:zaal"]), runner=fake_runner)
        self.assertFalse(ok)
        self.assertIn("held", why)

        # Short 8-char SHA verdict refused
        ok, why, _ = t1.evaluate_candidate(
            "bettercallzaal/zao-vault",
            make_pr(14, verdict=f"VERDICT: CLEAN at {H1[:8]} (Codex)"),
            runner=fake_runner,
        )
        self.assertFalse(ok)
        self.assertIn("SHORT_SHA_CLEAN", why)

        # Eligible Class 3 with full 40-char CLEAN passes
        ok, _, _ = t1.evaluate_candidate("bettercallzaal/zao-vault", make_pr(15), runner=fake_runner)
        self.assertTrue(ok)

    def setUp(self):
        """A lift for this test only; the real freeze file is never read."""
        fz = t1.merge_freeze
        self.addCleanup(setattr, fz, "FREEZE_FILE", fz.FREEZE_FILE)
        fz.FREEZE_FILE = os.path.join(tempfile.mkdtemp(), "freeze.txt")
        self.freeze("OFF 2026-12-18 test lift\n")

    def freeze(self, text):
        with open(t1.merge_freeze.FREEZE_FILE, "w", encoding="utf-8") as f:
            f.write(text)

    def test_never_executes_without_both_execute_flag_and_env_arming(self):
        merge_calls = []

        def fake_list(repo, runner=None):
            return [make_pr(15)] if repo == "bettercallzaal/zao-vault" else []

        def fake_runner(cmd, env=None, timeout=360):
            if "zao-pr-class" in cmd[0]:
                return 0, "3\n", ""
            merge_calls.append(cmd)
            return 0, "MERGED", ""

        # 1. --execute WITHOUT ZAO_MERGE_TIER1=1 => ZERO merge calls
        rep1 = t1.run_tier1_sweep(execute=True, env={}, list_fn=fake_list, runner=fake_runner)
        self.assertFalse(rep1["armed"])
        self.assertEqual(len(rep1["eligible"]), 1)
        self.assertEqual(merge_calls, [])

        # 2. ZAO_MERGE_TIER1=1 WITHOUT --execute => ZERO merge calls
        rep2 = t1.run_tier1_sweep(execute=False, env={"ZAO_MERGE_TIER1": "1"}, list_fn=fake_list, runner=fake_runner)
        self.assertTrue(rep2["armed"])
        self.assertEqual(len(rep2["eligible"]), 1)
        self.assertEqual(merge_calls, [])

        # 3. BOTH --execute AND ZAO_MERGE_TIER1=1 => invokes zao-merge ... --tier1
        rep3 = t1.run_tier1_sweep(execute=True, env={"ZAO_MERGE_TIER1": "1"}, list_fn=fake_list, runner=fake_runner)
        self.assertEqual(len(rep3["merged"]), 1)
        self.assertEqual(merge_calls, [["zao-merge", "bettercallzaal/zao-vault", "15", "--head", H1, "--tier1"]])

        # 4. The freeze goes back on mid-run => no further merge call
        self.freeze("ON\n")
        rep4 = t1.run_tier1_sweep(execute=True, env={"ZAO_MERGE_TIER1": "1"}, list_fn=fake_list, runner=fake_runner)
        self.assertEqual((len(merge_calls), rep4["merged"]), (1, []))
        self.assertIn("merge freeze is on", rep4["refused_by_tier1"][0]["output"])


if __name__ == "__main__":
    argv = list(sys.argv[1:])
    target = TARGET
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--against" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    t1 = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
