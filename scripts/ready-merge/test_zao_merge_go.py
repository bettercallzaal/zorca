#!/usr/bin/env python3
"""Offline unit tests for scripts/ready-merge/zao-merge-go.

Supports `--against FILE` for red-control verification.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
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

    def test_nonzero_zao_merge_but_github_merged_is_not_merge_failed(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 1, "merged on GitHub, then post-merge step failed", ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps({"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": H1}), ""
            if "--verify-main-only" in cmd:
                return 0, f"MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "ZAODEVZ/iman-desk", "number": 263, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            retry_delay=0,
        )
        self.assertTrue(res["merged"][0]["merged"])
        self.assertEqual(res["merged"][0]["merge_sha"], M1)
        self.assertEqual(res["verified"][0]["main_state"], "MAIN-GREEN")

    def test_a_merge_command_that_times_out_is_unknown_and_stops_the_batch(self):
        import subprocess
        merges = []

        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                merges.append(cmd[2])
                if cmd[2] == "2":
                    raise subprocess.TimeoutExpired(cmd, timeout)
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 0, "MAIN-GREEN: main at %s" % M1[:8], ""
            return 1, "", ""

        said = []
        res = zmg.run_batch(
            [{"repo": "o/r", "number": n, "head": H1, "extra_args": []} for n in (1, 2, 3)],
            execute=True,
            skip_failed=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            on_progress=said.append,
            retry_delay=0,
        )
        self.assertEqual(merges, ["1", "2"])  # 3 is never tried
        self.assertEqual([(m["number"], m["merged"], m.get("state")) for m in res["merged"]],
                         [(1, True, None), (2, False, "UNKNOWN")])
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual([v["main_state"] for v in res["verified"]], ["MAIN-GREEN"])
        self.assertIn("MERGE-UNKNOWN", "\n".join(said))
        self.assertIn("=== Done: 1/3 merged", "\n".join(said))
        self.assertIn("MERGE-UNKNOWN  o/r#2", zmg.format_report(res, True))

    def test_zao_merge_saying_merge_state_unknown_is_unknown_not_failed_and_stops_the_batch(self):
        merges = []

        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                merges.append(cmd[2])
                if cmd[2] == "2":  # more than 300 characters in front, so a cut error text would lose the line
                    return 3, "merging\n" + "x" * 400 + "\nMERGE STATE UNKNOWN: gh pr merge timed out after 120s", ""
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 0, "MAIN-GREEN: main at %s" % M1[:8], ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps({"state": "OPEN", "mergedAt": None, "mergeCommit": None}), ""
            return 1, "", ""

        said = []
        res = zmg.run_batch(
            [{"repo": "o/r", "number": n, "head": H1, "extra_args": []} for n in (1, 2, 3)],
            execute=True,
            skip_failed=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            on_progress=said.append,
            retry_delay=0,
        )
        self.assertEqual(merges, ["1", "2"])  # 3 is never tried
        self.assertEqual([(m["number"], m["merged"], m.get("state")) for m in res["merged"]],
                         [(1, True, None), (2, False, "UNKNOWN")])
        self.assertEqual(res["exit_code"], 1)
        self.assertIn("MERGE-UNKNOWN  o/r#2", "\n".join(said))
        self.assertNotIn("MERGE-FAILED", "\n".join(said) + zmg.format_report(res, True))
        self.assertIn("MERGE-UNKNOWN  o/r#2", zmg.format_report(res, True))

    def test_merge_state_unknown_but_github_merged_at_the_pinned_head_counts_as_merged(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 3, "", "MERGE STATE UNKNOWN: gh pr merge timed out after 120s"
            if "--verify-main-only" in cmd:
                return 0, "MAIN-GREEN: main at %s" % M1[:8], ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps({"state": "MERGED", "mergedAt": "2026-12-24T00:00:00Z", "headRefOid": H1,
                                      "mergeCommit": {"oid": M1}}), ""
            return 1, "", ""

        res = zmg.run_batch([{"repo": "o/r", "number": 1, "head": H1, "extra_args": []}], execute=True, runner=fake_runner,
                            meta_fn=lambda r, n, runner=None: (M1, ""), retry_delay=0)
        self.assertEqual([(m["merged"], m.get("state")) for m in res["merged"]], [(True, None)])
        self.assertEqual(res["exit_code"], 1)

    def test_nonzero_zao_merge_and_github_open_stays_merge_failed(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 1, "REFUSED", ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps({"state": "OPEN", "mergedAt": None, "mergeCommit": None}), ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "ZAODEVZ/iman-desk", "number": 263, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            retry_delay=0,
        )
        self.assertFalse(res["merged"][0]["merged"])

    def test_nonzero_zao_merge_and_github_merged_at_other_head_is_not_this_merge(self):
        # Codex and Claude on #69: a PR merged at a head other than the pinned one must not
        # be recorded as this run's merge, and must not reach the main check.
        calls = []

        def fake_runner(cmd, timeout=180):
            calls.append(cmd)
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 1, "REFUSED: head moved", ""
            if cmd[:3] == ["gh", "pr", "view"]:
                self.assertIn("headRefOid", cmd[-1])
                return 0, json.dumps({"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": H2}), ""
            if "--verify-main-only" in cmd:
                return 0, f"MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            return 1, "", ""

        lines = []
        res = zmg.run_batch(
            [{"repo": "ZAODEVZ/iman-desk", "number": 263, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            on_progress=lines.append,
            retry_delay=0,
        )
        self.assertFalse(res["merged"][0]["merged"])
        self.assertEqual(res["merged"][0]["state"], "MERGED-OTHER-HEAD")
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual(res["verified"], [])
        self.assertFalse(any("--verify-main-only" in c for c in calls))
        self.assertTrue(any("MERGED-OTHER-HEAD" in l and H2[:8] in l and H1[:8] in l for l in lines), lines)

    def test_nonzero_zao_merge_github_merged_with_no_head_readable_is_not_this_merge(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 1, "post-merge step failed", ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps({"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}}), ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "ZAODEVZ/iman-desk", "number": 263, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            retry_delay=0,
        )
        self.assertFalse(res["merged"][0]["merged"])
        self.assertEqual(res["merged"][0]["state"], "MERGED-OTHER-HEAD")
        self.assertEqual(res["exit_code"], 1)

    def _three(self, runner, meta=None):
        lines = []
        res = zmg.run_batch(
            [{"repo": "o/r", "number": n, "head": H1, "extra_args": []} for n in (1, 2, 3)],
            execute=True, skip_failed=True, runner=runner, on_progress=lines.append, retry_delay=0,
            meta_fn=meta or (lambda r, n, runner=None: (M1, "")))
        return res, lines

    def test_a_failed_merge_whose_github_read_never_worked_is_unknown_and_stops_the_batch(self):
        """Round 5: gh failing, timing out or answering without a state is not "not merged"."""
        def timed_out(cmd, timeout):
            raise zmg.subprocess.TimeoutExpired(cmd, timeout)
        for name, answer in (("gh fails", lambda c, t: (1, "", "network error")), ("not json", lambda c, t: (0, "oops", "")),
                             ("no state", lambda c, t: (0, "{}", "")), ("a list", lambda c, t: (0, "[]", "")),
                             ("times out", timed_out)):
            with self.subTest(read=name):
                tried = []

                def runner(cmd, timeout=180):
                    if "--dry-run" in cmd:
                        return 0, "DRY RUN: every pre-merge gate passed", ""
                    if "--no-wait-main" in cmd:
                        tried.append(cmd[2])
                        return (1, "error connecting to api.github.com", "") if cmd[2] == "2" else (0, "merged", "")
                    if cmd[:3] == ["gh", "pr", "view"]:
                        return answer(cmd, timeout)
                    return 0, f"MAIN-GREEN: main at {M1[:8]}", ""
                res, lines = self._three(runner)
                self.assertEqual(tried, ["1", "2"], lines)  # 3 is never tried
                self.assertEqual([(m["number"], m["merged"], m.get("state")) for m in res["merged"]],
                                 [(1, True, None), (2, False, "UNKNOWN")])
                self.assertEqual(res["exit_code"], 1)
                self.assertTrue(any("MERGE-UNKNOWN  o/r#2" in l and "could not be read" in l for l in lines), lines)
                self.assertFalse(any("MERGE-FAILED" in l for l in lines), lines)

    def test_control_one_read_that_worked_and_shows_open_is_merge_failed(self):
        reads = []

        def runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return (1, "REFUSED: head moved", "") if cmd[2] == "2" else (0, "merged", "")
            if cmd[:3] == ["gh", "pr", "view"]:
                reads.append(1)
                return (1, "", "flaky") if len(reads) < 3 else (0, json.dumps({"state": "OPEN", "headRefOid": H1}), "")
            return 0, f"MAIN-GREEN: main at {M1[:8]}", ""
        res, lines = self._three(runner)
        self.assertEqual([(m["number"], m["merged"], m.get("state")) for m in res["merged"]],
                         [(1, True, None), (2, False, None), (3, True, None)])
        self.assertTrue(any("MERGE-FAILED   o/r#2" in l for l in lines), lines)
        self.assertEqual(zmg.fetch_merge_truth("o/r", 2, H1, runner=lambda c, timeout=0: (1, "", ""), delay=0), ("UNREADABLE", None))

    def test_the_merged_line_is_on_screen_before_the_follow_up_read(self):
        """Round 5: when the read after a good merge hangs, the PR must already be shown as MERGED."""
        seen = []

        def runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            return 0, "merged", ""

        def meta(repo, number, runner=None):
            seen.append(list(lines))
            if number == 2:
                raise zmg.subprocess.TimeoutExpired(["gh"], 30)
            return M1, ""
        lines = []
        with self.assertRaises(zmg.subprocess.TimeoutExpired):
            zmg.run_batch([{"repo": "o/r", "number": n, "head": H1, "extra_args": []} for n in (1, 2, 3)],
                          execute=True, runner=runner, meta_fn=meta, on_progress=lines.append, retry_delay=0)
        for number, before in zip((1, 2), seen):
            self.assertTrue(any("MERGED         o/r#%d [%s]" % (number, H1[:8]) in l for l in before), before)
        self.assertFalse(any("o/r#3" in l and "MERG" in l for l in lines), lines)  # 3 was never tried, and is not shown as tried
        self.assertTrue(any("MERGE-COMMIT   o/r#1 -> main@%s" % M1[:8] in l for l in lines), lines)

    def test_main_green_only_from_a_line_starting_with_the_green_form_for_this_sha(self):
        # Codex on #69: a zero-exit output that merely contains MAIN-GREEN must not pass.
        for bad in ("warning: not MAIN-GREEN yet, see log",
                    f"MAIN-GREEN: main at {M2[:8]} is clean"):
            def fake_runner(cmd, timeout=180, out=bad):
                if "--dry-run" in cmd:
                    return 0, "DRY RUN: every pre-merge gate passed", ""
                if "--no-wait-main" in cmd:
                    return 0, "merged", ""
                if "--verify-main-only" in cmd:
                    return 0, out, ""
                return 1, "", ""

            res = zmg.run_batch(
                [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
                execute=True,
                runner=fake_runner,
                meta_fn=lambda r, n, runner=None: (M1, ""),
            )
            self.assertNotEqual(res["verified"][0]["main_state"], "MAIN-GREEN", bad)
            self.assertEqual(res["exit_code"], 1, bad)

    def _recovery_batch(self, gh_view, meta_sha=M1, stdout="post-merge step failed"):
        calls = []

        def fake_runner(cmd, timeout=180):
            calls.append(cmd)
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 1, stdout, ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, json.dumps(gh_view), ""
            if "--verify-main-only" in cmd:
                return 0, f"MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "ZAODEVZ/iman-desk", "number": 263, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (meta_sha, ""),
            retry_delay=0,
        )
        return res, calls

    def test_recovery_needs_state_merged_not_just_merged_at(self):
        # Codex on #69 at 16247570: a truthy mergedAt with a non-MERGED state must not recover.
        res, calls = self._recovery_batch(
            {"state": "CLOSED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": H1})
        self.assertFalse(res["merged"][0]["merged"])
        self.assertEqual(res["exit_code"], 1)
        self.assertFalse(any("--verify-main-only" in c for c in calls))

    def test_recovery_with_no_oid_borrows_no_sha_and_fails_verify_missing_sha(self):
        # Codex on #69 at 16247570: no oid in the recovery read must not borrow a sha from
        # zao-merge's stdout or the metadata lookup; it fails as VERIFY-MISSING-SHA.
        res, calls = self._recovery_batch(
            {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": None, "headRefOid": H1},
            meta_sha=M2, stdout=f"merged (squash, pinned)\nMAIN-PENDING: main at {M2[:8]} - still running\npost-merge step failed")
        self.assertEqual(res["verified"][0]["main_state"], "VERIFY-MISSING-SHA")
        self.assertIsNone(res["merged"][0]["merge_sha"])
        self.assertEqual(res["exit_code"], 1)
        self.assertFalse(any("--verify-main-only" in c for c in calls))

    def test_recovery_uses_only_the_recovery_read_oid(self):
        res, calls = self._recovery_batch(
            {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": H1},
            meta_sha=M2, stdout=f"merged (squash, pinned)\nMAIN-PENDING: main at {M2[:8]} - still running\npost-merge step failed")
        self.assertEqual(res["merged"][0]["merge_sha"], M1)
        self.assertEqual(res["verified"][0]["merge_sha"], M1)

    def test_recovered_merge_with_green_main_still_exits_1(self):
        # Codex on #69 at 5790434f: a recovered merge must exit 1 even when main verifies green,
        # because zao-merge itself exited non-zero.
        res, calls = self._recovery_batch(
            {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": H1})
        self.assertTrue(res["merged"][0]["merged"])
        self.assertEqual(res["verified"][0]["main_state"], "MAIN-GREEN")
        self.assertEqual(res["exit_code"], 1)

    def test_recovery_no_oid_keeps_the_merged_flag(self):
        # Codex on #69 at 5790434f: GitHub did merge it, so merged stays True; only verify fails.
        res, _ = self._recovery_batch(
            {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": None, "headRefOid": H1})
        self.assertTrue(res["merged"][0]["merged"])
        self.assertIsNone(res["merged"][0]["merge_sha"])
        self.assertEqual(res["verified"][0]["main_state"], "VERIFY-MISSING-SHA")

    def test_recovery_bad_oid_shapes_are_no_oid(self):
        # Codex on #69 at 5790434f: a whitespace-only, short or non-string oid, or a string
        # mergeCommit, must not count as a merge sha and must not crash the read.
        for mc in ({"oid": "   "}, {"oid": " " + M1[:12] + " "}, {"oid": 12345}, "abc", 7, []):
            res, calls = self._recovery_batch(
                {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": mc, "headRefOid": H1})
            self.assertTrue(res["merged"][0]["merged"], mc)
            self.assertIsNone(res["merged"][0]["merge_sha"], mc)
            self.assertEqual(res["verified"][0]["main_state"], "VERIFY-MISSING-SHA", mc)
            self.assertEqual(res["exit_code"], 1, mc)
            self.assertFalse(any("--verify-main-only" in c for c in calls), mc)

    def test_recovery_non_string_head_is_other_head_not_a_crash(self):
        # Codex on #69 at 5790434f: a numeric or object headRefOid must not crash the read.
        for head in (1234, {"oid": H1}, None):
            res, calls = self._recovery_batch(
                {"state": "MERGED", "mergedAt": "2026-12-14T02:17:00Z", "mergeCommit": {"oid": M1}, "headRefOid": head})
            self.assertFalse(res["merged"][0]["merged"], head)
            self.assertEqual(res["merged"][0]["state"], "MERGED-OTHER-HEAD", head)
            self.assertEqual(res["exit_code"], 1, head)

    def test_indented_main_green_line_is_not_green(self):
        # Codex on #69 at 16247570: strip() before the anchored match let an indented line pass.
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 0, f"   MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
        )
        self.assertNotEqual(res["verified"][0]["main_state"], "MAIN-GREEN")
        self.assertEqual(res["exit_code"], 1)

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

    def test_main_unchecked_is_its_own_state_not_verify_error_and_not_green(self):
        # ORD-2395: zao-merge --verify-main-only on a repo with no push CI prints this
        # line with rc 0 (seen on zoroastrian-hq 19, merge 0bb0b469). It read as
        # VERIFY-ERROR on 5 of 6 merges. It must be MAIN-UNCHECKED, and still not green.
        line = ("MAIN-UNCHECKED: main at 0bb0b469 - no CI seen: the base fede5776 had 0 checks on "
                "both surfaces and none appeared on this commit in 45s, so this repo most likely runs "
                "no CI on push to main. Not a pass: VERIFY is the only check this merge got. If push CI "
                "was just added, re-check with --verify-main-only.")

        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 0, line, ""
            return 1, "", ""

        lines = []
        res = zmg.run_batch(
            [{"repo": "bettercallzaal/zoroastrian-hq", "number": 19, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
            on_progress=lines.append,
        )
        self.assertEqual(res["verified"][0]["main_state"], "MAIN-UNCHECKED")
        self.assertEqual(res["exit_code"], 1)
        self.assertTrue(any("MAIN-UNCHECKED" in l and "no push CI, not a pass" in l for l in lines), lines)

    def test_output_with_no_known_word_is_still_verify_error(self):
        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                return 0, "merged", ""
            if "--verify-main-only" in cmd:
                return 0, "Traceback (most recent call last): boom", ""
            return 1, "", ""

        res = zmg.run_batch(
            [{"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []}],
            execute=True,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1, ""),
        )
        self.assertEqual(res["verified"][0]["main_state"], "VERIFY-ERROR")
        self.assertEqual(res["exit_code"], 1)

    def test_live_progress_streaming_and_deterministic_order(self):
        emitted = []
        barrier = threading.Barrier(2)

        def fake_runner(cmd, timeout=180):
            if "--dry-run" in cmd:
                # Proves parallel preflight: both PRs must enter simultaneously or barrier times out
                barrier.wait(timeout=2.0)
                if "113" in cmd:
                    time.sleep(0.05)
                return 0, "DRY RUN: every pre-merge gate passed", ""
            if "--no-wait-main" in cmd:
                sha = M1 if "113" in cmd else M2
                return 0, f"merged\nMAIN-PENDING: main at {sha[:8]} still running", ""
            if "--verify-main-only" in cmd:
                if cmd[-1] == M1:
                    time.sleep(0.05)
                return 0, f"MAIN-GREEN: main at {cmd[-1][:8]} is clean", ""
            raise AssertionError(f"unexpected cmd: {cmd}")

        entries = [
            {"repo": "bettercallzaal/DJ-ZAO", "number": 113, "head": H1, "extra_args": []},
            {"repo": "bettercallzaal/poidhz", "number": 273, "head": H2, "extra_args": []},
        ]
        res = zmg.run_batch(
            entries,
            execute=True,
            max_workers=2,
            runner=fake_runner,
            meta_fn=lambda r, n, runner=None: (M1 if n == 113 else M2, ""),
            on_progress=emitted.append,
            retry_delay=0,
        )
        self.assertEqual(res["exit_code"], 0)
        # Results preserve original input order even though PR #273 finished first
        self.assertEqual([r["number"] for r in res["preflight"]], [113, 273])
        self.assertEqual([r["number"] for r in res["verified"]], [113, 273])
        joined = "\n".join(emitted)
        self.assertIn("starting 2 PR(s)", joined)
        self.assertIn("[1] Preflight", joined)
        self.assertIn("[2] Fast Merge", joined)
        self.assertIn("MERGING", joined)
        self.assertIn("[3] Parallel MAIN-GREEN Verification", joined)
        self.assertIn("=== Done: 2/2 merged, 2/2 MAIN-GREEN ===", joined)

    def test_preflight_retries_transient_orca_timeout_once(self):
        attempts = {"count": 0}
        emitted = []

        def flaky_runner(cmd, timeout=180):
            attempts["count"] += 1
            if attempts["count"] == 1:
                return 1, "REFUSED: cannot name the caller: orca worktree list timed out after 10 s.\n", ""
            return 0, "DRY RUN: every pre-merge gate passed", ""

        res = zmg.run_batch(
            [{"repo": "bettercallzaal/zorca", "number": 35, "head": H1, "extra_args": []}],
            execute=False,
            runner=flaky_runner,
            on_progress=emitted.append,
            retry_delay=0,
        )
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(res["exit_code"], 0)
        self.assertEqual(res["preflight"][0]["status"], "PASS")
        self.assertTrue(any("RETRY" in line for line in emitted))

    def test_main_streams_once_and_json_stays_pure(self):
        orig_subproc_run = zmg.subprocess.run

        class FakeProc:
            returncode = 0
            stdout = "DRY RUN: every pre-merge gate passed"
            stderr = ""

        try:
            zmg.subprocess.run = lambda *a, **kw: FakeProc()
            with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tf:
                tf.write(f"bettercallzaal/DJ-ZAO 113 {H1}\n")
                batch_path = tf.name
            try:
                buf_text = io.StringIO()
                with contextlib.redirect_stdout(buf_text):
                    rc1 = zmg.main([batch_path])
                self.assertEqual(rc1, 0)
                out_text = buf_text.getvalue()
                self.assertIn("starting 1 PR(s)", out_text)
                self.assertEqual(out_text.count("=== zao-merge-go (DRY-RUN PLAN)"), 1)

                buf_json = io.StringIO()
                with contextlib.redirect_stdout(buf_json):
                    rc2 = zmg.main([batch_path, "--json"])
                self.assertEqual(rc2, 0)
                parsed = json.loads(buf_json.getvalue())
                self.assertEqual(parsed["exit_code"], 0)
                self.assertEqual(parsed["preflight"][0]["status"], "PASS")
            finally:
                os.unlink(batch_path)
        finally:
            zmg.subprocess.run = orig_subproc_run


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
