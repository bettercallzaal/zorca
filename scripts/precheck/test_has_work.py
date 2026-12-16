#!/usr/bin/env python3
"""Tests for scripts/precheck/has-work. No network: the POST is injected.

Run: python3 scripts/precheck/test_has_work.py
"""
import datetime
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.environ.get("HAS_WORK_TARGET", os.path.join(HERE, "has-work"))
_loader = importlib.machinery.SourceFileLoader("has_work", TARGET)
_spec = importlib.util.spec_from_loader("has_work", _loader)
hw = importlib.util.module_from_spec(_spec)
_loader.exec_module(hw)

NOW = datetime.datetime(2026, 12, 8, 20, 0, 0, tzinfo=datetime.timezone.utc)


def poster(replies, seen=None):
    """A fake POST that returns the given (code, data) replies in order."""
    it = iter(replies)

    def post(token, body):
        if seen is not None:
            seen.append(body)
        return next(it)
    return post


class Filters(unittest.TestCase):
    def test_urgent_filter(self):
        f = hw.build_filter("urgent", "Orca orchestrator", "select", NOW)
        self.assertIn({"property": "Agent", "select": {"equals": "Orca orchestrator"}}, f["and"])
        self.assertIn({"property": "Status", "select": {"equals": "Open"}}, f["and"])
        self.assertIn({"property": "Urgent", "checkbox": {"equals": True}}, f["and"])
        self.assertIn({"timestamp": "created_time",
                       "created_time": {"on_or_after": "2026-12-07T20:00:00Z"}}, f["and"])

    def test_tick_filter_covers_in_flight(self):
        f = hw.build_filter("tick", "A", "status", NOW)
        names = [c["status"]["equals"] for c in f["and"][1]["or"]]
        self.assertEqual(names, ["Open", "Claimed", "Doing"])

    def test_cleanup_filter_has_no_agent_and_skips_checked_rows(self):
        f = hw.build_filter("cleanup", "A", "select", NOW)
        self.assertEqual(f, {"and": [
            {"property": "Status", "select": {"equals": "Needs check"}},
            {"property": "Result", "rich_text": {"does_not_contain": "[Cleanup bot, Mac]"}},
        ]})


class HasRows(unittest.TestCase):
    def test_rows_found(self):
        self.assertTrue(hw.has_rows("tick", "A", "t", post=poster([(200, {"results": [{"id": "page-1"}]})]), now=NOW))

    def test_no_rows(self):
        self.assertFalse(hw.has_rows("tick", "A", "t", post=poster([(200, {"results": []})]), now=NOW))

    def test_400_retries_with_select(self):
        seen = []
        got = hw.has_rows("cleanup", "A", "t",
                          post=poster([(400, None), (200, {"results": [{"id": "page-1"}]})], seen), now=NOW)
        self.assertTrue(got)
        self.assertIn("status", seen[0]["filter"]["and"][0])
        self.assertIn("select", seen[1]["filter"]["and"][0])

    def test_401_raises(self):
        with self.assertRaises(RuntimeError):
            hw.has_rows("tick", "A", "t", post=poster([(401, None)]), now=NOW)

    def test_malformed_200_raises(self):
        with self.assertRaises(RuntimeError):
            hw.has_rows("tick", "A", "t", post=poster([(200, {"oops": 1})]), now=NOW)

    def test_malformed_result_rows_fail_closed(self):
        for row in (None, {}, {"id": ""}, {"id": 42}):
            with self.subTest(row=row), self.assertRaises(RuntimeError):
                hw.has_rows("tick", "A", "t",
                            post=poster([(200, {"results": [row]})]), now=NOW)


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False)
        self.tmp.write("OTHER=1\nexport NOTION_TOKEN='fixture-not-a-real-token'\n")
        self.tmp.close()
        os.environ["ZORCA_PRECHECK_ENV"] = self.tmp.name

    def tearDown(self):
        os.unlink(self.tmp.name)
        os.environ.pop("ZORCA_PRECHECK_ENV", None)

    def test_work_found_exits_0(self):
        self.assertEqual(hw.main(["x", "tick"], post=poster([(200, {"results": [{"id": "page-1"}]})])), 0)

    def test_no_work_exits_1(self):
        self.assertEqual(hw.main(["x", "urgent"], post=poster([(200, {"results": []})])), 1)

    def test_api_error_fails_closed(self):
        self.assertEqual(hw.main(["x", "tick"], post=poster([(500, None)])), 2)

    def test_missing_token_fails_closed(self):
        os.environ["ZORCA_PRECHECK_ENV"] = self.tmp.name + ".missing"
        called = []
        self.assertEqual(hw.main(["x", "tick"], post=poster([], called)), 2)
        self.assertEqual(called, [])

    def test_corrupt_token_file_fails_closed_with_exit_2(self):
        with open(self.tmp.name, "wb") as stream:
            stream.write(b"NOTION_TOKEN=\xff\n")
        called = []
        self.assertEqual(hw.main(["x", "tick"], post=poster([], called)), 2)
        self.assertEqual(called, [])

    def test_network_exception_fails_closed(self):
        def broken_post(token, body):
            raise OSError("fixture network unavailable")
        self.assertEqual(hw.main(["x", "tick"], post=broken_post), 2)

    def test_failure_output_does_not_say_run_anyway(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            hw.main(["x", "tick"], post=poster([(500, None)]))
        self.assertIn("PRECHECK BLOCKED", buf.getvalue())
        self.assertIn("skipping run", buf.getvalue())
        self.assertNotIn("running anyway", buf.getvalue())

    def test_bad_mode_exits_2(self):
        self.assertEqual(hw.main(["x", "nope"]), 2)
        self.assertEqual(hw.main(["x"]), 2)

    def test_agent_flag(self):
        seen = []
        hw.main(["x", "tick", "--agent", "Desktop coordinator"],
                post=poster([(200, {"results": []})], seen))
        self.assertEqual(seen[0]["filter"]["and"][0]["select"]["equals"], "Desktop coordinator")

    def test_token_value_never_printed(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            hw.main(["x", "tick"], post=poster([(500, None)]))
        self.assertNotIn("fixture-not-a-real-token", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
