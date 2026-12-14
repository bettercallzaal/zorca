"""Tests for stall-guard (ORD-2400). Standard library only: python -m unittest."""
import datetime
import importlib.machinery
import importlib.util
import json
import os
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

    def __init__(self, panes, list_code=0, mail_code=0, sender_out="result=sent"):
        self.panes, self.list_code, self.mail_code, self.sender_out = panes, list_code, mail_code, sender_out
        self.calls = []

    def __call__(self, argv, timeout=60, env=None):
        self.calls.append(list(argv))
        if argv[1:3] == ["terminal", "list"]:
            return self.list_code, json.dumps({"ok": True, "result": {"terminals": self.panes}})
        if argv[1:3] == ["orchestration", "send"]:
            return self.mail_code, "{}"
        if argv[0] == "fake-sender":
            assert env and env.get("NOTIFY_REPORT") == "1"
            return 0, self.sender_out
        return 0, ""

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


if __name__ == "__main__":
    unittest.main()
