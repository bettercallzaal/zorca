#!/usr/bin/env python3
"""Tests for scripts/watcher/notify. Standard library only.

Run from the repo root:  python3 scripts/watcher/test_notify.py

No test sends a message, opens the network, or runs the real detector, orca
or notifier: sends go to a fake sender that records lines, and every command
goes through a fake runner.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def _load():
    loader = importlib.machinery.SourceFileLoader("notify", os.path.join(HERE, "notify"))
    spec = importlib.util.spec_from_loader("notify", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


N = _load()
NOW = 1_800_000_000.0
MIN = 60.0
SECRET = "SECRET-TOKEN-123456:ABCDEF"


def flag(name="APPROVAL_WAIT", pane="term_a", title="ORD-1776 settings",
         what="claude_permission: Do you want to proceed?", minutes=12.4, **extra):
    f = {"flag": name, "pane_id": pane, "title": title, "what": what, "minutes": minutes}
    f.update(extra)
    return f


def doc(flags=(), status=None, platform="darwin", **extra):
    flags = list(flags)
    status = status or ("flags" if flags else "ok")
    d = {"tool": "zorca-watcher-detect", "version": 1, "platform": platform, "status": status,
         "exit_code": {"ok": 0, "flags": 1, "unknown": 2}[status],
         "errors": ["orca terminal list: exit 1"] if status == "unknown" else [],
         "flags": flags, "panes": []}
    d.update(extra)
    return d


class FakeSender:
    """Records every line. `outcomes` scripts the answers in order; the last
    one repeats. Nothing leaves the process."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [N.SENT]
        self.lines = []

    def __call__(self, line):
        self.lines.append(line)
        i = min(len(self.lines) - 1, len(self.outcomes) - 1)
        return self.outcomes[i]


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "zorca-watcher", "notify-state.json")

    def run_notify(self, document, sender=None, send=True, now=NOW, extra=(), state=True, **kw):
        text = document if isinstance(document, str) else json.dumps(document)
        argv = ["--stdin"] + (["--send"] if send else []) + list(extra)
        if state:
            argv += ["--state", self.state]
        out, err = io.StringIO(), io.StringIO()
        sender = sender if sender is not None else FakeSender()
        rc = N.main(argv, sender=sender, stdin=io.StringIO(text), now=lambda: now, out=out, err=err, **kw)
        self.out, self.err = out.getvalue(), err.getvalue()
        return rc, sender

    def pinged(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)["pinged"]


