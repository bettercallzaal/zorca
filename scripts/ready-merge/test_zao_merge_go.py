#!/usr/bin/env python3
"""Offline unit tests for scripts/ready-merge/zao-merge-go.

Supports `--against FILE` for red-control verification.
"""
import importlib.machinery
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "zao-merge-go")
H1 = "1" * 40
H2 = "2" * 40
M1 = "a" * 40
M2 = "b" * 40


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("zao_merge_go_ut", path)
    spec = importlib.util.spec_from_loader("zao_merge_go_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


zmg = None


class ZaoMergeGoTests(unittest.TestCase):
    def test_parse_batch_lines_all_formats_and_rejects_short_sha(self):
        a = zmg.parse_batch_line(f"bettercallzaal/DJ-ZAO 113 {H1}")
        self.assertEqual(a, {"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []})

        b = zmg.parse_batch_line(
            f"zao-merge bettercallzaal/zaoonparagraph 161 --head {H2} --allow-shrink README.md --known-red-ok Vercel"
        )
        self.assertEqual(b["extra_args"], ["--allow-shrink", "README.md", "--known-red-ok", "Vercel"])

        c = zmg.parse_batch_line(
            f"READY | bettercallzaal/zorca | https://github.com/bettercallzaal/zorca/pull/33 | {H1} | zao-merge bettercallzaal/zorca 33 --head {H1}"
        )
        self.assertEqual(c["repo"], "bettercallzaal/zorca")
        self.assertEqual(c["number"], 33)

        with self.assertRaises(ValueError):
            zmg.parse_batch_line("bettercallzaal/DJ-ZAO 113 04dd7c38")

    def test_preflight_failure_aborts_before_any_merge(self):
        calls = []

        def fake_runner(cmd, timeout=180):
            calls.append(cmd)
            if "--dry-run" in cmd and "161" in cmd:
                return 1, "REFUSED: 1 path(s) only shrink: README.md\n  --allow-shrink README.md\n", ""
            return 0, "DRY RUN: every pre-merge gate passed", ""

        entries = [
            {"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []},
            {"repo": "bettercallzaal/zaoonparagraph", "number": 161, "head": H2, "extra_args": []},
        ]
        res = zmg.run_batch(entries, execute=True, skip_failed=False, runner=fake_runner)
        self.assertTrue(res["aborted"])
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual(res["merged"], [])
        self.assertTrue(all("--dry-run" in c for c in calls))

    def test_execute_merges_with_no_wait_main_verifies_parallel_and_lists_superseded(self):
        calls = []

        def fake_runner(cmd, timeout=180):
            calls.append(cmd)
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                sha = M1 if "113" in cmd else M2
                return 0, f"merged\nMAIN-PENDING: main at {sha[:8]} still running", ""
            if "--verify-main-only" in cmd:
                return 0, f"MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            raise AssertionError(f"unexpected cmd: {cmd}")

        def fake_meta(repo, number, runner=None):
            if number == 113:
                return M1, "Docs only."
            return M2, "Clean squash (supersedes #272 and #271)."

        entries = [
            {"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []},
            {"repo": "bettercallzaal/poidhz", "number": 273, "head": H2, "extra_args": []},
        ]
        res = zmg.run_batch(entries, execute=True, runner=fake_runner, meta_fn=fake_meta)
        self.assertFalse(res["aborted"])
        self.assertEqual(res["exit_code"], 0)
        self.assertEqual(len(res["merged"]), 2)
        self.assertEqual(len(res["verified"]), 2)
        self.assertTrue(all(v["main_state"] == "MAIN-GREEN" for v in res["verified"]))
        self.assertEqual([s["number"] for s in res["superseded_to_close"]], [271, 272])
        self.assertEqual(sum(1 for c in calls if "--no-wait-main" in c), 2)
        self.assertEqual(sum(1 for c in calls if "--verify-main-only" in c), 2)

    def test_main_red_surfaces_nonzero_exit(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 1, "MAIN-RED: tests failed", ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
        )
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual(res["verified"][0]["main_state"], "MAIN-RED")

    def test_main_pending_unknown_and_missing_sha_all_fail_batch(self):
        # MAIN-PENDING / MAIN-UNKNOWN with rc=0 must still fail exit_code
        for label in ("MAIN-PENDING", "MAIN-UNKNOWN"):
            def fake_runner(cmd, timeout=180, lbl=label):
                if "--dry-run" in cmd:
                    return 0, "DRY RUN: every pre-merge gate passed", ""
                if "--no-wait-main" in cmd:
                    return 0, "merged", ""
                if "--verify-main-only" in cmd:
                    return 0, f"{lbl}: main at {M1[:8]}", ""
                return 1, "", ""

            res = zmg.run_batch(
                [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
                execute=True,
                runner=fake_runner,
                meta_fn=lambda r, n, runner=None: (M1, ""),
            )
            self.assertEqual(res["exit_code"], 1, label)
            self.assertEqual(res["verified"][0]["main_state"], label)

        # Missing merge SHA (neither stdout nor gh meta returns SHA) must fail exit_code
        def no_sha_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 0, "merged with no sha printed", ""
            raise AssertionError("should not call verify without sha")

        res2 = zmg.run_batch(
            [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
            execute=True,
            runner=no_sha_runner,
            meta_fn=lambda r, n, runner=None: (None, ""),
        )
        self.assertEqual(res2["exit_code"], 1)
        self.assertEqual(res2["verified"][0]["main_state"], "VERIFY-MISSING-SHA")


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
    zmg = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
