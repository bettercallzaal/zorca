#!/usr/bin/env python3
"""Tests for scripts/precheck/pane-guard. Orca, memory and notifier are stubbed.

Run: python -m unittest scripts/precheck/test_pane_guard.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("pane_guard_under_test", os.path.join(HERE, "pane-guard"))
_spec = importlib.util.spec_from_loader("pane_guard_under_test", _loader)
pg = importlib.util.module_from_spec(_spec)
_loader.exec_module(pg)


def run(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(*a, **k)
    return code, buf.getvalue()


class CheckTests(unittest.TestCase):
    def setUp(self):
        for v in ("ZAO_PANE_CAP", "ZAO_MEM_MAX"):
            os.environ.pop(v, None)

    def test_under_cap(self):
        code, out = run(pg.cmd_check, [], mem=lambda: (32.0, 58.0), terminals=lambda: 9)
        self.assertEqual(code, 0)

    def test_at_cap(self):
        code, out = run(pg.cmd_check, [], mem=lambda: (32.0, 58.0), terminals=lambda: 12)
        self.assertEqual(code, 3)
        self.assertIn("12 open terminals", out)
        self.assertEqual(len(out.strip().splitlines()), 1)

    def test_cap_override_flag(self):
        code, _ = run(pg.cmd_check, ["--cap", "20"], mem=lambda: (32.0, 58.0), terminals=lambda: 15)
        self.assertEqual(code, 0)

    def test_cap_override_env(self):
        os.environ["ZAO_PANE_CAP"] = "5"
        try:
            code, _ = run(pg.cmd_check, [], mem=lambda: (32.0, 58.0), terminals=lambda: 9)
        finally:
            os.environ.pop("ZAO_PANE_CAP")
        self.assertEqual(code, 3)

    def test_memory_over_line(self):
        code, out = run(pg.cmd_check, [], mem=lambda: (32.0, 90.0), terminals=lambda: 3)
        self.assertEqual(code, 3)
        self.assertIn("memory 90.0%", out)

    def test_memory_unknown(self):
        code, out = run(pg.cmd_check, [], mem=lambda: (None, None), terminals=lambda: 3)
        self.assertEqual(code, 3)
        self.assertIn("UNKNOWN", out)

    def test_bad_args(self):
        code, _ = run(pg.cmd_check, ["--bogus"])
        self.assertEqual(code, 2)


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.stamp = os.path.join(self.tmp, "stamp")
        self.reaps = []
        self.sent = []
        for v in ("ZAO_PANE_NOTIFY", "ZAO_MEM_MAX"):
            os.environ.pop(v, None)
        os.environ["ZAO_PANE_NOTIFY"] = "fake-notifier"

    def tearDown(self):
        os.environ.pop("ZAO_PANE_NOTIFY", None)

    def sweep(self, args, pct=90.0, now=1000.0):
        return run(
            pg.cmd_sweep, args,
            mem=lambda: (32.0, pct), terminals=lambda: 9, procs=lambda: 8,
            reaper=lambda p, k, d: self.reaps.append((list(p), k, d)) or "REAP STALE TABS: ok",
            notifier=lambda c, m: self.sent.append((c, m)),
            stamp_file=self.stamp, now=lambda: now,
        )

    def test_reaper_gets_only_config_prefixes(self):
        code, _ = self.sweep([], pct=10.0)
        self.assertEqual(code, 0)
        prefixes, keep, dry = self.reaps[0]
        self.assertEqual(prefixes, ["Desktop hourly tick run", "Cleanup bot hourly", "Nightly day prep"])
        self.assertEqual(keep, 1)
        self.assertFalse(dry)
        self.assertEqual(self.sent, [])

    def test_reaper_command_has_no_all_or_tab(self):
        captured = []

        class P:
            stdout = ""

        orig = pg.subprocess.run
        pg.subprocess.run = lambda cmd, **k: captured.append(cmd) or P()
        try:
            pg.run_reaper(["A"], 1, False)
        finally:
            pg.subprocess.run = orig
        cmd = captured[0]
        self.assertNotIn("--all", cmd)
        self.assertNotIn("--tab", cmd)
        self.assertEqual(cmd.count("--title-prefix"), 1)
        self.assertNotIn("--title", cmd)

    def test_notify_once_then_rate_limited(self):
        code, out = self.sweep([], now=1000.0)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0][1]
        for part in ("32.0 GB", "90.0% used", "9 terminals", "8 claude processes"):
            self.assertIn(part, msg)
        code, out = self.sweep([], now=1000.0 + 600)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("rate-limited", out)
        self.sweep([], now=1000.0 + 3601)
        self.assertEqual(len(self.sent), 2)

    def test_dry_run_sends_nothing(self):
        code, out = self.sweep(["--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(self.sent, [])
        self.assertFalse(os.path.exists(self.stamp))
        self.assertTrue(self.reaps[0][2])
        self.assertIn("would send", out)

    def test_memory_unknown_sweep_still_runs(self):
        code, out = run(
            pg.cmd_sweep, [], mem=lambda: (None, None), terminals=lambda: 1, procs=lambda: 1,
            reaper=lambda p, k, d: self.reaps.append((p, k, d)) or "", notifier=lambda c, m: self.sent.append(m),
            stamp_file=self.stamp, now=lambda: 1.0,
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(self.reaps), 1)
        self.assertEqual(self.sent, [])
        self.assertIn("UNKNOWN", out)

    def test_bad_args_exit_2(self):
        code, _ = self.sweep(["--all"])
        self.assertEqual(code, 2)
        self.assertEqual(self.reaps, [])

    def test_error_still_exits_0(self):
        def boom(p, k, d):
            raise RuntimeError("x")
        code, _ = run(pg.cmd_sweep, [], reaper=boom, stamp_file=self.stamp)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