class FormatTests(unittest.TestCase):
    def line(self, f, machine="Mac"):
        return N.line_for(f, machine)

    def test_approval_prompt_matches_the_example(self):
        self.assertEqual(self.line(flag()), "Mac: 'ORD-1776 settings' waiting on an approval prompt 12 min")

    def test_approval_kinds(self):
        for kind in ("claude_permission", "codex_approval", "codex_trust"):
            self.assertIn("waiting on an approval prompt", self.line(flag(what=kind + ": x?")), kind)
        for kind in ("claude_question", "menu", "codex_menu", "yes_no"):
            self.assertIn("waiting on a question prompt", self.line(flag(what=kind + ": x?")), kind)

    def test_no_output(self):
        f = flag("NO_OUTPUT", what="claude pane, screen unchanged", minutes=75.0)
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' no screen change 75 min")
        f = flag("NO_OUTPUT", what="orphaned pane, screen unchanged", minutes=75.0)
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' no screen change 75 min (orphaned pane)")

    def test_old_child(self):
        f = flag("OLD_CHILD", what="agent explore private-thing running 2h 10m", minutes=130)
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' subagent or background shell running 2 h 10 min")

    def test_duplicate_job(self):
        f = flag("DUPLICATE_JOB", what="3 agent panes with the same folder: /Users/someone/secret-project",
                 minutes=4.0, other_panes=["term_b", "term_c"])
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' is one of 3 agent panes on the same folder 4 min")
        f = flag("DUPLICATE_JOB", what="2 agent panes with the same title: job a", minutes=4.0, other_panes=["term_b"])
        self.assertIn("one of 2 agent panes on the same title", self.line(f))

    def test_context_high(self):
        f = flag("CONTEXT_HIGH", what="context at 85 percent", minutes=0.0)
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' context at 85 percent under 1 min")

    def test_on_battery_has_no_pane(self):
        f = flag("ON_BATTERY", pane=None, title=None, what="the Mac is on battery power", minutes=31.0)
        self.assertEqual(self.line(f), "Mac: on battery power 31 min")

    def test_unknown_flag_kind_still_gets_a_line(self):
        f = flag("SOMETHING_NEW", what="private screen text", minutes=3)
        self.assertEqual(self.line(f), "Mac: 'ORD-1776 settings' flagged SOMETHING_NEW 3 min")

    def test_cannot_read_line(self):
        self.assertEqual(N.cannot_read_line("Mac"), "watcher could not read panes on Mac")

    def test_machine_name(self):
        self.assertEqual(N.machine_name("darwin"), "Mac")
        self.assertEqual(N.machine_name("win32"), "Windows")
        self.assertEqual(N.machine_name("linux"), "Linux")
        self.assertIn("Windows: ", self.line(flag(), machine="Windows"))

    def test_untitled_pane_uses_its_id(self):
        self.assertIn("pane term_a ", self.line(flag(title="")))
        self.assertIn("pane term_a ", self.line(flag(title=None)))

    def test_no_text_from_inside_the_pane(self):
        cases = [flag(what="claude_question: Which private client should get the refund?"),
                 flag("OLD_CHILD", what="agent explore private-client running 2h 10m", minutes=130),
                 flag("DUPLICATE_JOB", what="2 agent panes with the same folder: /Users/someone/private-client",
                      other_panes=["term_b"]),
                 flag("NO_OUTPUT", what="claude pane, screen unchanged private-client"),
                 flag("SOMETHING_NEW", what="private-client")]
        for f in cases:
            line = self.line(f)
            self.assertNotIn("private", line, f["flag"])
            self.assertNotIn("refund", line, f["flag"])
            self.assertNotIn("/Users", line, f["flag"])

    def test_title_is_cleaned_one_line_no_emoji_no_em_dash(self):
        # spinner, em dash, newline, tab, rocket emoji with its variation selector,
        # en dash and an accented letter, all written as escapes so this file stays ASCII
        title = "\u2733 build \u2014 deploy\n\tstep \U0001F680\ufe0f two \u2013 caf\u00e9"
        line = self.line(flag(title=title))
        self.assertEqual(line, "Mac: 'build - deploy step two - caf\u00e9' waiting on an approval prompt 12 min")
        self.assertNotIn("\n", line)

    def test_long_title_is_cut(self):
        line = self.line(flag(title="x" * 500))
        self.assertLessEqual(len(line), N.LINE_MAX)
        self.assertIn("x" * 20 + "...'", line)
        self.assertNotIn("x" * (N.TITLE_MAX + 1), line)

    def test_every_line_is_one_line_within_the_limit(self):
        for name in ("APPROVAL_WAIT", "NO_OUTPUT", "OLD_CHILD", "DUPLICATE_JOB", "CONTEXT_HIGH", "ON_BATTERY", "X"):
            line = self.line(flag(name, title="t\r\nu" * 80, what="w\n" * 80, minutes=99999))
            self.assertNotIn("\n", line)
            self.assertNotIn("\r", line)
            self.assertLessEqual(len(line), N.LINE_MAX)

    def test_duration(self):
        self.assertEqual(N.duration(0.4), "under 1 min")
        self.assertEqual(N.duration(1), "1 min")
        self.assertEqual(N.duration(119.9), "119 min")
        self.assertEqual(N.duration(120), "2 h 0 min")
        self.assertEqual(N.duration(None), "")
        self.assertEqual(N.duration("12"), "")
        self.assertEqual(self.line(flag(minutes=None)), "Mac: 'ORD-1776 settings' waiting on an approval prompt")


