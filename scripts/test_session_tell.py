#!/usr/bin/env python3
"""Tests for scripts/session-tell. Standard library only. No network, no sessions.

Run from the repo root:  python3 scripts/test_session_tell.py -v

Red control: SESSION_TELL_AGAINST=/path/to/another/session-tell runs the same
tests against that copy, to show which tests fail without a change.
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
SCRIPT = os.environ.get("SESSION_TELL_AGAINST") or os.path.join(HERE, "session-tell")
_loader = importlib.machinery.SourceFileLoader("session_tell", SCRIPT)
_spec = importlib.util.spec_from_loader("session_tell", _loader)
st = importlib.util.module_from_spec(_spec)
_loader.exec_module(st)

NOW = 1798160000
PROC = (4242, "claude")
LIVE = {4242: (1, "claude.exe")}
DEAD = {}
PUB = {"bettercallzaal/zorca"}
ZORCA = "https://github.com/bettercallzaal/zorca"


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
    def link(self, text):
        try:
            return st.last_link(text, PUB)
        except TypeError:  # an older copy under SESSION_TELL_AGAINST
            return st.last_link(text)

    def test_a_public_pull_issue_or_commit_is_kept_in_its_short_form(self):
        msg = "See https://a.example/one and then %s/pull/7?token=SECRET#frag." % ZORCA
        self.assertEqual(self.link(msg), ZORCA + "/pull/7")
        self.assertEqual(self.link(ZORCA + "/pull/93/files"), ZORCA + "/pull/93")
        self.assertEqual(self.link("PR: [#9](%s/issues/9)." % ZORCA), ZORCA + "/issues/9")
        sha = "a1" * 20
        self.assertEqual(self.link("**%s/commit/%s**" % (ZORCA, sha)), ZORCA + "/commit/" + sha)
        self.assertEqual(self.link("https://GitHub.com/BetterCallZaal/Zorca/pull/7"),
                         "https://github.com/BetterCallZaal/Zorca/pull/7")

    def test_a_repo_not_known_to_be_public_is_host_only(self):
        for text in ("https://github.com/o/r/pull/7",
                     "https://github.com/some-owner/private-repo/blob/main/people/A-Name-4500.md",
                     "https://github.com/some-owner/private-repo/commit/" + "b2" * 20):
            self.assertEqual(self.link(text), "https://github.com")

    def test_any_other_path_in_a_public_repo_is_host_only(self):
        for tail in ("/blob/main/notes/A-Name-4500.md", "/pull/7abc", "/tree/main", "/pull/",
                     "/commit/zzzzzzz", ""):
            self.assertEqual(self.link(ZORCA + tail), "https://github.com")

    def test_the_public_list_is_local_and_needs_no_network(self):
        d = tempfile.mkdtemp(prefix="session-tell-test-")
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(st.public_repos(d), PUB)
        with open(os.path.join(d, "public-repos.txt"), "w") as f:
            f.write("Some-Owner/Open.Repo\nnot a repo line\nhttps://github.com/x/y\n")
        self.assertEqual(st.public_repos(d), PUB | {"some-owner/open.repo"})
        with mock.patch("socket.socket", side_effect=AssertionError("network used")), \
                mock.patch.dict(os.environ, {"ZAO_SESSION_TELL_DIR": d}):
            self.assertEqual(st.last_link("https://github.com/some-owner/open.repo/pull/3"),
                             "https://github.com/some-owner/open.repo/pull/3")
            self.assertEqual(st.last_link("https://github.com/o/r/pull/7"), "https://github.com")

    def test_a_notion_page_keeps_the_id_and_no_title(self):
        page = "441074f5adac817f96f7f65b31143c31"
        self.assertEqual(self.link("https://app.notion.com/p/%s?pvs=4" % page),
                         "https://app.notion.com/p/" + page)
        self.assertEqual(self.link("https://www.notion.so/team/A-Name-invoice-%s#block" % page),
                         "https://www.notion.so/" + page)
        self.assertEqual(self.link("https://www.notion.so/441074f5-adac-817f-96f7-f65b31143c31."),
                         "https://www.notion.so/" + page)
        self.assertEqual(self.link("https://www.notion.so/team/A-Name-invoice"),
                         "https://www.notion.so")

    def test_every_other_link_is_the_host_name_only(self):
        self.assertEqual(self.link("x https://a.example/p#k=v y"), "https://a.example")
        self.assertEqual(self.link("**http://X.Example:8443/a/b.c**"), "http://x.example")
        self.assertEqual(self.link("HTTPS://x.example/" + "a" * 300), "https://x.example")
        self.assertEqual(self.link("(https://x.example)."), "https://x.example")
        self.assertEqual(self.link("http://localhost:3000/admin"), "http://localhost")

    def test_link_with_a_password_part_is_dropped_whole(self):
        self.assertEqual(self.link("https://user:hunter2@host.example/x"), "")
        self.assertEqual(self.link("https://ok.example/a then https://u:p@h.example/x"),
                         "https://ok.example")
        # The password holds a character that used to end the link early.
        for text in ("https://user:pa)ss@db.example.com/x", "https://user:12)x@db.example.com/x",
                     "https://user:pa'ss@db.example.com/x", "https://user:12/ss@db.example.com"):
            self.assertEqual(self.link(text), "", text)

    def test_a_key_inside_a_link_path_is_never_kept(self):
        key = "A1b2" * 9
        for text in ("https://api.telegram.org/bot" + "123456789:" + key + "/sendMessage",
                     "https://hooks.slack.com/services/T0AA/B0BB/" + key,
                     "https://discord.com/api/webhooks/123456789012345678/" + key,
                     "https://x.example/cb;token=" + key,
                     "https://x.example/cb&access_token=" + key,
                     "https://x.example/files/" + "sk-" + key,
                     ZORCA + "/pull/7;token=" + key,
                     "https://www.notion.so/" + key + "/page"):
            kept = self.link(text)
            self.assertNotIn(key, kept, text)
            self.assertNotIn("bot", kept)
            self.assertRegex(kept, r"^https://[a-z.]+(/bettercallzaal/zorca/pull/7)?$", text)

    def test_a_host_that_is_not_plain_or_could_be_a_key_is_dropped(self):
        self.assertEqual(self.link("https://" + "ab12" * 9 + ".example/x"), "")
        self.assertEqual(self.link("https://exa_mple.com/x"), "")
        self.assertEqual(self.link("https://[::1]/x"), "")

    def test_no_link_and_non_text(self):
        self.assertEqual(self.link("no link here"), "")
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
            "Stop", last_assistant_message="The key is sk-live-123. Done: https://x.example/pr/sk-live-123?k=sk-live-123",
            background_tasks=[], session_crons=[]), now=NOW, proc=PROC)
        raw = json.dumps(line)
        self.assertNotIn("sk-live", raw)
        self.assertNotIn("The key", raw)
        self.assertNotIn("/secret/", raw)
        self.assertNotIn("/Users/", raw)
        self.assertEqual(line["link"], "https://x.example")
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

    def test_background_work_is_between_turns_then_told_once_as_quiet(self):
        self.put("Stop", 0, last_assistant_message="Build running.", background_tasks=[{"id": "t"}])
        self.assertEqual(self.labels(3500), [])
        self.assertEqual(self.labels(3600), [("my-lane", "quiet")])
        out, _ = self.read(90000)
        self.assertIn("- QUIET ", out)
        self.assertIn("TO A CHECKER (1):", out)
        self.assertEqual(self.ack(out.split()[-1]), 0)
        self.assertEqual(self.read(900000), ("", 0))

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
        self.assertIn("https://x.example", lines[1])
        self.assertNotIn("/pr/1", out)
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

    def test_reopened_and_closed_with_no_new_work_says_nothing_more(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        self.ack(self.read(700)[0].split()[-1])
        self.put("SessionStart", 5000, source="resume")
        self.put("SessionEnd", 5100, reason="prompt_input_exit")
        self.assertEqual(self.read(5200, DEAD), ("", 0))
        self.put("SessionStart", 6000, source="resume")
        self.put("Notification", 6001, notification_type="idle_prompt")
        self.put("SessionEnd", 6100, reason="other")
        self.assertEqual(self.read(6200, DEAD), ("", 0))

    def test_reopened_with_new_work_then_closed_is_told(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        self.ack(self.read(700)[0].split()[-1])
        self.put("UserPromptSubmit", 5000)
        self.put("SessionEnd", 5100, reason="prompt_input_exit")
        self.assertIn("FINISHED", self.read(5200, DEAD)[0])

    def test_ack_keeps_the_pending_file_but_empties_it(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        token = self.read(700)[0].split()[-1]
        self.assertEqual(self.ack(token), 0)
        with open(os.path.join(self.d, "pending.json")) as f:
            self.assertEqual(json.load(f), {"token": "", "keys": []})
        self.assertEqual(self.ack(token), 2)
        self.assertEqual(self.ack(""), 2)

    def test_a_bad_quiet_min_or_told_shape_is_an_error_not_a_crash(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(st.cmd_read(["--quiet-min", "abc"]), 2)
            self.assertEqual(st.cmd_read(["--quiet-min"]), 2)
        with open(os.path.join(self.d, "told.json"), "w") as f:
            json.dump({"aaaa1111-0000-0000-0000-000000000001": "not a list"}, f)
        self.assertEqual(self.read(700), ("", 2))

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

    def hook_error(self, at):
        path = os.path.join(self.d, "hook-error.txt")
        with open(path, "w") as f:
            f.write("made-up: session-tell hook could not run\n")
        os.utime(path, (NOW + at, NOW + at))

    def test_a_hook_error_newer_than_the_newest_line_is_a_warning_not_silence(self):
        self.put("UserPromptSubmit", 0)
        self.hook_error(600)
        out, code = self.read(700)
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertTrue(out.startswith("WARNING: the session-tell hook could not run at "))
        self.assertIn("A session may have ended without telling anyone.", out)
        self.assertNotIn(self.d, out)
        self.assertNotIn("ack", out)
        self.assertFalse(os.path.exists(os.path.join(self.d, "pending.json")))
        # Not marked by anything: it comes again on the next read.
        self.assertEqual(self.read(800)[0], out)

    def test_a_hook_error_with_no_line_at_all_is_a_warning(self):
        self.hook_error(0)
        self.assertTrue(self.read(700)[0].startswith("WARNING: "))

    def test_a_hook_error_warning_comes_before_the_items(self):
        self.put("Stop", 0, last_assistant_message="Done.")
        self.hook_error(600)
        lines = self.read(700)[0].splitlines()
        self.assertTrue(lines[0].startswith("WARNING: "))
        self.assertEqual(lines[1], "TO A CHECKER (1):")
        self.assertEqual(self.ack(lines[-1].split()[-1]), 0)
        self.assertEqual(len(self.read(800)[0].splitlines()), 1)

    def test_a_hook_error_older_than_the_newest_line_says_nothing(self):
        self.hook_error(0)
        self.put("UserPromptSubmit", 0)
        self.assertEqual(self.read(60), ("", 0))
        self.hook_error(-100)
        self.put("UserPromptSubmit", 100)
        self.assertEqual(self.read(160), ("", 0))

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


class SwitchOn(Base):
    """The switch-on entry: it can never block a session, and the text names
    every settings file. Nothing here touches a real settings file."""

    def run_entry(self, script, stdin=b""):
        entry = st.hook_entry(script, os.name == "nt")
        self.assertEqual(entry["args"][:2], ["-S", "-c"])
        return subprocess.run([sys.executable] + entry["args"], input=stdin,
                              env=dict(os.environ), capture_output=True, timeout=20)

    def trace(self):
        with open(os.path.join(self.d, "hook-error.txt")) as f:
            return f.read()

    def test_control_the_plain_form_exits_2_on_a_missing_path(self):
        # Why the plain form must not be used: Claude Code reads 2 as "block".
        missing = os.path.join(self.d, "moved", "session-tell")
        r = subprocess.run([sys.executable, "-S", missing, "hook"], capture_output=True, timeout=20)
        self.assertEqual(r.returncode, 2)

    def test_a_missing_script_exits_zero_and_leaves_one_plain_line(self):
        missing = os.path.join(self.d, "moved", "session-tell")
        for _ in range(3):
            r = self.run_entry(missing, json.dumps(hook_input("Stop")).encode())
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        text = self.trace()
        self.assertEqual(text.count("\n"), 1)
        self.assertIn(missing, text)
        self.assertIn("could not run", text)
        self.assertEqual(st.load_lines(self.d), [])

    def test_a_script_that_fails_or_exits_2_still_exits_zero(self):
        for body in ("raise RuntimeError('boom')\n", "import sys\nsys.exit(2)\n", "def broken(:\n"):
            bad = os.path.join(self.d, "bad-script")
            with open(bad, "w") as f:
                f.write(body)
            r = self.run_entry(bad)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""), body)

    def test_the_entry_runs_the_real_script_and_leaves_no_trace(self):
        r = self.run_entry(SCRIPT, json.dumps(hook_input("Stop", last_assistant_message="Done.")).encode())
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))
        self.assertEqual(len(st.load_lines(self.d)), 1)
        self.assertFalse(os.path.exists(os.path.join(self.d, "hook-error.txt")))

    def test_python_on_windows_python3_elsewhere(self):
        self.assertEqual(st.hook_entry("/x", True)["command"], "python")
        self.assertEqual(st.hook_entry("/x", False)["command"], "python3")
        self.assertEqual(st.hook_entry("/x", False)["timeout"], 5)

    def fake_machine(self, windows):
        home = os.path.join(self.d, "home")
        appdata = os.path.join(home, "AppData", "Roaming")
        root = os.path.join(appdata, "orca", "claude-profiles") if windows else \
            os.path.join(home, "Library", "Application Support", "orca", "claude-profiles")
        files = [os.path.join(home, ".claude", "settings.json")]
        files += [os.path.join(root, name, "home", "settings.json") for name in ("p1", "p2", "p3")]
        for path in files:
            os.makedirs(os.path.dirname(path))
            with open(path, "w") as f:
                f.write('{"hooks": {}, "mine": "%s"}' % os.path.basename(os.path.dirname(path)))
        os.makedirs(os.path.join(root, "not-a-profile"))
        env = {"APPDATA": appdata, "CLAUDE_CONFIG_DIR": os.path.dirname(files[2])}
        return home, env, [os.path.normpath(p) for p in files]

    def test_names_the_main_file_and_every_orca_profile_file(self):
        for windows in (True, False):
            shutil.rmtree(os.path.join(self.d, "home"), True)
            home, env, files = self.fake_machine(windows)
            self.assertEqual(st.settings_files(home, env, windows), files)
            self.assertEqual(len(files), 4)
        other = os.path.join(self.d, "elsewhere")
        found = st.settings_files(home, {"CLAUDE_CONFIG_DIR": other}, False)
        self.assertEqual(found[-1], os.path.normpath(os.path.join(other, "settings.json")))
        self.assertEqual(len(found), 5)

    def test_the_text_names_each_file_the_entry_the_check_and_the_undo(self):
        home, env, files = self.fake_machine(os.name == "nt")
        text = st.entry_text("/stable/zorca/scripts/session-tell", files + ["/no/such/settings.json"],
                             False, self.d)
        for path in files:
            self.assertIn(path + "  [there]", text)
        self.assertIn("/no/such/settings.json  [not there yet]", text)
        self.assertIn("(5):", text)
        entry = [ln for ln in text.splitlines() if ln.startswith("  {")]
        self.assertEqual([json.loads(ln) for ln in entry],
                         [st.hook_entry("/stable/zorca/scripts/session-tell", False)])
        for event in ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure", "SessionEnd",
                      "Notification", "permission_prompt|elicitation_dialog|agent_needs_input"):
            self.assertIn(event, text)
        for words in ("Undo, per file: remove those six entries from that same file",
                      "ZAO_SESSION_TELL=off", "Check, once per file", "hook-error.txt",
                      "never", "No file is changed"):
            self.assertIn(words, text)

    def test_the_entry_command_only_prints_and_changes_no_file(self):
        home, env, files = self.fake_machine(os.name == "nt")
        tell = os.path.join(self.d, "tell-dir")
        full = dict(os.environ)
        full.update(env)
        full.update({"HOME": home, "USERPROFILE": home, "ZAO_SESSION_TELL_DIR": tell})
        def contents():
            out = {}
            for path in files:
                with open(path) as f:
                    out[path] = f.read()
            return out
        before = contents()
        r = subprocess.run([sys.executable, SCRIPT, "entry"], env=full, capture_output=True,
                           timeout=20)
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        out = r.stdout.decode()
        for path in files:
            self.assertIn(path, out)
        self.assertIn(SCRIPT.replace("\\", "/"), out)
        self.assertEqual(contents(), before)
        self.assertFalse(os.path.exists(tell))
        made = sorted(os.listdir(os.path.dirname(files[1])))
        self.assertEqual(made, ["settings.json"])


if __name__ == "__main__":
    unittest.main()
