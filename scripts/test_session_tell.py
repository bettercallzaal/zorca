#!/usr/bin/env python3
"""Tests for scripts/session-tell. Standard library only. No network, no sessions.

Run from the repo root:  python3 scripts/test_session_tell.py -v
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "session-tell")
_loader = importlib.machinery.SourceFileLoader("session_tell", SCRIPT)
_spec = importlib.util.spec_from_loader("session_tell", _loader)
st = importlib.util.module_from_spec(_spec)
_loader.exec_module(st)

NOW = 1798160000
PROC = (4242, "claude")
LIVE = {4242: (1, "claude.exe")}
DEAD = {}


def hook_input(event, sid="aaaa1111-0000-0000-0000-000000000001", **extra):
    data = {"hook_event_name": event, "session_id": sid, "cwd": "/Users/z/work/my-lane",
            "transcript_path": "/secret/path.jsonl"}
    data.update(extra)
    return data


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="session-tell-test-")
        self.addCleanup(shutil.rmtree, self.d, True)
        patcher = mock.patch.dict(os.environ, {"ZAO_SESSION_TELL_DIR": self.d})
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, event, at, sid="aaaa1111-0000-0000-0000-000000000001", proc=PROC, **extra):
        line = st.build_line(hook_input(event, sid, **extra), now=NOW + at, proc=proc)
        if line:
            st.append_line(self.d, line)
        return line

    def items(self, at, table=LIVE, quiet_min=10):
        return st.new_items(self.d, NOW + at, quiet_min * 60, table=table)[0]

    def labels(self, at, table=LIVE):
        return [(i["name"], i["label"]) for i in self.items(at, table)]

    def read(self, at, table=LIVE):
        """What `session-tell read` prints at NOW+at, and its exit code."""
        out = io.StringIO()
        with mock.patch.object(st, "process_table", lambda: table), \
                mock.patch.object(st.time, "time", lambda: NOW + at), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = st.cmd_read([])
        return out.getvalue(), code

    def ack(self, token):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return st.cmd_ack([token] if token else [])


class WhatIsKept(unittest.TestCase):
    def test_link_is_the_last_one_cut_at_query_and_fragment(self):
        msg = "See https://a.example/one and then https://github.com/o/r/pull/7?token=SECRET#frag."
        self.assertEqual(st.last_link(msg), "https://github.com/o/r/pull/7")
        self.assertEqual(st.last_link("x https://a.example/p#k=v y"), "https://a.example/p")

    def test_markdown_and_trailing_punctuation(self):
        self.assertEqual(st.last_link("PR: [#9](https://github.com/o/r/pull/9)."),
                         "https://github.com/o/r/pull/9")
        self.assertEqual(st.last_link("**https://x.example/a**"), "https://x.example/a")

    def test_link_with_a_password_part_is_dropped_whole(self):
        self.assertEqual(st.last_link("https://user:hunter2@host.example/x"), "")
        self.assertEqual(st.last_link("https://ok.example/a then https://u:p@h.example/x"),
                         "https://ok.example/a")

    def test_no_link_long_link_and_non_text(self):
        self.assertEqual(st.last_link("no link here"), "")
        self.assertEqual(st.last_link("https://x.example/" + "a" * 300), "")
        self.assertEqual(st.last_link(None), "")

    def test_label_prefers_title_then_folder_and_cuts_key_shapes(self):
        self.assertEqual(st.label_for("Desktop: LEAD", "/x/y"), "Desktop: LEAD")
        self.assertEqual(st.label_for(None, "C:\\Users\\z\\orca\\my-lane\\"), "my-lane")
        self.assertEqual(st.label_for("deploy sk-ant-REDACTEDREDACTEDREDACTED now", "/x"),
                         "deploy now")
        self.assertEqual(st.label_for("ghp_abc key", "/x"), "key")
        self.assertEqual(st.label_for("x 0123456789abcdef0123 y", "/x"), "x y")
        self.assertEqual(st.label_for("a" * 32, "/x/lane"), "lane")
        self.assertEqual(st.label_for("tell-test-permission", "/x"), "tell-test-permission")
        self.assertEqual(st.label_for("", ""), "session")
        self.assertLessEqual(len(st.label_for("word " * 40, "/x")), 60)

    def test_line_holds_no_session_text_and_no_path(self):
        line = st.build_line(hook_input(
            "Stop", last_assistant_message="The key is sk-live-123. Done: https://x.example/pr/1?k=sk-live-123",
            background_tasks=[], session_crons=[]), now=NOW, proc=PROC)
        raw = json.dumps(line)
        self.assertNotIn("sk-live", raw)
        self.assertNotIn("The key", raw)
        self.assertNotIn("/secret/", raw)
        self.assertNotIn("/Users/", raw)
        self.assertEqual(line["link"], "https://x.example/pr/1")
        self.assertEqual(sorted(line), ["bg", "ev", "link", "name", "pid", "pname", "q", "sid",
                                        "t", "titled", "ts", "why"])


class Lines(unittest.TestCase):
    def test_each_event_maps_to_one_kind(self):
        kinds = {"SessionStart": "start", "UserPromptSubmit": "busy", "Stop": "stop",
                 "StopFailure": "failed", "SessionEnd": "end"}
        for event, kind in kinds.items():
            self.assertEqual(st.build_line(hook_input(event), now=NOW, proc=PROC)["ev"], kind)

    def test_only_waiting_notifications_make_a_line(self):
        for kind in st.WAIT_TYPES:
            line = st.build_line(hook_input("Notification", notification_type=kind,
                                            message="private words"), now=NOW, proc=PROC)
            self.assertEqual((line["ev"], line["why"]), ("waiting", kind))
            self.assertNotIn("private", json.dumps(line))
        for kind in ("idle_prompt", "auth_success", "agent_completed", None):
            self.assertIsNone(st.build_line(hook_input("Notification", notification_type=kind),
                                            now=NOW, proc=PROC))

    def test_subagents_other_events_and_bad_input_make_no_line(self):
        self.assertIsNone(st.build_line(hook_input("Stop", agent_id="def456"), now=NOW, proc=PROC))
        self.assertIsNone(st.build_line(hook_input("PreToolUse"), now=NOW, proc=PROC))
        self.assertIsNone(st.build_line(hook_input("Stop", sid=""), now=NOW, proc=PROC))
        self.assertIsNone(st.build_line(["not", "a", "dict"], now=NOW, proc=PROC))

    def test_stop_flags(self):
        ask = st.build_line(hook_input("Stop", last_assistant_message="Shall I go ahead?**"),
                            now=NOW, proc=PROC)
        self.assertEqual((ask["q"], ask["bg"]), (1, 0))
        bg = st.build_line(hook_input("Stop", last_assistant_message="Waiting on the build.",
                                      background_tasks=[{"id": "t1"}]), now=NOW, proc=PROC)
        self.assertEqual((bg["q"], bg["bg"]), (0, 1))
        cron = st.build_line(hook_input("Stop", session_crons=[{"id": "c1"}]), now=NOW, proc=PROC)
        self.assertEqual(cron["bg"], 1)


class Process(unittest.TestCase):
    def test_nearest_claude_wins_over_node(self):
        table = {10: (9, "python.exe"), 9: (8, "bash.exe"), 8: (7, "node.exe"),
                 7: (6, "claude.exe"), 6: (1, "explorer.exe")}
        self.assertEqual(st.claude_ancestor(table, 10), (7, "claude"))

    def test_node_when_there_is_no_claude_and_nothing_otherwise(self):
        self.assertEqual(st.claude_ancestor({10: (9, "sh"), 9: (8, "node"), 8: (1, "zsh")}, 10),
                         (9, "node"))
        self.assertEqual(st.claude_ancestor({10: (9, "sh"), 9: (1, "zsh")}, 10), (0, ""))
        self.assertEqual(st.claude_ancestor({}, 10), (0, ""))

    def test_a_parent_loop_ends(self):
        self.assertEqual(st.claude_ancestor({10: (9, "a"), 9: (10, "b")}, 10), (0, ""))

    def test_alive_needs_the_same_name(self):
        self.assertTrue(st.process_alive({5: (1, "Claude.exe")}, 5, "claude"))
        self.assertFalse(st.process_alive({5: (1, "chrome.exe")}, 5, "claude"))
        self.assertFalse(st.process_alive({}, 5, "claude"))
        self.assertFalse(st.process_alive({0: (0, "claude")}, 0, "claude"))

    def test_the_real_table_has_this_process(self):
        self.assertIn(os.getpid(), st.process_table())


class Rule(Base):
    def test_a_stop_alone_is_not_finished_until_quiet(self):
        self.put("SessionStart", 0)
        self.put("UserPromptSubmit", 1)
        self.put("Stop", 60, last_assistant_message="Done. https://x.example/pr/1")
        self.assertEqual(self.labels(120), [])
        self.assertEqual(self.labels(60 + 600), [("my-lane", "finished")])

    def test_many_turn_ends_count_once_each_only_when_quiet(self):
        for turn in range(5):
            self.put("UserPromptSubmit", turn * 100)
            self.put("Stop", turn * 100 + 50, last_assistant_message="ok")
        self.assertEqual(self.labels(460), [])
        self.assertEqual(len(self.items(450 + 600)), 1)

    def test_background_work_is_between_turns(self):
        self.put("Stop", 0, last_assistant_message="Build running.", background_tasks=[{"id": "t"}])
        self.assertEqual(self.labels(7200), [])

    def test_question_mark_is_waiting_at_once(self):
        self.put("Stop", 0, last_assistant_message="Should I merge it?")
        self.assertEqual(self.labels(5), [("my-lane", "waiting")])

    def test_permission_prompt_is_waiting(self):
        self.put("UserPromptSubmit", 0)
        self.put("Notification", 10, notification_type="permission_prompt")
        self.assertEqual(self.labels(20), [("my-lane", "waiting")])

    def test_a_new_prompt_clears_waiting_and_finished(self):
        self.put("Stop", 0, last_assistant_message="Should I?")
        self.put("UserPromptSubmit", 30)
        self.assertEqual(self.labels(4000), [])

    def test_session_end_is_finished_but_clear_and_resume_are_not(self):
        self.put("SessionEnd", 0, reason="prompt_input_exit")
        self.put("SessionEnd", 0, sid="b", reason="clear")
        self.put("SessionEnd", 0, sid="c", reason="resume")
        self.assertEqual(self.labels(1), [("my-lane", "finished")])

    def test_failed_turn_is_stuck_after_quiet(self):
        self.put("StopFailure", 0, error="rate_limit")
        self.assertEqual(self.labels(60), [])
        self.assertEqual(self.labels(700), [("my-lane", "stuck")])

    def test_title_from_an_earlier_line_and_link_from_the_last_turn(self):
        self.put("SessionStart", 0, session_title="Brandon repos")
        self.put("Stop", 10, last_assistant_message="https://x.example/old")
        self.put("UserPromptSubmit", 20)
        self.put("Stop", 30, last_assistant_message="no link this time")
        item = self.items(30 + 600)[0]
        self.assertEqual((item["name"], item["link"]), ("Brandon repos", ""))


class Crash(Base):
    def test_start_with_no_end_and_no_process_is_crashed(self):
        self.put("SessionStart", 0)
        self.put("UserPromptSubmit", 5)
        self.assertEqual(self.labels(60, LIVE), [])
        self.assertEqual(self.labels(60, DEAD), [("my-lane", "crashed")])

    def test_same_number_other_program_is_crashed(self):
        self.put("UserPromptSubmit", 0)
        self.assertEqual(self.labels(60, {4242: (1, "chrome.exe")}), [("my-lane", "crashed")])

    def test_unknown_process_cannot_be_told(self):
        self.put("UserPromptSubmit", 0, proc=(0, ""))
        self.assertEqual(self.labels(99999, DEAD), [])

    def test_gone_after_a_clean_stop_is_finished_not_crashed(self):
        self.put("Stop", 0, last_assistant_message="All done.")
        self.assertEqual(self.labels(30, DEAD), [("my-lane", "finished")])

    def test_gone_while_waiting_or_with_background_work_is_crashed(self):
        self.put("Notification", 0, notification_type="permission_prompt")
        self.put("Stop", 0, sid="b", background_tasks=[{"id": "t"}])
        self.assertEqual(sorted(l for _, l in self.labels(30, DEAD)), ["crashed", "crashed"])

    def test_an_ended_session_is_never_crashed(self):
        self.put("UserPromptSubmit", 0)
        self.put("SessionEnd", 5, reason="other")
        self.assertEqual(self.labels(30, DEAD), [("my-lane", "finished")])


class Reader(Base):
    def test_silent_when_there_is_nothing(self):
        self.assertEqual(self.read(0), ("", 0))
        self.put("UserPromptSubmit", 0)
        self.assertEqual(self.read(60), ("", 0))
        self.assertFalse(os.path.exists(os.path.join(self.d, "pending.json")))

    def test_two_groups_one_message_for_zaal(self):
        self.put("Stop", 0, sid="a", last_assistant_message="Done https://x.example/pr/1")
        self.put("Stop", 0, sid="b", last_assistant_message="Go ahead?")
        self.put("Notification", 0, sid="c", notification_type="permission_prompt")
        self.put("UserPromptSubmit", 0, sid="d", proc=(999, "claude"))
        out, code = self.read(700)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "TO A CHECKER (2):")
        self.assertTrue(lines[1].startswith("- FINISHED "))
        self.assertIn("https://x.example/pr/1", lines[1])
        self.assertTrue(lines[2].startswith("- CRASHED "))
        self.assertEqual(lines[3], "WAITING FOR ZAAL, one message (2):")
        self.assertEqual(len(lines), 7)
        self.assertEqual(out.count("WAITING FOR ZAAL"), 1)

    def test_not_marked_until_acked_then_never_again(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        first, _ = self.read(700)
        again, _ = self.read(800)
        self.assertEqual(first, again)
        self.assertFalse(os.path.exists(os.path.join(self.d, "told.json")))
        token = first.split()[-1]
        self.assertEqual(self.ack(token), 0)
        self.assertEqual(self.read(900), ("", 0))
        self.assertEqual(self.read(90000), ("", 0))

    def test_a_wrong_or_missing_token_marks_nothing(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        first, _ = self.read(700)
        self.assertEqual(self.ack("000000000000"), 2)
        self.assertEqual(self.ack(""), 2)
        self.assertEqual(self.read(800)[0], first)

    def test_an_old_token_does_not_mark_what_arrived_after_it(self):
        self.put("Stop", 0, sid="a", last_assistant_message="Done.")
        old = self.read(700)[0].split()[-1]
        self.put("Stop", 710, sid="b", last_assistant_message="Go?")
        new, _ = self.read(720)
        self.assertEqual(self.ack(old), 2)
        self.assertEqual(self.read(730)[0], new)
        self.assertEqual(self.ack(new.split()[-1]), 0)
        self.assertEqual(self.read(740), ("", 0))

    def test_closing_after_a_told_finish_says_nothing_more(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        self.ack(self.read(700)[0].split()[-1])
        self.put("SessionEnd", 800, reason="prompt_input_exit")
        self.assertEqual(self.read(900, DEAD), ("", 0))

    def test_new_work_in_a_told_session_is_told_once_more(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        self.ack(self.read(700)[0].split()[-1])
        self.put("UserPromptSubmit", 1000)
        self.put("Stop", 1100, last_assistant_message="Done again.")
        out, _ = self.read(1100 + 700)
        self.assertIn("FINISHED", out)
        self.ack(out.split()[-1])
        self.assertEqual(self.read(9000), ("", 0))

    def test_waiting_then_crashed_are_two_items(self):
        self.put("Notification", 0, notification_type="permission_prompt")
        self.ack(self.read(10)[0].split()[-1])
        self.assertEqual(self.read(20), ("", 0))
        self.assertIn("CRASHED", self.read(30, DEAD)[0])

    def test_a_broken_told_file_is_an_error_not_silence(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        with open(os.path.join(self.d, "told.json"), "w") as f:
            f.write("{broken")
        self.assertEqual(self.read(700), ("", 2))

    def test_torn_and_foreign_lines_are_skipped(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        with open(st.lines_path(self.d), "a") as f:
            f.write('{"sid":"x","ev":"stop","ts":\n[1,2]\n{"sid":"y"}\nplain text\n')
        self.assertEqual(self.labels(700), [("my-lane", "finished")])

    def test_told_does_not_grow_without_end(self):
        self.put("Stop", 0, sid="old", last_assistant_message="Done.")
        self.ack(self.read(700)[0].split()[-1])
        os.remove(st.lines_path(self.d))
        self.put("Stop", 1000, sid="new", last_assistant_message="Done.")
        self.ack(self.read(1700)[0].split()[-1])
        with open(os.path.join(self.d, "told.json")) as f:
            self.assertEqual(sorted(json.load(f)), ["new"])


class File(Base):
    def test_trim_keeps_the_newest_whole_lines(self):
        for i in range(400):
            self.put("UserPromptSubmit", i, sid="s%03d" % i)
        path = st.lines_path(self.d)
        size = os.path.getsize(path)
        self.assertTrue(st.trim(path, max_bytes=size // 2, keep_bytes=size // 4))
        lines = st.load_lines(self.d)
        self.assertLessEqual(os.path.getsize(path), size // 4)
        self.assertEqual(lines[-1]["sid"], "s399")
        with open(path) as f:
            for raw in f:
                json.loads(raw)

    def test_the_file_stays_under_the_cap(self):
        with mock.patch.object(st, "MAX_BYTES", 4000), mock.patch.object(st, "KEEP_BYTES", 2000):
            st.trim.__defaults__ = (4000, 2000)
            try:
                for i in range(300):
                    self.put("UserPromptSubmit", i)
            finally:
                st.trim.__defaults__ = (300 * 1024, 150 * 1024)
        self.assertLess(os.path.getsize(st.lines_path(self.d)), 4400)

    def test_many_writers_lose_no_line(self):
        def writer(n):
            for i in range(25):
                self.put("UserPromptSubmit", i, sid="w%d-%d" % (n, i))
        threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        with open(st.lines_path(self.d)) as f:
            raw = f.read().splitlines()
        self.assertEqual(len(raw), 200)
        self.assertEqual(len({json.loads(r)["sid"] for r in raw}), 200)

    def test_a_dead_lock_is_broken_and_a_live_one_never_blocks(self):
        lock = os.path.join(self.d, "lock.d")
        os.mkdir(lock)
        os.utime(lock, (1, 1))
        self.put("Stop", 0)
        self.assertFalse(os.path.exists(lock))
        os.mkdir(lock)
        self.put("Stop", 1)
        self.assertEqual(len(st.load_lines(self.d)), 2)
        self.assertTrue(os.path.exists(lock))


class HookCommand(Base):
    def run_hook(self, stdin, env=None):
        full = dict(os.environ)
        full.update(env or {})
        return subprocess.run([sys.executable, SCRIPT, "hook"], input=stdin, env=full,
                              capture_output=True, timeout=20)

    def test_exits_zero_and_prints_nothing_on_good_input(self):
        r = self.run_hook(json.dumps(hook_input("Stop", last_assistant_message="Done.")).encode())
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        self.assertEqual(len(st.load_lines(self.d)), 1)

    def test_exits_zero_and_prints_nothing_on_garbage(self):
        for stdin in (b"", b"not json", b"\xff\xfe\x00", b"[]", b'{"hook_event_name":"Stop"}'):
            r = self.run_hook(stdin)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        self.assertEqual(st.load_lines(self.d), [])

    def test_exits_zero_when_the_folder_cannot_be_made(self):
        blocker = os.path.join(self.d, "a-file")
        open(blocker, "w").close()
        r = self.run_hook(json.dumps(hook_input("Stop")).encode(),
                          {"ZAO_SESSION_TELL_DIR": os.path.join(blocker, "sub")})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))

    def test_off_switch(self):
        r = self.run_hook(json.dumps(hook_input("Stop")).encode(), {"ZAO_SESSION_TELL": "off"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(st.load_lines(self.d), [])


if __name__ == "__main__":
    unittest.main()