class DryRunTests(Harness):
    def test_default_is_dry_run_and_sends_nothing(self):
        rc, sender = self.run_notify(doc([flag()]), send=False)
        self.assertEqual(rc, 0)
        self.assertEqual(sender.lines, [])
        self.assertIn("DRY RUN", self.out)
        self.assertIn("Mac: 'ORD-1776 settings' waiting on an approval prompt 12 min", self.out)

    def test_dry_run_writes_no_state_so_a_later_send_still_pings(self):
        self.run_notify(doc([flag()]), send=False)
        self.assertFalse(os.path.exists(self.state))
        rc, sender = self.run_notify(doc([flag()]))
        self.assertEqual(len(sender.lines), 1)

    def test_dry_run_needs_no_sender_and_runs_no_command(self):
        calls = []

        def run(argv, timeout, env=None):
            calls.append(argv)
            raise AssertionError("dry run must not run a command")
        out, err = io.StringIO(), io.StringIO()
        rc = N.main(["--stdin", "--state", self.state], stdin=io.StringIO(json.dumps(doc([flag()]))),
                    now=lambda: NOW, out=out, err=err, run=run, which=lambda n: None)
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [])
        self.assertIn("waiting on an approval prompt", out.getvalue())

    def test_dry_run_with_nothing_flagged(self):
        rc, sender = self.run_notify(doc([]), send=False)
        self.assertEqual(rc, 0)
        self.assertIn("nothing new to send", self.out)

    def test_dry_run_honours_the_no_repeat_memory(self):
        self.run_notify(doc([flag()]))
        rc, sender = self.run_notify(doc([flag()]), send=False, now=NOW + 5 * MIN)
        self.assertIn("nothing new to send", self.out)
        self.assertNotIn("approval prompt", self.out)


class NoRepeatTests(Harness):
    def test_first_sight_pings_once(self):
        rc, sender = self.run_notify(doc([flag()]))
        self.assertEqual(rc, 0)
        self.assertEqual(sender.lines, ["Mac: 'ORD-1776 settings' waiting on an approval prompt 12 min"])
        self.assertEqual(self.pinged(), {"APPROVAL_WAIT|term_a": NOW})

    def test_same_catch_is_quiet_inside_the_window(self):
        self.run_notify(doc([flag()]))
        for later in (3, 30, 59):
            rc, sender = self.run_notify(doc([flag(minutes=12.4 + later)]), now=NOW + later * MIN)
            self.assertEqual((rc, sender.lines), (0, []), later)

    def test_boundary_exactly_the_window_is_still_quiet(self):
        self.run_notify(doc([flag()]))
        rc, sender = self.run_notify(doc([flag()]), now=NOW + 60 * MIN)
        self.assertEqual(sender.lines, [])

    def test_boundary_one_second_over_pings_again(self):
        self.run_notify(doc([flag()]))
        rc, sender = self.run_notify(doc([flag(minutes=72.5)]), now=NOW + 60 * MIN + 1)
        self.assertEqual(sender.lines, ["Mac: 'ORD-1776 settings' waiting on an approval prompt 72 min"])
        self.assertEqual(self.pinged(), {"APPROVAL_WAIT|term_a": NOW + 60 * MIN + 1})

    def test_the_window_is_a_flag(self):
        self.run_notify(doc([flag()]))
        rc, sender = self.run_notify(doc([flag()]), now=NOW + 10 * MIN + 1, extra=["--quiet-min", "10"])
        self.assertEqual(len(sender.lines), 1)
        rc, sender = self.run_notify(doc([flag()]), now=NOW + 15 * MIN, extra=["--quiet-min", "10"])
        self.assertEqual(sender.lines, [])

    def test_cleared_then_back_counts_as_new(self):
        self.run_notify(doc([flag()]))
        rc, sender = self.run_notify(doc([]), now=NOW + 5 * MIN)
        self.assertEqual(sender.lines, [])
        self.assertEqual(self.pinged(), {})
        rc, sender = self.run_notify(doc([flag(minutes=6)]), now=NOW + 12 * MIN)
        self.assertEqual(len(sender.lines), 1)

    def test_a_partial_read_does_not_count_as_cleared(self):
        self.run_notify(doc([flag()]))
        self.run_notify(doc([], status="unknown"), now=NOW + 5 * MIN)
        self.assertIn("APPROVAL_WAIT|term_a", self.pinged())
        rc, sender = self.run_notify(doc([flag()]), now=NOW + 10 * MIN)
        self.assertEqual(sender.lines, [])

    def test_different_panes_and_kinds_are_different_catches(self):
        flags = [flag(), flag(pane="term_b", title="other"), flag("CONTEXT_HIGH", what="context at 90 percent")]
        rc, sender = self.run_notify(doc(flags))
        self.assertEqual(len(sender.lines), 3)
        rc, sender = self.run_notify(doc(flags + [flag("NO_OUTPUT", what="claude pane, screen unchanged")]),
                                     now=NOW + MIN)
        self.assertEqual(sender.lines, ["Mac: 'ORD-1776 settings' no screen change 12 min"])

    def test_two_rows_of_one_kind_on_one_pane_are_one_catch(self):
        flags = [flag("OLD_CHILD", what="agent a running 3h", minutes=180),
                 flag("OLD_CHILD", what="agent b running 2h 5m", minutes=125)]
        rc, sender = self.run_notify(doc(flags))
        self.assertEqual(sender.lines, ["Mac: 'ORD-1776 settings' subagent or background shell running 3 h 0 min"])

    def test_approval_prompts_go_first(self):
        flags = [flag("NO_OUTPUT", what="claude pane, screen unchanged", minutes=300),
                 flag("ON_BATTERY", pane=None, title=None, what="the Mac is on battery power"),
                 flag(pane="term_b", title="b")]
        rc, sender = self.run_notify(doc(flags))
        self.assertIn("approval prompt", sender.lines[0])
        self.assertIn("on battery", sender.lines[1])


