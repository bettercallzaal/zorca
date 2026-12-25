"""Tests for stall-guard (ORD-2400). Standard library only: python -m unittest."""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("stall_guard", os.path.join(HERE, "stall-guard"))
_spec = importlib.util.spec_from_loader("stall_guard", _loader)
sg = importlib.util.module_from_spec(_spec)
_loader.exec_module(sg)

NOW = datetime.datetime(2026, 12, 14, 12, 0, 0, tzinfo=datetime.timezone.utc)


def pane(i, agent="claude", connected=True, orphaned=False):
    return {"handle": "term_%d" % i, "title": "p%d" % i, "agentIdentity": agent,
            "connected": connected, "orphaned": orphaned}


class FakeRun:
    """Stands in for every subprocess: orca list, orca mail, sender, nudge, reaper."""

    def __init__(self, panes, list_code=0, mail_code=0, sender_out="result=sent", list_raw=None, act=(0, "")):
        self.act = act
        self.panes, self.list_code, self.mail_code, self.sender_out = panes, list_code, mail_code, sender_out
        self.list_raw = list_raw
        self.calls = []

    def __call__(self, argv, timeout=60, env=None):
        self.calls.append(list(argv))
        if argv[1:3] == ["terminal", "list"]:
            if self.list_raw is not None:
                return self.list_code, self.list_raw
            return self.list_code, json.dumps({"ok": True, "result": {"terminals": self.panes}})
        if argv[1:3] == ["orchestration", "send"]:
            return self.mail_code, "{}"
        if argv[0] == "fake-sender":
            assert env and env.get("NOTIFY_REPORT") == "1"
            return 0, self.sender_out
        return self.act

    def kinds(self):
        out = []
        for c in self.calls:
            if c[1:3] == ["terminal", "list"]:
                out.append("list")
            elif c[1:3] == ["orchestration", "send"]:
                out.append("mail")
            elif c[0] == "fake-sender":
                out.append("sender")
            elif any(x.endswith("nudge") for x in c):
                out.append("nudge")
            elif any(x.endswith("reap-stale-tabs") for x in c):
                out.append("reap")
        return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state.json")

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, extra, run, minutes_ago=10, now=NOW, post=None):
        argv = ["--state", self.state, "--alert-to", "term_seat"] + extra
        if post is None:
            argv += ["--last-edit", (now - datetime.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")]
        return sg.main(argv, run=run, now=now, post=post or sg.http_post)


class BoardQuiet(Base):
    def test_fresh_board_is_all_clear(self):
        run = FakeRun([pane(1)])
        self.assertEqual(self.go(["--send"], run, minutes_ago=59), 0)
        self.assertEqual(run.kinds(), ["list"])

    def test_sixty_minutes_quiet_alerts_and_nudges(self):
        run = FakeRun([pane(1)])
        self.assertEqual(self.go(["--send", "--sender", "fake-sender"], run, minutes_ago=60), 1)
        self.assertEqual(run.kinds(), ["list", "mail", "sender", "nudge"])
        mail = [c for c in run.calls if c[1:3] == ["orchestration", "send"]][0]
        self.assertIn("BOARD_QUIET", mail[mail.index("--subject") + 1])
        sender = [c for c in run.calls if c[0] == "fake-sender"][0]
        self.assertEqual(sender[2], "rung:3")

    def test_same_quiet_spell_does_not_repeat_within_an_hour(self):
        self.go(["--send"], FakeRun([pane(1)]), minutes_ago=61)
        run = FakeRun([pane(1)])
        later = NOW + datetime.timedelta(minutes=30)
        last = (NOW - datetime.timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rc = sg.main(["--state", self.state, "--alert-to", "term_seat", "--send", "--last-edit", last],
                     run=run, now=later)
        self.assertEqual(rc, 1)
        self.assertEqual(run.kinds(), ["list"])  # held: no mail, no nudge

    def test_same_quiet_spell_repeats_after_an_hour(self):
        self.go(["--send"], FakeRun([pane(1)]), minutes_ago=61)
        run = FakeRun([pane(1)])
        later = NOW + datetime.timedelta(minutes=61)
        last = (NOW - datetime.timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sg.main(["--state", self.state, "--alert-to", "term_seat", "--send", "--last-edit", last],
                run=run, now=later)
        self.assertEqual(run.kinds(), ["list", "mail", "nudge"])

    def test_dry_run_sends_and_writes_nothing(self):
        run = FakeRun([pane(1)])
        self.assertEqual(self.go([], run, minutes_ago=90), 1)
        self.assertEqual(run.kinds(), ["list"])
        self.assertFalse(os.path.exists(self.state))


class PaneCap(Base):
    def test_only_live_agent_panes_count(self):
        panes = [pane(i) for i in range(8)] + [pane(9, agent=None), pane(10, connected=False),
                                                pane(11, orphaned=True)]
        run = FakeRun(panes)
        self.assertEqual(self.go(["--send"], run), 0)

    def test_over_cap_alerts_without_reaper_by_default(self):
        run = FakeRun([pane(i) for i in range(9)])
        self.assertEqual(self.go(["--send"], run), 1)
        self.assertEqual(run.kinds(), ["list", "mail"])

    def test_over_cap_runs_reaper_with_prefix_only(self):
        run = FakeRun([pane(i) for i in range(9)])
        self.go(["--send", "--reap-prefix", "Desktop hourly tick"], run)
        self.assertEqual(run.kinds(), ["list", "mail", "reap"])
        reap = [c for c in run.calls if any(x.endswith("reap-stale-tabs") for x in c)][0]
        self.assertEqual(reap[-2:], ["--title-prefix", "Desktop hourly tick"])


class CannotRead(Base):
    def test_no_token_is_exit_2_and_alerts(self):
        os.environ["ZORCA_PRECHECK_ENV"] = os.path.join(self.tmp.name, "missing.env")
        try:
            run = FakeRun([pane(1)])
            rc = self.go(["--send"], run, post=lambda t, b: (200, {"results": []}))
        finally:
            del os.environ["ZORCA_PRECHECK_ENV"]
        self.assertEqual(rc, 2)
        self.assertEqual(run.kinds(), ["list", "mail"])  # alert, no nudge on a failed read

    def test_notion_error_is_exit_2(self):
        env = os.path.join(self.tmp.name, "t.env")
        with open(env, "w") as fh:
            fh.write("NOTION_TOKEN=x\n")
        os.environ["ZORCA_PRECHECK_ENV"] = env
        try:
            rc = self.go([], FakeRun([pane(1)]), post=lambda t, b: (500, None))
        finally:
            del os.environ["ZORCA_PRECHECK_ENV"]
        self.assertEqual(rc, 2)

    def test_board_read_uses_machine_filter_and_newest_first(self):
        env = os.path.join(self.tmp.name, "t.env")
        with open(env, "w") as fh:
            fh.write("NOTION_TOKEN=x\n")
        seen = {}

        def post(token, body):
            seen.update(body)
            return 200, {"results": [{"last_edited_time": "2026-12-14T10:30:00.000Z"}]}
        os.environ["ZORCA_PRECHECK_ENV"] = env
        try:
            run = FakeRun([pane(1)])
            rc = self.go(["--send"], run, post=post)
        finally:
            del os.environ["ZORCA_PRECHECK_ENV"]
        self.assertEqual(rc, 1)  # 90 minutes quiet
        self.assertEqual(seen["filter"], {"or": [
            {"property": "Machine", "select": {"equals": "Desktop"}},
            {"property": "Agent", "select": {"equals": "Desktop coordinator"}}]})
        self.assertEqual(seen["sorts"][0]["direction"], "descending")
        self.assertEqual(seen["page_size"], 1)

    def test_unreadable_pane_list_is_exit_2(self):
        run = FakeRun([pane(1)], list_code=1)
        self.assertEqual(self.go(["--send"], run), 2)

    def test_failed_mail_is_reported(self):
        run = FakeRun([pane(1)], mail_code=3)
        self.assertEqual(self.go(["--send"], run, minutes_ago=70), 1)
        self.assertIn("nudge", run.kinds())


class FailClosed(Base):
    """Seat review of 14 Dec: a failed read or a TEST run alerts only."""

    def test_failed_board_read_never_reaps(self):
        os.environ["ZORCA_PRECHECK_ENV"] = os.path.join(self.tmp.name, "missing.env")
        try:
            run = FakeRun([pane(i) for i in range(9)])
            rc = self.go(["--send", "--reap-prefix", "Desktop hourly tick"], run,
                         post=lambda t, b: (200, {"results": []}))
        finally:
            del os.environ["ZORCA_PRECHECK_ENV"]
        self.assertEqual(rc, 2)
        self.assertNotIn("reap", run.kinds())
        self.assertEqual(run.kinds().count("mail"), 2)  # CANNOT_READ and PANES_OVER_CAP, alert only

    def test_failed_pane_read_never_nudges(self):
        run = FakeRun([pane(1)], list_code=1)
        self.assertEqual(self.go(["--send"], run, minutes_ago=90), 2)
        self.assertNotIn("nudge", run.kinds())
        self.assertEqual(run.kinds().count("mail"), 2)  # CANNOT_READ and BOARD_QUIET
        # The alert time is kept, so the same fault is held for an hour, not re-sent each run.
        run2 = FakeRun([pane(1)], list_code=1)
        self.go(["--send"], run2, minutes_ago=100, now=NOW + datetime.timedelta(minutes=10))  # same last edit
        self.assertEqual(run2.kinds(), ["list"])

    def test_test_label_alerts_but_never_acts_or_saves(self):
        run = FakeRun([pane(i) for i in range(9)])
        rc = self.go(["--send", "--test-label", "TEST", "--reap-prefix", "Desktop hourly tick"], run,
                     minutes_ago=90)
        self.assertEqual(rc, 1)
        self.assertEqual(run.kinds(), ["list", "mail", "mail"])
        for c in run.calls:
            if c[1:3] == ["orchestration", "send"]:
                self.assertTrue(c[c.index("--subject") + 1].startswith("TEST "))
        self.assertFalse(os.path.exists(self.state))

    def test_non_object_pane_list_is_cannot_read(self):
        for raw in ("[]", "null", "3", '"x"'):
            run = FakeRun([], list_raw=raw)
            self.assertEqual(self.go([], run), 2, raw)


class SelectionPath(unittest.TestCase):
    """stall-guard never picks a pane itself: the reaper gets only --title-prefix
    values and the nudge gets no pane at all (it reads its own allowlist)."""

    def opts(self, **kw):
        o = sg.build_parser().parse_args(["--from", "term_seat"] + kw.pop("extra", []))
        return o

    def test_reaper_argv_is_title_prefixes_only(self):
        seen = []
        o = self.opts(extra=["--reap-prefix", "A tick", "--reap-prefix", "B bot"])
        sg.act("PANES_OVER_CAP", o, run=lambda argv, timeout=60, env=None: (seen.append(argv), (0, ""))[1])
        argv = seen[0]
        self.assertTrue(argv[1].endswith("reap-stale-tabs"))
        self.assertEqual(argv[2:], ["--title-prefix", "A tick", "--title-prefix", "B bot"])

    def test_nudge_argv_names_no_pane(self):
        seen = []
        sg.act("BOARD_QUIET:x", self.opts(), run=lambda argv, timeout=60, env=None: (seen.append(argv), (0, ""))[1])
        argv = seen[0]
        self.assertTrue(argv[1].endswith("nudge"))
        self.assertEqual(argv[2:], ["--send", "--from", "term_seat"])

    def test_no_prefix_means_no_reaper_call(self):
        seen = []
        note, ran = sg.act("PANES_OVER_CAP", self.opts(), run=lambda *a, **k: (seen.append(a), (0, ""))[1])
        self.assertEqual(seen, [])
        self.assertIn("alert only", note)
        self.assertFalse(ran)


class VerdictTwo(Base):
    """Seat verdict of 14 Dec at b9df264e (comment 7698320337): no crash path,
    one key per fault source, stamp only a real send."""

    def with_env(self, data_bytes):
        env = os.path.join(self.tmp.name, "t.env")
        with open(env, "wb") as fh:
            fh.write(data_bytes)
        os.environ["ZORCA_PRECHECK_ENV"] = env

    def tearDown(self):
        os.environ.pop("ZORCA_PRECHECK_ENV", None)
        super().tearDown()

    def mails(self, run):
        return [c[c.index("--subject") + 1] for c in run.calls if c[1:3] == ["orchestration", "send"]]

    def test_null_row_is_cannot_read_with_alert(self):
        self.with_env(b"NOTION_TOKEN=x\n")
        run = FakeRun([pane(1)])
        rc = self.go(["--send"], run, post=lambda t, b: (200, {"results": [None]}))
        self.assertEqual(rc, 2)
        self.assertTrue(any("CANNOT_READ: board" in m for m in self.mails(run)))

    def test_token_file_not_utf8_is_cannot_read_with_alert(self):
        self.with_env(b"NOTION_TOKEN=\xff\xfe\xfa\n")
        run = FakeRun([pane(1)])
        rc = self.go(["--send"], run, post=lambda t, b: (200, {"results": []}))
        self.assertEqual(rc, 2)
        self.assertTrue(any("CANNOT_READ: board" in m for m in self.mails(run)))

    def test_unexpected_error_in_a_read_is_cannot_read(self):
        self.with_env(b"NOTION_TOKEN=x\n")

        def boom(t, b):
            raise RuntimeError("x")
        run = FakeRun([pane(1)])
        self.assertEqual(self.go(["--send"], run, post=boom), 2)
        self.assertTrue(any("unexpected RuntimeError" in m for m in self.mails(run)))

    def test_unexpected_error_anywhere_is_exit_2(self):
        def run(argv, timeout=60, env=None):
            if argv[1:3] == ["terminal", "list"]:
                return 0, json.dumps({"ok": True, "result": {"terminals": []}})
            raise RuntimeError("mail blew up")
        self.assertEqual(self.go(["--send"], run, minutes_ago=90), 2)

    def test_new_fault_source_is_not_held_behind_an_old_one(self):
        run = FakeRun([pane(1)], list_code=1)
        self.go(["--send"], run)  # panes fault, alerted and stamped
        self.with_env(b"NOTION_TOKEN=x\n")
        run2 = FakeRun([pane(1)], list_code=1)
        later = NOW + datetime.timedelta(minutes=10)
        rc = sg.main(["--state", self.state, "--alert-to", "term_seat", "--send"],
                     run=run2, now=later, post=lambda t, b: (500, None))
        self.assertEqual(rc, 2)
        mails = self.mails(run2)
        self.assertEqual(len(mails), 1)  # the panes fault is held, the board fault is new
        self.assertIn("CANNOT_READ: board", mails[0])

    def test_failed_alert_is_not_stamped_and_retries(self):
        run = FakeRun([pane(1)], mail_code=3)
        self.go(["--send"], run, minutes_ago=90)
        run2 = FakeRun([pane(1)])
        self.go(["--send"], run2, minutes_ago=100, now=NOW + datetime.timedelta(minutes=10))
        self.assertEqual(len(self.mails(run2)), 1)  # retried, not held

    def test_sender_held_alone_is_not_a_send(self):
        o = sg.build_parser().parse_args(["--sender", "fake-sender"])
        notes, delivered = sg.alert("x", o, run=FakeRun([], sender_out="result=held"))
        self.assertFalse(delivered)
        notes, delivered = sg.alert("x", o, run=FakeRun([], sender_out="result=sent"))
        self.assertTrue(delivered)


class VerdictThree(Base):
    """Seat verdict of 14 Dec at ea93aee1 (comment 7698449418): separate
    alerted and acted stamps."""

    def run_at(self, minutes_later, run, last_edit_ago_at_now=90):
        last = (NOW - datetime.timedelta(minutes=last_edit_ago_at_now)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return sg.main(["--state", self.state, "--alert-to", "term_seat", "--send", "--last-edit", last],
                       run=run, now=NOW + datetime.timedelta(minutes=minutes_later))

    def test_mail_down_three_runs_gives_one_action(self):
        kinds = []
        for i in range(3):
            run = FakeRun([pane(1)], mail_code=3)
            self.run_at(10 * i, run)
            kinds += run.kinds()
        self.assertEqual(kinds.count("nudge"), 1)
        self.assertEqual(kinds.count("mail"), 3)  # the alert keeps retrying while undelivered

    def test_alert_during_read_fault_acts_on_first_clean_run(self):
        run = FakeRun([pane(1)], list_code=1)  # pane read fails: alert only
        self.assertEqual(self.run_at(0, run), 2)
        self.assertNotIn("nudge", run.kinds())
        self.assertIn("mail", run.kinds())
        run2 = FakeRun([pane(1)])  # clean, 10 minutes later, same quiet spell
        self.assertEqual(self.run_at(10, run2), 1)
        self.assertEqual(run2.kinds(), ["list", "nudge"])  # acts now; the alert stays held

    def test_action_repeats_only_after_its_own_hour(self):
        self.run_at(0, FakeRun([pane(1)]))
        run = FakeRun([pane(1)])
        self.run_at(30, run)
        self.assertEqual(run.kinds(), ["list"])
        run = FakeRun([pane(1)])
        self.run_at(61, run)
        self.assertEqual(run.kinds(), ["list", "mail", "nudge"])

    def test_state_keeps_both_stamps(self):
        self.run_at(0, FakeRun([pane(1)]))
        with open(self.state) as fh:
            st = json.load(fh)
        key = [k for k in st["alerted"] if k.startswith("BOARD_QUIET")][0]
        self.assertIn(key, st["acted"])


class VerdictFour(Base):
    """Verdicts of 14 Dec at f7b71b50: a malformed pane entry, a state file with
    the wrong inner shape, and "acted" stamped when nothing ran."""

    def run_at(self, minutes_later, run, extra=(), ago=90):
        last = (NOW - datetime.timedelta(minutes=ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return sg.main(["--state", self.state, "--alert-to", "term_seat", "--send", "--last-edit", last] + list(extra),
                       run=run, now=NOW + datetime.timedelta(minutes=minutes_later))

    def mails(self, run):
        return [c[c.index("--subject") + 1] for c in run.calls if c[1:3] == ["orchestration", "send"]]

    def saved(self):
        with open(self.state) as fh:
            return json.load(fh)

    def put(self, text):
        with open(self.state, "w") as fh:
            fh.write(text)

    def test_malformed_pane_entry_is_cannot_read_with_alert(self):
        good = [pane(i) for i in range(8)]
        for bad in (None, 3, "term_9", [], {}, dict(pane(9), handle=None), dict(pane(9), handle=""),
                    dict(pane(9), agentIdentity=["claude"]), dict(pane(9), connected="false"),
                    dict(pane(9), orphaned="no")):
            if os.path.exists(self.state):
                os.remove(self.state)
            run = FakeRun(good + [bad])
            self.assertEqual(self.run_at(0, run), 2, bad)
            self.assertTrue(any("CANNOT_READ: panes: orca terminal list: entry 8" in m for m in self.mails(run)), bad)
            self.assertNotIn("nudge", run.kinds())

    def test_agent_pane_without_connected_or_orphaned_is_not_counted_live(self):
        for name in ("connected", "orphaned"):
            missing = pane(9)
            del missing[name]
            for bad in (missing, dict(pane(9), **{name: None})):
                run = FakeRun([pane(i) for i in range(8)] + [bad])
                with self.assertRaises(sg.CannotRead) as err:
                    sg.live_panes("orca", run=run)
                self.assertIn("entry 8 has a %s" % name, str(err.exception))

    def test_plain_shell_without_connected_or_orphaned_is_a_good_entry(self):
        shell = {"handle": "term_9"}
        run = FakeRun([pane(1), shell, dict(shell, connected=None, orphaned=None)])
        self.assertEqual(len(sg.live_panes("orca", run=run)), 1)

    def test_plain_shell_without_agent_is_a_good_entry(self):
        shell = pane(9)
        del shell["agentIdentity"]
        self.assertEqual(self.run_at(0, FakeRun([pane(i) for i in range(8)] + [shell]), ago=5), 0)

    def test_wrong_state_shape_alerts_then_recovers(self):
        for text in ("[]", "null", '{"alerted": null}', '{"alerted": [1]}', '{"acted": "x"}',
                     '{"alerted": {"k": 5}}', '{"acted": {"k": null}}', '{"acted": {"k": "soon"}}'):
            self.put(text)
            run = FakeRun([pane(1)])
            self.assertEqual(self.run_at(0, run), 2, text)
            self.assertTrue(any("CANNOT_READ: state" in m for m in self.mails(run)), text)
            self.assertNotIn("nudge", run.kinds(), text)
            run2 = FakeRun([pane(1)])
            self.assertEqual(self.run_at(10, run2), 1, text)  # the file is good again
            self.assertEqual(run2.kinds(), ["list", "nudge"], text)

    def test_bad_state_is_kept_until_its_alert_is_delivered(self):
        self.put('{"alerted": null}')
        self.assertEqual(self.run_at(0, FakeRun([pane(1)], mail_code=3)), 2)
        self.assertEqual(self.saved(), {"alerted": None})
        run = FakeRun([pane(1)])
        self.assertEqual(self.run_at(10, run), 2)
        self.assertTrue(any("CANNOT_READ: state" in m for m in self.mails(run)))

    def test_state_without_acted_is_still_read(self):
        self.put('{"alerted": {"PANES_OVER_CAP": "2026-12-14T11:50:00Z"}}')
        run = FakeRun([pane(i) for i in range(9)])
        self.assertEqual(self.run_at(0, run, ["--reap-prefix", "tick"], ago=5), 1)
        self.assertEqual(run.kinds(), ["list", "reap"])

    def test_prefix_added_later_reaps_on_the_next_run(self):
        nine = [pane(i) for i in range(9)]
        self.run_at(0, FakeRun(nine), ago=5)
        self.assertEqual(self.saved()["acted"], {})
        run = FakeRun(nine)
        self.run_at(10, run, ["--reap-prefix", "tick"], ago=5)
        self.assertEqual(run.kinds(), ["list", "reap"])

    def test_nudge_is_recorded_only_when_it_ran(self):
        for answer, ran in (((0, "nothing to nudge"), True), ((1, "FAILED"), False), ((2, ""), False),
                            ((-1, "no such file"), False), ((sg.TIMED_OUT, "timed out"), True),
                            ((2, "nudged: seat STALLED\n"), True),
                            ((1, "nudged: seat STALLED\nFAILED, not recorded, will try again next run: w\n"), False),
                            ((2, "nudged: seat STALLED\nFAILED, not recorded, will try again next run: w\n"), False)):
            if os.path.exists(self.state):
                os.remove(self.state)
            self.run_at(0, FakeRun([pane(1)], act=answer))
            run = FakeRun([pane(1)], act=answer)
            self.run_at(10, run)
            self.assertEqual("nudge" in run.kinds(), not ran, answer)

    def test_reaper_that_could_not_run_is_tried_again(self):
        nine = [pane(i) for i in range(9)]
        for answer, ran in (((0, "REAP STALE TABS: 0 matching panes, did nothing"), True),
                            ((0, "REAP STALE TABS: could not run: orca"), False), ((2, ""), False)):
            if os.path.exists(self.state):
                os.remove(self.state)
            self.run_at(0, FakeRun(nine, act=answer), ["--reap-prefix", "tick"], ago=5)
            run = FakeRun(nine, act=answer)
            self.run_at(10, run, ["--reap-prefix", "tick"], ago=5)
            self.assertEqual("reap" in run.kinds(), not ran, answer)

    def test_reaper_with_a_failed_close_is_tried_again(self):
        nine = [pane(i) for i in range(9)]
        summary = "REAP STALE TABS: matched 2, closed %d, kept 0, skipped 0, failed %d\n"
        for answer, ran in (((0, summary % (1, 1)), False), ((0, summary % (0, 12)), False),
                            ((0, summary % (2, 0)), True)):
            if os.path.exists(self.state):
                os.remove(self.state)
            self.run_at(0, FakeRun(nine, act=answer), ["--reap-prefix", "tick"], ago=5)
            self.assertEqual("PANES_OVER_CAP" in self.saved()["acted"], ran, answer)
            run = FakeRun(nine, act=answer)
            self.run_at(10, run, ["--reap-prefix", "tick"], ago=5)
            self.assertEqual("reap" in run.kinds(), not ran, answer)

    def test_state_that_cannot_be_saved_means_no_action(self):
        os.mkdir(self.state + ".tmp")  # every save fails; the state file itself reads as absent
        for i in range(3):
            run = FakeRun([pane(n) for n in range(9)])
            self.assertEqual(self.run_at(10 * i, run, ["--reap-prefix", "tick"]), 2)
            self.assertNotIn("nudge", run.kinds())
            self.assertNotIn("reap", run.kinds())
            # one alert for the failed save, with both catches in it, and held for the hour after
            self.assertEqual(run.kinds().count("mail"), 1 if i == 0 else 0)
            if i == 0:
                for part in ("CANNOT_READ: state: not saved", "BOARD_QUIET", "PANES_OVER_CAP"):
                    self.assertIn(part, self.mails(run)[0])

    def test_action_is_on_disk_before_its_script_starts(self):
        seen = []
        fake = FakeRun([pane(1)])

        def run(argv, timeout=60, env=None):
            if any(x.endswith("nudge") for x in argv):
                seen.extend(self.saved()["acted"])
            return fake(argv, timeout, env)
        self.run_at(0, run)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("BOARD_QUIET:"))

    def test_stamp_in_the_future_is_due(self):
        later = "2027-01-13T12:00:00Z"
        self.put(json.dumps({"alerted": {"PANES_OVER_CAP": later}, "acted": {"PANES_OVER_CAP": later}}))
        run = FakeRun([pane(i) for i in range(9)])
        self.run_at(0, run, ["--reap-prefix", "tick"], ago=5)
        self.assertEqual(run.kinds(), ["list", "mail", "reap"])
        self.assertEqual(self.saved()["alerted"]["PANES_OVER_CAP"], "2026-12-14T12:00:00Z")
        self.assertEqual(self.saved()["acted"]["PANES_OVER_CAP"], "2026-12-14T12:00:00Z")

    def test_run_cmd_tells_a_timeout_from_a_failed_start(self):
        self.assertEqual(sg.run_cmd([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)[0], sg.TIMED_OUT)
        self.assertEqual(sg.run_cmd([os.path.join(self.tmp.name, "missing")])[0], -1)


class VerdictFive(Base):
    """Verdict of 23 Dec at 06ea4606: one failed read is not a recovery."""

    def mails(self, run, catch):
        return [c for c in run.calls if c[1:3] == ["orchestration", "send"]
                and (" %s:" % catch) in c[c.index("--subject") + 1]]

    def test_failed_board_read_keeps_the_quiet_stamps(self):
        env = os.path.join(self.tmp.name, "t.env")
        with open(env, "w") as fh:
            fh.write("NOTION_TOKEN=x\n")
        os.environ["ZORCA_PRECHECK_ENV"] = env
        good = lambda t, b: (200, {"results": [{"last_edited_time": "2026-12-14T10:30:00.000Z"}]})
        bad = lambda t, b: (500, None)
        alerts, nudges = [], []
        try:
            for minute in range(0, 70, 10):  # every other board read fails
                run = FakeRun([pane(1)])
                sg.main(["--state", self.state, "--alert-to", "term_seat", "--send"], run=run,
                        now=NOW + datetime.timedelta(minutes=minute),
                        post=bad if minute % 20 else good)
                alerts += [minute] * len(self.mails(run, "BOARD_QUIET"))
                nudges += [minute] * run.kinds().count("nudge")
        finally:
            del os.environ["ZORCA_PRECHECK_ENV"]
        self.assertEqual(alerts, [0, 60])
        self.assertEqual(nudges, [0, 60])

    def test_failed_pane_read_keeps_the_cap_stamps(self):
        nine = [pane(i) for i in range(9)]
        alerts, reaps = [], []
        for minute in range(0, 70, 10):  # every other pane read fails
            run = FakeRun(nine, list_code=1 if minute % 20 else 0)
            self.go(["--send", "--reap-prefix", "tick"], run, minutes_ago=5,
                    now=NOW + datetime.timedelta(minutes=minute))
            alerts += [minute] * len(self.mails(run, "PANES_OVER_CAP"))
            reaps += [minute] * run.kinds().count("reap")
        self.assertEqual(alerts, [0, 60])
        self.assertEqual(reaps, [0, 60])


class VerdictSix(Base):
    """Verdict of 23 Dec at 41d492f7: an error outside the reads must alert too."""

    def setUp(self):
        super().setUp()
        self.real_save = sg.save_state
        self.addCleanup(setattr, sg, "save_state", self.real_save)

    def break_late(self):
        def boom(path, state):  # the last step of a run; not an OSError, so nothing local catches it
            raise RuntimeError("private detail")
        sg.save_state = boom

    def at(self, minute, run, extra=("--send",)):
        return self.go(list(extra), run, now=NOW + datetime.timedelta(minutes=minute))

    def test_late_error_sends_one_alert(self):
        self.break_late()
        run = FakeRun([pane(1)])
        self.assertEqual(self.at(0, run), 2)
        self.assertEqual(run.kinds(), ["list", "mail"])
        mail = run.calls[-1]
        subject = mail[mail.index("--subject") + 1]
        self.assertIn("CANNOT_READ: run: unexpected RuntimeError", subject)
        self.assertNotIn("private detail", " ".join(mail))

    def test_lasting_error_alerts_once_an_hour(self):
        self.break_late()
        sent = []
        for minute in range(0, 130, 10):
            run = FakeRun([pane(1)])
            self.assertEqual(self.at(minute, run), 2)
            sent += [minute] * run.kinds().count("mail")
        self.assertEqual(sent, [0, 60, 120])

    def test_clean_runs_between_errors_do_not_reset_the_hour(self):
        sent = []
        for minute in range(0, 70, 10):
            if minute % 20:
                sg.save_state = self.real_save
            else:
                self.break_late()
            run = FakeRun([pane(1)])
            self.assertEqual(self.at(minute, run), 0 if minute % 20 else 2)
            sent += [minute] * run.kinds().count("mail")
        self.assertEqual(sent, [0, 60])

    def test_failed_send_is_safe_and_tried_again(self):
        self.break_late()
        self.assertEqual(self.at(0, FakeRun([pane(1)], mail_code=1)), 2)
        run = FakeRun([pane(1)])
        self.assertEqual(self.at(10, run), 2)
        self.assertEqual(run.kinds().count("mail"), 1)
        run = FakeRun([pane(1)])
        self.at(20, run)
        self.assertEqual(run.kinds().count("mail"), 0)

    def test_send_that_raises_is_safe_and_does_not_stop_the_other_channel(self):
        self.break_late()
        for broken in ("mail", "sender"):
            stamp = self.state + ".run-error"
            if os.path.exists(stamp):
                os.remove(stamp)
            tried = []
            for minute in (0, 10):
                fake = FakeRun([pane(1)])

                def run(argv, timeout=60, env=None):
                    out = fake(argv, timeout, env)
                    if fake.kinds()[-1] == broken:
                        raise RuntimeError("send broke")
                    return out
                self.assertEqual(self.at(minute, run, ("--send", "--sender", "fake-sender")), 2)
                tried.append(fake.kinds())
            self.assertEqual(tried, [["list", "mail", "sender"], ["list"]], broken)

    def test_every_send_raising_still_exits_2(self):
        self.break_late()
        fake = FakeRun([pane(1)])

        def run(argv, timeout=60, env=None):
            out = fake(argv, timeout, env)
            if fake.kinds()[-1] == "mail":
                raise RuntimeError("send broke")
            return out
        self.assertEqual(self.at(0, run), 2)
        self.assertFalse(os.path.exists(self.state + ".run-error"))

    def test_time_that_cannot_be_saved_still_alerts_and_exits_2(self):
        self.break_late()
        os.mkdir(self.state + ".run-error")
        run = FakeRun([pane(1)])
        self.assertEqual(self.at(0, run), 2)
        self.assertEqual(run.kinds().count("mail"), 1)

    def test_dry_run_and_test_label_save_nothing(self):
        real = sg.find_catches
        self.addCleanup(setattr, sg, "find_catches", real)

        def boom(*args):
            raise RuntimeError("late")
        sg.find_catches = boom
        for extra, mails in (((), 0), (("--send", "--test-label", "TEST"), 1)):
            run = FakeRun([pane(1)])
            self.assertEqual(self.at(0, run, extra), 2)
            self.assertEqual(run.kinds().count("mail"), mails)
            self.assertEqual(os.listdir(self.tmp.name), [])


class ReviewOfDec24(Base):
    """Review of 24 Dec at aa6d7974: a failed state save went untold, a quiet board
    mailed every run, a .sh sender could not start on Windows, and the alert held a full path."""

    run_at, mails, put = VerdictFour.run_at, VerdictFour.mails, VerdictFour.put

    def break_saves(self):
        os.mkdir(self.state + ".tmp")  # every save fails; the state file itself reads as absent

    def test_failed_save_on_a_healthy_board_alerts_once_an_hour(self):
        self.break_saves()
        sent = {}
        for minute in range(0, 130, 10):
            run = FakeRun([pane(1)])
            self.assertEqual(self.run_at(minute, run, ago=5 - minute), 2, minute)  # the board stays fresh
            sent[minute] = self.mails(run)
            self.assertEqual(run.kinds(), ["list"] + ["mail"] * len(sent[minute]), minute)
        self.assertEqual([m for m in sent if sent[m]], [0, 60, 120])
        line = sent[0][0]
        self.assertTrue(line.startswith("stall-guard Desktop: CANNOT_READ: state: not saved (PermissionError)")
                        or line.startswith("stall-guard Desktop: CANNOT_READ: state: not saved (IsADirectoryError)"), line)
        self.assertNotIn("also:", line)
        self.assertNotIn(self.tmp.name, line)

    def test_failed_save_on_a_quiet_board_alerts_once_an_hour_and_never_nudges(self):
        self.break_saves()
        sent = {}
        for minute in range(0, 70, 10):
            run = FakeRun([pane(1)])
            self.assertEqual(self.run_at(minute, run, ago=90), 2, minute)
            sent[minute] = self.mails(run)
            self.assertNotIn("nudge", run.kinds(), minute)
        self.assertEqual([m for m in sent if sent[m]], [0, 60])
        self.assertEqual(len(sent[0]), 1)
        self.assertIn("CANNOT_READ: state: not saved", sent[0][0])
        self.assertIn("also: BOARD_QUIET: no Desktop Agent orders row edited for 90 min", sent[0][0])

    def test_a_save_that_works_again_goes_back_to_the_usual_alerts(self):
        self.break_saves()
        self.assertEqual(self.run_at(0, FakeRun([pane(1)])), 2)
        os.rmdir(self.state + ".tmp")
        run = FakeRun([pane(1)])
        self.assertEqual(self.run_at(10, run), 1)
        self.assertEqual(run.kinds(), ["list", "mail", "nudge"])
        self.assertTrue(self.mails(run)[0].startswith("stall-guard Desktop: BOARD_QUIET"))

    def test_a_sh_sender_is_started_through_bash_on_windows(self):
        git = sg.GIT_BASH[0]
        self.assertEqual(sg.sender_argv("C:/x/zao-notify.sh", "nt", lambda n: None, lambda p: p == git),
                         [git, "C:/x/zao-notify.sh"])
        self.assertEqual(sg.sender_argv("zao-notify.SH", "nt", lambda n: "B:/bash.exe" if n == "bash" else None,
                                        lambda p: False), ["B:/bash.exe", "zao-notify.SH"])
        self.assertEqual(sg.sender_argv("zao-notify.sh", "nt", lambda n: None, lambda p: False), ["zao-notify.sh"])
        self.assertEqual(sg.sender_argv("notify.exe", "nt", lambda n: "B:/bash.exe", lambda p: True), ["notify.exe"])
        self.assertEqual(sg.sender_argv("/x/zao-notify.sh", "posix", lambda n: "/bin/bash", lambda p: True),
                         ["/x/zao-notify.sh"])

    @unittest.skipUnless(os.name == "nt" and len(sg.sender_argv("x.sh")) == 2, "needs Windows with bash")
    def test_a_real_sh_sender_starts_on_windows(self):
        sender = os.path.join(self.tmp.name, "made-up-notify.sh")
        with open(sender, "w", newline="\n") as fh:
            fh.write('#!/bin/sh\n[ "$NOTIFY_REPORT" = 1 ] && echo "result=sent $2"\n')
        o = sg.build_parser().parse_args(["--sender", sender])
        notes, delivered = sg.alert("made-up line", o)  # the real run_cmd
        self.assertEqual((notes, delivered), (["sender result=sent"], True))

    def test_a_bad_state_file_is_named_without_its_folder(self):
        for text in ("[]", "{", '{"alerted": [1]}', '{"acted": {"k": "soon"}}'):
            self.put(text)
            run = FakeRun([pane(1)])
            self.assertEqual(self.run_at(0, run, ago=5), 2, text)
            line = self.mails(run)[0]
            self.assertIn("CANNOT_READ: state", line, text)
            self.assertIn("state.json", line, text)
            self.assertNotIn(self.tmp.name, line, text)
            self.assertNotIn(os.sep, line, text)


if __name__ == "__main__":
    unittest.main()
