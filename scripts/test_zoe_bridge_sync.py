#!/usr/bin/env python3
"""Offline unit tests for scripts/zoe-bridge-sync.

Supports `--against FILE` for red-control verification.
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "zoe-bridge-sync")


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("zoe_bridge_sync_ut", path)
    spec = importlib.util.spec_from_loader("zoe_bridge_sync_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


zb = None
NOW = datetime.datetime(2026, 12, 10, 15, 5, 0)


class ZoeBridgeSyncTests(unittest.TestCase):
    def test_first_run_seeds_cursor_without_reimporting_historical_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".zao" / "auto-orders").mkdir(parents=True)
            (home / ".zao" / "auto-orders" / "grill-for-zoe.md").write_text("# Grill\n1. Test?\n")
            pushed = []

            def fake_ssh(host, cmd, stdin_data=None, timeout=15):
                if stdin_data is not None:
                    pushed.append((cmd, stdin_data))
                    return 0, "", ""
                return 0, json.dumps({
                    "tasks": [{"id": "old-1", "title": "Old task"}],
                    "decisions": [{"id": "old-d1", "decision": "Old decision"}],
                }), ""

            res = zb.sync_once(
                home=home,
                ssh_fn=fake_ssh,
                fetch_fn=lambda url: {"week_pct": 4},
                now=NOW,
            )
            self.assertTrue(res["pushed_fleet"])
            self.assertTrue(res["pushed_grill"])
            self.assertTrue(res["seeded_cursor"])
            self.assertEqual(res["pulled_tasks"], 0)
            self.assertEqual(res["pulled_decisions"], 0)
            self.assertEqual(len(pushed), 2)

            # Second run with one new task + one new decision writes exactly 2 inbox files
            def fake_ssh_2(host, cmd, stdin_data=None, timeout=15):
                if stdin_data is not None:
                    return 0, "", ""
                return 0, json.dumps({
                    "tasks": [
                        {"id": "old-1", "title": "Old task"},
                        {"id": "new-2", "title": "Ship Singapore page", "description": "Use given so far"},
                    ],
                    "decisions": [
                        {"id": "old-d1", "decision": "Old decision"},
                        {"id": "new-d2", "decision": "Merge fractal-bot #42 tonight", "rationale": "CI green"},
                    ],
                }), ""

            res2 = zb.sync_once(
                home=home,
                ssh_fn=fake_ssh_2,
                fetch_fn=lambda url: {"week_pct": 4},
                now=NOW,
            )
            self.assertFalse(res2["seeded_cursor"])
            self.assertEqual(res2["pulled_tasks"], 1)
            self.assertEqual(res2["pulled_decisions"], 1)
            files = sorted(p.name for p in (home / ".zao" / "auto-orders" / "inbox").glob("*.md"))
            self.assertEqual(len(files), 2)
            self.assertTrue(any("zoe-task-ship-singapore-page" in f for f in files))
            self.assertTrue(any("zoe-dec-merge-fractal-bot-42" in f for f in files))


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
    zb = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