class CapTests(Harness):
    def seven(self):
        return [flag(pane="term_%d" % i, title="job %d" % i, minutes=10 + i) for i in range(7)]

    def test_cap_and_summary_line(self):
        rc, sender = self.run_notify(doc(self.seven()))
        self.assertEqual(rc, 0)
        self.assertEqual(len(sender.lines), 6)
        self.assertEqual(sender.lines[-1], "Mac: and 2 more")
        for line in sender.lines[:5]:
            self.assertIn("waiting on an approval prompt", line)
        self.assertEqual(len(self.pinged()), 5)

    def test_the_ones_behind_the_summary_are_named_next_run(self):
        self.run_notify(doc(self.seven()))
        rc, sender = self.run_notify(doc(self.seven()), now=NOW + 3 * MIN)
        self.assertEqual(len(sender.lines), 2)
        self.assertNotIn("more", " ".join(sender.lines))
        rc, sender = self.run_notify(doc(self.seven()), now=NOW + 6 * MIN)
        self.assertEqual(sender.lines, [])

    def test_exactly_the_cap_has_no_summary(self):
        rc, sender = self.run_notify(doc(self.seven()[:5]))
        self.assertEqual(len(sender.lines), 5)
        self.assertNotIn("more", " ".join(sender.lines))

    def test_the_cap_is_a_flag(self):
        rc, sender = self.run_notify(doc(self.seven()), extra=["--cap", "2"])
        self.assertEqual(len(sender.lines), 3)
        self.assertEqual(sender.lines[-1], "Mac: and 5 more")

    def test_dry_run_shows_the_cap_too(self):
        rc, sender = self.run_notify(doc(self.seven()), send=False)
        self.assertEqual(sender.lines, [])
        self.assertIn("Mac: and 2 more", self.out)
        self.assertEqual(self.out.count("approval prompt"), 5)


