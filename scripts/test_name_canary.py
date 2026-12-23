#!/usr/bin/env python3
"""Tests for scripts/name-canary (ORD-2415). Standard library only. No network, no panes.

Run from the repo root:  python3 scripts/test_name_canary.py -v
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("name_canary", os.path.join(HERE, "name-canary"))
_spec = importlib.util.spec_from_loader("name_canary", _loader)
nc = importlib.util.module_from_spec(_spec)
_loader.exec_module(nc)

B = "\u25cf"


def screen(*replies):
    """A screen with each reply separated by tool output, like a real pane."""
    lines = []
    for i, r in enumerate(replies):
        lines += ["  Called Notion %d" % i, B + " " + r]
    return lines + ["\u276f "]


class Replies(unittest.TestCase):
    def test_tagged_and_untagged(self):
        self.assertEqual([b for _, b in nc.replies(screen("Zaal, done.", "no tag"))],
                         ["Zaal, done.", "no tag"])

    def test_tool_calls_notices_status_bar_spinners_are_not_replies(self):
        lines = [B + " Zaal, real", B + " Bash(git status)", B + ' Agent "x" finished',
                 B + ' Task "y" completed in background', B + " notion-fetch(id)",
                 "  " + B + " main", B + " Running red controls \u00b7 2m 0s",
                 B + " Running 1 shell command \u00b7 7s \u2193"]
        self.assertEqual([b for _, b in nc.replies(lines)], ["Zaal, real"])

    def test_untagged_replies_opening_with_a_tool_word_still_count(self):
        said = ["Read the log, it is fine.", "Write access is fixed.", "Edit done.", "Update: tests pass.",
                "Shell is restored.", "Background work finished.", "Read 3 files and found it."]
        self.assertEqual([b for _, b in nc.replies(screen(*said))], said)

    def test_tool_shapes_opening_with_a_tool_word_are_not_replies(self):
        shapes = ["Read(a.py)", "Write(a.py)", "Edit(a.py)", "Update(a.py)", "Read 1 file", "Read 12 files",
                  "Read 1 file, ran 1 shell command (ctrl+o to expand)", 'Shell "x" completed',
                  'Background command "x" completed (exit code 0)']
        self.assertEqual(nc.replies(screen(*shapes)), [])

    def test_mac_bullet(self):
        self.assertEqual([b for _, b in nc.replies(["\u23fa Zaal, hi"])], ["Zaal, hi"])

    def test_more_tool_shapes_are_not_replies(self):
        shapes = ['Web Search("x")', 'notion - Search (MCP)(query: "x")',
                  'plugin:a:b - do a thing (MCP)', "Update Todos", "Ran 1 command", "Ran 7 commands (+6 \u00b7 x",
                  "Ran 10 commands (2 failed) (ctrl+o to expand)", "Ran (orca orchestration check --terminal t",
                  "Explored 1 file (SKILL.md)", "Checked 1 task", "Ran 6 commands, checked 1 task, killed 1 task (x"]
        self.assertEqual(nc.replies(screen(*shapes)), [])

    def test_monitor_events_are_not_replies(self):
        self.assertEqual(nc.replies(screen('Monitor event: "CI watch"', 'Monitor event: "merge of #1"')), [])

    def test_survey_and_stop_hook_lines_are_not_replies(self):
        shapes = ["How is Claude doing this session? (optional)", "Ran 1 stop hook", "Ran 8 stop hooks"]
        self.assertEqual(nc.replies(screen(*shapes)), [])

    def test_background_agent_launch_lines_are_not_replies(self):
        shapes = ["1 background agent launched", "2 background agents launched",
                  "3 background agents launched (\u2193 to manage)"]
        self.assertEqual(nc.replies(screen(*shapes)), [])

    def test_program_lines_after_a_tagged_reply_do_not_flag(self):
        lines = ["Zaal, watching.", 'Monitor event: "a"', 'Monitor event: "b"']
        st = {}
        self.assertEqual(nc.step(st, "p", screen(*lines), 0), ("ok", False))
        self.assertEqual(st["p"]["misses"], 0)

    def test_sentences_like_program_lines_still_count(self):
        said = ["Monitor event: the build finished.", "How is Claude doing this? Fine.",
                "Ran 8 stop hooks and all passed.", "2 background agents launched, waiting on both."]
        self.assertEqual([b for _, b in nc.replies(screen(*said))], said)

    def test_sentences_like_tool_summaries_still_count(self):
        said = ["Ran 25 tests, all pass.", "Ran 2 commands and both passed.", "Explored the file (it is fine).",
                "Web Search is down.", "Update Todos is done."]
        self.assertEqual([b for _, b in nc.replies(screen(*said))], said)


class Step(unittest.TestCase):
    def test_one_miss_does_not_flag_two_do(self):
        st = {}
        self.assertFalse(nc.step(st, "p", screen("a"), 1000)[1])
        kind, flag = nc.step(st, "p", screen("a", "b"), 1600)
        self.assertEqual(kind, "miss")
        self.assertTrue(flag)

    def test_same_screen_twice_is_not_a_new_miss(self):
        st = {}
        nc.step(st, "p", screen("a"), 1000)
        self.assertEqual(nc.step(st, "p", screen("a"), 1600)[0], "seen")
        self.assertEqual(st["p"]["misses"], 1)

    def test_identical_first_lines_both_count(self):
        st = {}
        nc.step(st, "p", screen("Zaal, x", "Same line"), 0)
        self.assertTrue(nc.step(st, "p", screen("Zaal, x", "Same line", "Same line"), 10)[1])

    def test_one_miss_stays_one_when_the_screen_scrolls(self):
        st = {}
        full = ["one", "two", "three", B + " Zaal, a", "four", "five", "six", B + " no tag", "\u276f "]
        nc.step(st, "p", full, 0)
        for top in range(1, 8):
            self.assertEqual(nc.step(st, "p", full[top:], top), ("seen", False), top)
        self.assertEqual(st["p"]["misses"], 1)

    def test_covered_bottom_is_not_a_new_miss(self):
        st = {}
        nc.step(st, "p", screen("a", "Zaal, b", "c"), 0)
        self.assertEqual(nc.step(st, "p", screen("a", "Zaal, b"), 5)[0], "seen")
        self.assertEqual(nc.step(st, "p", screen("a", "Zaal, b", "c"), 10)[0], "seen")
        self.assertEqual(st["p"]["misses"], 1)

    def test_tagged_reply_between_polls_resets(self):
        st = {}
        nc.step(st, "p", screen("a"), 0)
        # Since the last run: a tagged reply, then an untagged one. Streak is 1, not 2.
        kind, flag = nc.step(st, "p", screen("a", "Zaal, ok", "c"), 10)
        self.assertEqual(kind, "miss")
        self.assertFalse(flag)
        self.assertEqual(st["p"]["misses"], 1)

    def test_tagged_latest_is_ok(self):
        st = {}
        self.assertEqual(nc.step(st, "p", screen("a", "Zaal, b"), 0)[0], "ok")
        self.assertEqual(st["p"]["misses"], 0)

    def test_at_most_once_an_hour(self):
        st = {}
        nc.step(st, "p", screen("a"), 0)
        self.assertTrue(nc.step(st, "p", screen("a", "b"), 10)[1])
        self.assertFalse(nc.step(st, "p", screen("a", "b", "c"), 20)[1])
        self.assertTrue(nc.step(st, "p", screen("a", "b", "c", "d"), 10 + nc.HOUR)[1])

    def test_cooldown_is_per_pane(self):
        st = {}
        for p in ("p1", "p2"):
            nc.step(st, p, screen("a"), 0)
        self.assertTrue(nc.step(st, "p1", screen("a", "b"), 10)[1])
        self.assertTrue(nc.step(st, "p2", screen("a", "b"), 11)[1])

    def test_noreply_never_flags_and_keeps_streak(self):
        st = {}
        nc.step(st, "p", screen("a"), 0)
        self.assertEqual(nc.step(st, "p", ["  Called Notion", "\u276f "], 5)[0], "noreply")
        self.assertEqual(st["p"]["misses"], 1)
        self.assertTrue(nc.step(st, "p", screen("b"), 10)[1])


class StateFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "s.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_cooldown_survives_restart(self):
        st = {}
        nc.step(st, "p", screen("a"), 0)
        self.assertTrue(nc.step(st, "p", screen("a", "b"), 10)[1])
        nc.save_state(self.path, st)
        st2, warn = nc.load_state(self.path)
        self.assertIsNone(warn)
        self.assertFalse(nc.step(st2, "p", screen("a", "b", "c"), 20)[1])

    def test_missing_file_is_a_quiet_first_run(self):
        self.assertEqual(nc.load_state(self.path), ({}, None))

    def test_corrupt_file_is_reported(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        st, warn = nc.load_state(self.path)
        self.assertEqual(st, {})
        self.assertIn("unreadable", warn)

    def test_corrupt_file_makes_main_exit_2(self):
        with open(self.path, "w") as f:
            f.write("[]")
        with mock.patch.object(nc, "panes_orca", return_value=iter([])):
            self.assertEqual(nc.main(["--state", self.path]), 2)

    def test_wrong_shape_is_reported(self):
        for bad in ('{"p": {}}', '{"p": 3}', '{"p": {"misses": "1", "seen": [], "last_flag": null}}',
                    '{"p": {"misses": 1, "seen": 5, "last_flag": null}}',
                    '{"p": {"misses": 1, "seen": [5], "last_flag": null}}',
                    '{"p": {"misses": 1, "seen": [], "last_flag": "x"}}'):
            with open(self.path, "w") as f:
                f.write(bad)
            st, warn = nc.load_state(self.path)
            self.assertEqual(st, {}, bad)
            self.assertIn("unreadable", warn, bad)

    def test_wrong_shape_makes_main_exit_2(self):
        with open(self.path, "w") as f:
            f.write('{"p": {}}')
        with mock.patch.object(nc, "panes_orca", return_value=iter([])):
            self.assertEqual(nc.main(["--state", self.path]), 2)

    def test_saved_state_has_a_valid_shape(self):
        st = {}
        nc.step(st, "p", screen("a"), 0)
        nc.step(st, "q", ["\u276f "], 0)
        nc.save_state(self.path, st)
        self.assertEqual(nc.load_state(self.path), (st, None))

    def test_write_is_atomic_and_leaves_no_temp(self):
        nc.save_state(self.path, {"p": {"misses": 1}})
        self.assertEqual(os.listdir(self.d), ["s.json"])


class NoData(unittest.TestCase):
    """A source or pane that gives nothing to judge is never reported as healthy."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def canary(self, fake_run, *args):
        out = io.StringIO()
        with mock.patch.object(nc, "run", side_effect=fake_run), contextlib.redirect_stdout(out):
            rc = nc.main(["--state", os.path.join(self.d, "s.json")] + list(args))
        return rc, out.getvalue()

    def orca(self, terminals, read=None):
        def fake_run(cmd, timeout=30):
            return json.dumps({"result": {"terminals": terminals}} if cmd[2] == "list" else read)
        return self.canary(fake_run)

    def test_no_panes_is_exit_2(self):
        for terminals in ([], [{"handle": "t1", "title": "powershell"}]):
            rc, out = self.orca(terminals)
            self.assertEqual(rc, 2, terminals)
            self.assertIn("WARN orca: no panes to read", out)

    def test_partial_or_broken_list_is_exit_2(self):
        row = {"handle": "t1", "title": "worker"}
        read = {"result": {"terminal": {"source": "screen", "tail": [B + " Zaal, hi"]}}}
        for listed in ({"terminals": [row], "truncated": True}, {"terminals": [row, {"title": "x"}]},
                       {"terminals": [row, "junk"]}, {"terminals": None}, {}, None):
            def fake_run(cmd, timeout=30, listed=listed):
                return json.dumps({"result": listed} if cmd[2] == "list" else read)
            rc, out = self.canary(fake_run)
            self.assertEqual(rc, 2, listed)
            self.assertIn("SKIP orca: could not read", out, listed)

    def test_list_asks_for_up_to_1000(self):
        calls = []

        def fake_run(cmd, timeout=30):
            calls.append(cmd)
            return json.dumps({"result": {"terminals": []}})
        self.canary(fake_run)
        self.assertEqual(calls[0][3:5], ["--limit", "1000"])

    def test_pane_text_is_never_printed(self):
        def fake_run(cmd, timeout=30):
            if cmd[2] == "list":
                return json.dumps({"result": {"terminals": [{"handle": "t1", "title": "worker"}]}})
            return json.dumps({"result": {"terminal": {"tail": tail}}})
        tail = [B + " token is hunter2"]
        out = self.canary(fake_run)[1]
        tail = [B + " token is hunter2", B + " hunter3"]
        out += self.canary(fake_run)[1]
        self.assertIn("MISS orca:t1", out)
        self.assertIn("FLAG orca:t1", out)
        self.assertNotIn("hunter", out)

    def test_tmux_host_with_no_panes_is_exit_2(self):
        rc, out = self.canary(lambda cmd, timeout=30: "", "--source", "tmux:example-host")
        self.assertEqual(rc, 2)
        self.assertIn("WARN tmux:example-host: no panes to read", out)

    def test_read_without_usable_text_is_exit_2(self):
        for read in ({}, {"result": None}, {"result": {}}, {"result": {"terminal": {}}},
                     {"result": {"terminal": {"tail": []}}}, {"result": {"terminal": {"tail": ["", "  "]}}},
                     {"result": {"terminal": {"tail": "text"}}},
                     {"result": {"terminal": {"source": "stream", "tail": ["x"]}}}):
            rc, out = self.orca([{"handle": "t1", "title": "worker"}], read)
            self.assertEqual(rc, 2, read)
            self.assertIn("WARN orca:t1 (worker): no usable screen text", out, read)
            self.assertNotIn("NOREPLY", out, read)

    def test_blank_tmux_capture_is_exit_2(self):
        def fake_run(cmd, timeout=30):
            return "s1:0.0\n" if "list-panes" in cmd[-1] else "\n\n"
        rc, out = self.canary(fake_run, "--source", "tmux:example-host")
        self.assertEqual(rc, 2)
        self.assertIn("no usable screen text", out)

    def test_a_screen_with_text_and_no_reply_is_still_clean(self):
        rc, out = self.orca([{"handle": "t1", "title": "worker"}],
                            {"result": {"terminal": {"source": "screen", "tail": ["\u276f "]}}})
        self.assertEqual(rc, 0)
        self.assertIn("NOREPLY orca:t1", out)


