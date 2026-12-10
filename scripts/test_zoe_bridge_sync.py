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
            self.assertTrue(any("zoe-task-" in f and "ship-singapore-page" in f for f in files))
            self.assertTrue(any("zoe-dec-" in f and "merge-fractal-bot-42" in f for f in files))

    def test_pushed_fleet_snapshot_strips_snippets_previews_and_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".zao" / "auto-orders").mkdir(parents=True)
            pushed = {}

            def fake_ssh(host, cmd, stdin_data=None, timeout=15):
                if stdin_data is not None and "fleet-state.json" in cmd:
                    pushed["fleet"] = stdin_data
                    return 0, "", ""
                return 0, json.dumps({"tasks": [], "decisions": []}), ""

            raw_snapshot = {
                "generated_at": "15:10 EST",
                "week_pct": 4,
                "total_working": 1,
                "private_extra": "SECRET_EXTRA_LEAK",
                "system": {
                    "zoe": "ok",
                    "auto_orders": {
                        "inbox": [{"name": "a.md", "preview": "PRIVATE_ORDER_BODY_LEAK"}],
                        "done": [{"name": "b.md", "preview": "OLD_BODY_LEAK"}],
                    },
                    "ssd": {"avail": "40G", "size": "228G", "pct_free": 18},
                },
                "mac": {
                    "reachable": True,
                    "working_count": 1,
                    "panes": [{
                        "handle": "term_secret123",
                        "title": "Mac tick",
                        "state": "WORKING",
                        "ctx": 15,
                        "week": 4,
                        "cold": False,
                        "snippet": "PRIVATE_TERMINAL_PROMPT_LEAK",
                    }],
                    "automations": [{
                        "name": "Mac hourly tick",
                        "enabled": True,
                        "reuse": True,
                        "precheck": "/secret/path/cmd --arg",
                    }],
                },
                "desktop": {
                    "reachable": True,
                    "working_count": 0,
                    "panes": [{"title": "Desk", "state": "IDLE", "snippet": "DESKTOP_SNIPPET_LEAK"}],
                    "automations": [],
                },
                "prs": {
                    "total_open": 1,
                    "inspected": 1,
                    "ready": [{"repo": "bettercallzaal/zorca", "number": 33, "title": "test", "url": "https://x", "head": "a"*40, "mergeable": "MERGEABLE", "draft": False, "ci": "GREEN", "verdict": "CLEAN", "verdict_pinned": True, "merge_cmd": "zao-merge ...", "raw_body": "RAW_BODY_LEAK"}],
                    "attention": [],
                },
            }

            zb.sync_once(
                home=home,
                ssh_fn=fake_ssh,
                fetch_fn=lambda url: raw_snapshot,
                now=NOW,
            )
            self.assertIn("fleet", pushed)
            raw_text = pushed["fleet"]
            for forbidden in (
                "PRIVATE_TERMINAL_PROMPT_LEAK",
                "DESKTOP_SNIPPET_LEAK",
                "PRIVATE_ORDER_BODY_LEAK",
                "OLD_BODY_LEAK",
                "SECRET_EXTRA_LEAK",
                "RAW_BODY_LEAK",
                "term_secret123",
                "/secret/path/cmd",
            ):
                self.assertNotIn(forbidden, raw_text)
            parsed = json.loads(raw_text)
            self.assertEqual(parsed["week_pct"], 4)
            self.assertEqual(parsed["system"]["auto_orders_counts"], {"inbox": 1, "done": 1})
            self.assertEqual(parsed["mac"]["panes"][0]["title"], "Mac tick")
            self.assertTrue(parsed["mac"]["automations"][0]["has_precheck"])
            self.assertEqual(parsed["prs"]["ready"][0]["number"], 33)

    def test_same_title_tasks_in_same_minute_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cursor_file = home / ".zao" / "zoe-bridge-cursor.json"
            cursor_file.parent.mkdir(parents=True)
            cursor_file.write_text(json.dumps({"seen_task_ids": [], "seen_decision_ids": []}))

            def fake_ssh(host, cmd, stdin_data=None, timeout=15):
                if stdin_data is not None:
                    return 0, "", ""
                return 0, json.dumps({
                    "tasks": [
                        {"id": "t-101", "title": "Fix WaveWarZ", "description": "FIRST_TASK_BODY"},
                        {"id": "t-102", "title": "Fix WaveWarZ", "description": "SECOND_TASK_BODY"},
                    ],
                    "decisions": [
                        {"id": "d-201", "decision": "Approve launch", "rationale": "FIRST_DEC_BODY"},
                        {"id": "d-202", "decision": "Approve launch", "rationale": "SECOND_DEC_BODY"},
                    ],
                }), ""

            res = zb.sync_once(
                home=home,
                ssh_fn=fake_ssh,
                fetch_fn=lambda url: {"week_pct": 4},
                now=NOW,
            )
            self.assertEqual(res["pulled_tasks"], 2)
            self.assertEqual(res["pulled_decisions"], 2)
            files = sorted((home / ".zao" / "auto-orders" / "inbox").glob("*.md"))
            self.assertEqual(len(files), 4)
            combined = "\n".join(p.read_text(encoding="utf-8") for p in files)
            for marker in ("FIRST_TASK_BODY", "SECOND_TASK_BODY", "FIRST_DEC_BODY", "SECOND_DEC_BODY"):
                self.assertIn(marker, combined)

    def test_retry_after_partial_write_before_cursor_save_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            inbox = home / ".zao" / "auto-orders" / "inbox"
            done = home / ".zao" / "auto-orders" / "done"
            inbox.mkdir(parents=True)
            done.mkdir(parents=True)
            cursor_file = home / ".zao" / "zoe-bridge-cursor.json"
            cursor_file.write_text(json.dumps({"seen_task_ids": [], "seen_decision_ids": []}))

            # Simulate crash after writing t-501 into inbox/ and d-601 already moved to done/,
            # BEFORE cursor_file recorded either ID.
            t_item = {"id": "t-501", "title": "Crash retry task", "description": "BODY"}
            d_item = {"id": "d-601", "decision": "Crash retry dec", "rationale": "WHY"}
            md_t, fn_t = zb.format_auto_order_md("task", t_item, now=NOW)
            md_d, fn_d = zb.format_auto_order_md("decision", d_item, now=NOW)
            (inbox / fn_t).write_text(md_t, encoding="utf-8")
            (done / fn_d).write_text(md_d, encoding="utf-8")

            def fake_ssh(host, cmd, stdin_data=None, timeout=15):
                if stdin_data is not None:
                    return 0, "", ""
                return 0, json.dumps({"tasks": [t_item], "decisions": [d_item]}), ""

            res = zb.sync_once(
                home=home,
                ssh_fn=fake_ssh,
                fetch_fn=lambda url: {"week_pct": 4},
                now=NOW,
            )
            self.assertEqual(res["pulled_tasks"], 0)
            self.assertEqual(res["pulled_decisions"], 0)
            self.assertEqual(len(list(inbox.glob("*.md"))), 1)
            self.assertEqual(len(list(done.glob("*.md"))), 1)
            saved = json.loads(cursor_file.read_text(encoding="utf-8"))
            self.assertIn("t-501", saved["seen_task_ids"])
            self.assertIn("d-601", saved["seen_decision_ids"])

    def test_failed_write_never_exposes_partial_md_and_retries_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            inbox = home / ".zao" / "auto-orders" / "inbox"
            inbox.mkdir(parents=True)
            t_item = {"id": "t-777", "title": "Interrupted write", "description": "FULL_CONTENT"}
            md_t, fn_t = zb.format_auto_order_md("task", t_item, now=NOW)

            # Simulate an interrupted write (error mid-write) by mocking os.fdopen to raise
            # after opening the file, which fails on the old O_EXCL direct-to-final implementation
            # because the truncated final .md file stays behind in inbox/.
            orig_fdopen = os.fdopen

            def boom_fdopen(fd, *args, **kwargs):
                os.write(fd, b"# partial")
                os.close(fd)
                raise OSError("simulated crash mid-write")

            os.fdopen = boom_fdopen
            try:
                with self.assertRaises(OSError):
                    zb.write_unique_file(inbox, fn_t, md_t)
            finally:
                os.fdopen = orig_fdopen

            # After crash: NO .md file exists in inbox/, and item_already_imported is False
            self.assertEqual(list(inbox.glob("*.md")), [])
            self.assertFalse(zb.item_already_imported(home / ".zao" / "auto-orders", "task", "t-777"))

            # Subsequent clean write publishes the complete file
            dest = zb.write_unique_file(inbox, fn_t, md_t)
            self.assertEqual(dest.read_text(encoding="utf-8"), md_t)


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