class FailureTests(Harness):
    def test_failed_send_exits_one_and_is_not_marked(self):
        rc, sender = self.run_notify(doc([flag()]), sender=FakeSender(N.FAILED))
        self.assertEqual(rc, 1)
        self.assertEqual(len(sender.lines), 1)
        self.assertEqual(self.pinged(), {})
        self.assertIn("FAILED", self.out)

    def test_a_failed_catch_is_tried_again_next_run(self):
        self.run_notify(doc([flag()]), sender=FakeSender(N.FAILED))
        rc, sender = self.run_notify(doc([flag()]), now=NOW + 3 * MIN)
        self.assertEqual((rc, len(sender.lines)), (0, 1))
        self.assertIn("APPROVAL_WAIT|term_a", self.pinged())

    def test_after_a_failure_the_rest_wait_and_the_sent_ones_stay_marked(self):
        flags = [flag(pane="term_%d" % i, title="job %d" % i) for i in range(4)]
        rc, sender = self.run_notify(doc(flags), sender=FakeSender(N.SENT, N.FAILED))
        self.assertEqual(rc, 1)
        self.assertEqual(len(sender.lines), 2)
        self.assertEqual(list(self.pinged()), ["APPROVAL_WAIT|term_0"])
        rc, sender = self.run_notify(doc(flags), now=NOW + 3 * MIN)
        self.assertEqual((rc, len(sender.lines)), (0, 3))

    def test_held_by_the_notifier_counts_as_delivered_to_it(self):
        rc, sender = self.run_notify(doc([flag()]), sender=FakeSender(N.HELD))
        self.assertEqual(rc, 0)
        self.assertIn("APPROVAL_WAIT|term_a", self.pinged())

    def test_queued_after_a_refused_send_exits_one_but_is_marked(self):
        rc, sender = self.run_notify(doc([flag(), flag(pane="term_b")]), sender=FakeSender(N.QUEUED))
        self.assertEqual(rc, 1)
        self.assertEqual(len(sender.lines), 2)
        self.assertEqual(len(self.pinged()), 2)

    def test_failed_summary_line_exits_one(self):
        flags = [flag(pane="term_%d" % i) for i in range(3)]
        rc, sender = self.run_notify(doc(flags), sender=FakeSender(N.SENT, N.SENT, N.FAILED), extra=["--cap", "2"])
        self.assertEqual(rc, 1)
        self.assertEqual(len(self.pinged()), 2)

    def test_corrupt_notify_state_exits_two_and_sends_nothing(self):
        os.makedirs(os.path.dirname(self.state))
        with open(self.state, "w") as f:
            f.write("{not json")
        rc, sender = self.run_notify(doc([flag()]))
        self.assertEqual((rc, sender.lines), (2, []))
        self.assertIn("state", self.err)

    def test_state_inside_the_repo_is_refused(self):
        inside = os.path.join(HERE, "notify-state.json")
        rc, sender = self.run_notify(doc([flag()]), extra=["--state", inside], state=False)
        self.assertEqual((rc, sender.lines), (2, []))
        self.assertFalse(os.path.exists(inside))

    def test_state_defaults_to_the_detector_state_folder(self):
        det = os.path.join(self.tmp.name, "det", "state.json")
        rc, sender = self.run_notify(doc([flag()], state_file=det), state=False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "det", N.STATE_NAME)))
        self.assertFalse(os.path.exists(det))


class DetectorCouldNotReadTests(Harness):
    LINE = "watcher could not read panes on Mac"

    def test_unknown_status_pings_one_line_and_exits_two(self):
        rc, sender = self.run_notify(doc([], status="unknown"))
        self.assertEqual(rc, 2)
        self.assertEqual(sender.lines, [self.LINE])

    def test_no_repeat_rule_applies_to_it(self):
        self.run_notify(doc([], status="unknown"))
        rc, sender = self.run_notify(doc([], status="unknown"), now=NOW + 60 * MIN)
        self.assertEqual((rc, sender.lines), (2, []))
        rc, sender = self.run_notify(doc([], status="unknown"), now=NOW + 60 * MIN + 1)
        self.assertEqual((rc, sender.lines), (2, [self.LINE]))

    def test_a_good_read_in_between_makes_it_new_again(self):
        self.run_notify(doc([], status="unknown"))
        self.run_notify(doc([]), now=NOW + 3 * MIN)
        rc, sender = self.run_notify(doc([], status="unknown"), now=NOW + 6 * MIN)
        self.assertEqual(sender.lines, [self.LINE])

    def test_flags_found_in_the_partial_read_are_still_pinged(self):
        rc, sender = self.run_notify(doc([flag()], status="unknown"))
        self.assertEqual(rc, 2)
        self.assertEqual(sender.lines[0], self.LINE)
        self.assertIn("approval prompt", sender.lines[1])

    def test_exit_two_wins_over_a_failed_send(self):
        rc, sender = self.run_notify(doc([], status="unknown"), sender=FakeSender(N.FAILED))
        self.assertEqual(rc, 2)
        self.assertEqual(self.pinged(), {})

    def test_bad_input_is_the_same_catch(self):
        for bad in ("", "not json", "[]", '{"tool": "something-else", "flags": []}',
                    json.dumps(doc([{"no": "flag name"}])), json.dumps(doc(["text"]))):
            with tempfile.TemporaryDirectory() as tmp:
                self.state = os.path.join(tmp, "notify-state.json")
                rc, sender = self.run_notify(bad)
                self.assertEqual((rc, sender.lines), (2, [self.LINE]), bad)

    def test_dry_run_shows_it_and_still_exits_two(self):
        rc, sender = self.run_notify(doc([], status="unknown"), send=False)
        self.assertEqual((rc, sender.lines), (2, []))
        self.assertIn(self.LINE, self.out)

    def test_windows_wording(self):
        rc, sender = self.run_notify(doc([], status="unknown", platform="win32"))
        self.assertEqual(sender.lines, ["watcher could not read panes on Windows"])