class Hosts(unittest.TestCase):
    def test_dash_host_is_refused(self):
        for h in ("-oProxyCommand=x", "-p", "a b", "user@host;rm", "example-host\n", "user@example-host\n", "h\u00f6st"):
            with self.assertRaises(ValueError):
                nc.check_host(h)

    def test_normal_hosts_pass(self):
        for h in ("user@example-host", "user@192.0.2.10", "example-host"):
            self.assertEqual(nc.check_host(h), h)

    def test_bad_host_exits_2_without_running_ssh(self):
        d = tempfile.mkdtemp()
        try:
            with mock.patch.object(nc, "run") as r:
                rc = nc.main(["--source", "tmux:-oProxyCommand=x", "--state", os.path.join(d, "s.json")])
            self.assertEqual(rc, 2)
            r.assert_not_called()
        finally:
            shutil.rmtree(d)

    def test_every_tmux_pane_is_read(self):
        calls = []

        def fake_run(cmd, timeout=30):
            calls.append(cmd[-1])
            if "list-panes" in cmd[-1]:
                return "s1:0.0\ns1:0.1\ns2:1.0\nbad;target\n"
            return B + " Zaal, hi\n"
        with mock.patch.object(nc, "run", side_effect=fake_run):
            got = [p for p, _, _ in nc.panes_tmux("user@example-host")]
        self.assertEqual(got, ["tmux:user@example-host:s1:0.0", "tmux:user@example-host:s1:0.1", "tmux:user@example-host:s2:1.0"])
        self.assertFalse(any("bad;target" in c for c in calls))

    def test_session_name_with_space_is_skipped_whole(self):
        calls = []

        def fake_run(cmd, timeout=30):
            calls.append(cmd[-1])
            if "list-panes" in cmd[-1]:
                return "team work:0.0\nwork:0.0x\ns1:0.0\n"
            return B + " Zaal, hi\n"
        with mock.patch.object(nc, "run", side_effect=fake_run):
            got = [p for p, _, _ in nc.panes_tmux("user@example-host")]
        self.assertEqual(got, ["tmux:user@example-host:s1:0.0"])
        self.assertFalse(any("work:0.0" in c for c in calls if "capture-pane" in c))


if __name__ == "__main__":
    unittest.main()