class RunDetectTests(Harness):
    """Without --stdin the command runs the detector that sits next to it."""

    def go(self, run, send=True, extra=()):
        out, err = io.StringIO(), io.StringIO()
        sender = FakeSender()
        argv = (["--send"] if send else []) + ["--state", self.state] + list(extra)
        rc = N.main(argv, sender=sender, run=run, now=lambda: NOW, out=out, err=err, platform="darwin")
        self.out, self.err = out.getvalue(), err.getvalue()
        return rc, sender

    def fake(self, rc, text, calls):
        def run(argv, timeout, env=None):
            calls.append(argv)
            return rc, text
        return run

    def test_runs_only_the_sibling_detector(self):
        calls = []
        rc, sender = self.go(self.fake(1, json.dumps(doc([flag()])), calls))
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [[sys.executable, os.path.join(HERE, "detect")]])
        self.assertEqual(len(sender.lines), 1)

    def test_detect_state_is_passed_through_and_shared(self):
        calls = []
        det = os.path.join(self.tmp.name, "d", "state.json")
        out, err = io.StringIO(), io.StringIO()
        rc = N.main(["--send", "--detect-state", det], sender=FakeSender(),
                    run=self.fake(0, json.dumps(doc([], state_file=det)), calls),
                    now=lambda: NOW, out=out, err=err, platform="darwin")
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][2:], ["--state", det])
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "d", N.STATE_NAME)))

    def test_detector_exit_two_pings_one_line(self):
        rc, sender = self.go(self.fake(2, json.dumps(doc([], status="unknown")), []))
        self.assertEqual((rc, sender.lines), (2, ["watcher could not read panes on Mac"]))

    def test_detector_exit_two_is_believed_over_its_own_json(self):
        rc, sender = self.go(self.fake(2, json.dumps(doc([])), []))
        self.assertEqual((rc, sender.lines), (2, ["watcher could not read panes on Mac"]))

    def test_detector_garbage_crash_or_timeout(self):
        def boom(argv, timeout, env=None):
            raise OSError("exec failed")

        def slow(argv, timeout, env=None):
            raise subprocess.TimeoutExpired(argv, timeout)
        for run in (self.fake(0, "Traceback ...", []), self.fake(3, json.dumps(doc([])), []), boom, slow):
            with tempfile.TemporaryDirectory() as tmp:
                self.state = os.path.join(tmp, "notify-state.json")
                rc, sender = self.go(run)
                self.assertEqual((rc, sender.lines), (2, ["watcher could not read panes on Mac"]))

    def test_clean_detector_run(self):
        rc, sender = self.go(self.fake(0, json.dumps(doc([])), []))
        self.assertEqual((rc, sender.lines), (0, []))


class CommandSenderTests(Harness):
    """The real sender wraps an existing notifier command. Here the command is
    a fake runner, so nothing is sent."""

    def sender(self, rc=0, out="result=sent\n", exc=None, calls=None):
        def run(argv, timeout, env=None):
            if calls is not None:
                calls.append((argv, env))
            if exc:
                raise exc
            return rc, out
        return N.command_sender("/x/bin/notifier", run, {"PATH": "/x/bin"}, 30)

    def test_argv_and_report_switch(self):
        calls = []
        self.assertEqual(self.sender(calls=calls)("Mac: hello"), N.SENT)
        argv, env = calls[0]
        self.assertEqual(argv, ["/x/bin/notifier", "Mac: hello", "rung:2"])
        self.assertEqual(env["NOTIFY_REPORT"], "1")
        self.assertEqual(env["PATH"], "/x/bin")

    def test_result_lines(self):
        table = {"result=sent\n": N.SENT, "noise\nresult=sent\n": N.SENT, "result=held\n": N.HELD,
                 "result=held-send-failed\n": N.QUEUED, "result=local\n": N.FAILED,
                 "result=dry\n": N.FAILED, "result=whatever\n": N.FAILED, "": N.FAILED,
                 "all good, sent\n": N.FAILED, "result=sent\nresult=local\n": N.FAILED}
        for text, want in table.items():
            self.assertEqual(self.sender(out=text)("x"), want, repr(text))

    def test_nonzero_exit_and_crashes_are_failures(self):
        self.assertEqual(self.sender(rc=2)("x"), N.FAILED)
        self.assertEqual(self.sender(exc=OSError("no such file"))("x"), N.FAILED)
        self.assertEqual(self.sender(exc=subprocess.TimeoutExpired(["n"], 30))("x"), N.FAILED)

    def main(self, run, which, env=None):
        out, err = io.StringIO(), io.StringIO()
        rc = N.main(["--stdin", "--send", "--state", self.state], stdin=io.StringIO(json.dumps(doc([flag()]))),
                    run=run, which=which, now=lambda: NOW, out=out, err=err, env=env or {})
        self.out, self.err = out.getvalue(), err.getvalue()
        return rc

    def test_main_finds_the_sender_on_the_path_and_uses_it(self):
        calls = []

        def run(argv, timeout, env=None):
            calls.append(argv)
            return 0, "result=sent\n"
        rc = self.main(run, lambda name: "/x/bin/" + name)
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [["/x/bin/" + N.DEFAULT_SENDER,
                                  "Mac: 'ORD-1776 settings' waiting on an approval prompt 12 min", "rung:2"]])
        self.assertIn("APPROVAL_WAIT|term_a", self.pinged())

    def test_sender_name_comes_from_flag_or_environment(self):
        seen = []

        def which(name):
            seen.append(name)
            return "/x/" + name
        self.main(lambda argv, timeout, env=None: (0, "result=sent\n"), which, env={"ZORCA_WATCHER_SENDER": "my-ping"})
        self.assertEqual(seen, ["my-ping"])

    def test_no_sender_found_exits_two_and_marks_nothing(self):
        def run(argv, timeout, env=None):
            raise AssertionError("nothing may run")
        rc = self.main(run, lambda name: None)
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(self.state))
        self.assertIn("no sender", self.err)

    def test_secrets_never_appear_in_output_on_a_failure(self):
        env = {"ZORCA_WATCHER_TG_TOKEN": SECRET, "ZAAL_PING_BOT_TOKEN": SECRET, "PATH": "/x"}
        runs = [lambda argv, timeout, env=None: (1, "curl: https://api.example/bot%s/sendMessage refused" % SECRET),
                lambda argv, timeout, env=None: (0, "token %s\nresult=held-send-failed\n" % SECRET),
                lambda argv, timeout, env=None: (0, "result=%s\n" % SECRET)]

        def boom(argv, timeout, env=None):
            raise OSError("cannot run with token " + SECRET)
        for run in runs + [boom]:
            with tempfile.TemporaryDirectory() as tmp:
                self.state = os.path.join(tmp, "notify-state.json")
                rc = self.main(run, lambda name: "/x/" + name, env=env)
                self.assertEqual(rc, 1)
                self.assertNotIn(SECRET, self.out + self.err)
                self.assertNotIn("SECRET", self.out + self.err)
                with open(self.state, encoding="utf-8") as f:
                    self.assertNotIn("SECRET", f.read())


class SourceTests(unittest.TestCase):
    def src(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            return f.read()

    def test_no_network_client_and_no_pane_writing_command(self):
        src = self.src("notify")
        for word in ("urllib", "http.client", "socket", "requests", "orchestration",
                     '"terminal"', '"close"', '"create"', '"split"', '"rename"', '"reply"'):
            self.assertNotIn(word, src, word)

    def test_source_and_tests_are_plain_ascii(self):
        for name in ("notify", "test_notify.py"):
            bad = sorted({c for c in self.src(name) if ord(c) > 127})
            self.assertEqual(bad, [], name)


if __name__ == "__main__":
    unittest.main()
