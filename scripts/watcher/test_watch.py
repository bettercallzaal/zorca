#!/usr/bin/env python3
"""Tests for scripts/watcher/watch. Standard library only.

Run from the repo root:  python3 scripts/watcher/test_watch.py

No test calls orca, codex or the network. Every screen and board row here is
SYNTHETIC. The real detector runs against a fake orca and a fake clock.
"""
import concurrent.futures
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def _load():
    loader = importlib.machinery.SourceFileLoader("watch", os.path.join(HERE, "watch"))
    spec = importlib.util.spec_from_loader("watch", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


W = _load()
NOW = 1_800_000_000.0
LEAD, WORK, ME = "term_lead", "term_work", "term_me"
IDLE = ["done", "─" * 40, "❯", "─" * 40, "  ctx 20%"]
BUSY = ["working (esc to interrupt)", "─" * 40, "❯", "─" * 40]
PROMPT = [" Bash command", " Do you want to proceed?", " ❯ 1. Yes", "   2. No"]
FULL = ["working (esc to interrupt)", "─" * 40, "❯", "─" * 40, "  ctx 93%"]


def iso(seconds_ago, now=NOW):
    return datetime.datetime.fromtimestamp(now - seconds_ago, datetime.timezone.utc).isoformat()


def row(order_id, status="Claimed", agent="Desktop coordinator", ago=0, prs=()):
    return {"order_id": order_id, "status": status, "agent": agent, "last_edited": iso(ago), "prs": list(prs)}


class Fake:
    """A fake orca, clock and codex."""

    def __init__(self, screens=None, rows=(), wake=False):
        self.screens = dict(screens or {LEAD: BUSY})
        self.rows, self.wake = list(rows), wake
        self.now, self.calls, self.prompts, self.sent = NOW, [], [], []

    def run(self, argv, timeout):
        self.calls.append(argv)
        verb = argv[1:3]
        if verb == ["terminal", "list"]:
            return 0, json.dumps({"ok": True, "result": {"terminals": [
                {"handle": h, "title": h, "worktreePath": "/w/" + h, "agentIdentity": "claude"}
                for h in self.screens]}})
        if verb == ["terminal", "read"]:
            handle = argv[argv.index("--terminal") + 1]
            if self.screens.get(handle) is None:
                return 1, ""
            tail = self.screens[handle]
            if tail is BUSY or tail is FULL:        # a working tab's timer moves
                tail = ["Working (%ds)" % (self.now - NOW)] + tail
            return 0, json.dumps({"ok": True, "result": {"terminal": {
                "handle": handle, "source": "screen", "tail": tail}}})
        if verb == ["orchestration", "send"]:
            self.sent.append(argv)
            return 0, json.dumps({"ok": True})
        raise AssertionError("unexpected command: %r" % argv)

    def ask(self, prompt, schema, timeout):
        event = prompt.split("EVENT: ")[1].split("\n")[0]
        self.prompts.append((event, prompt, self.now))
        if event == "board read":
            return {"read_ok": True, "rows": self.rows}
        return {"real_problem": True, "wake_lead": self.wake, "note": "x"}

    def events(self, name):
        return [p for e, p, _ in self.prompts if e == name]

    def watcher(self, state, hours=1, lead=LEAD, sender=ME, threaded=False):
        def sleep(seconds):
            self.now += seconds

        def inline(lane, work):
            done = concurrent.futures.Future()
            done.set_result(work())
            return done
        w = W.Watcher(NOW + hours * 3600, "coordinator", lead, sender, state, self.ask, run=self.run,
                      clock=lambda: self.now, sleep=sleep, out=io.StringIO(),
                      start=None if threaded else inline)
        w.now_fake = self
        return w


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = tmp.name

    def looks(self, watcher, count):
        for _ in range(count):
            watcher.one_look()
            watcher.now_fake.now += W.LOOK_SEC

    def two_looks(self, fake):
        w = fake.watcher(self.state)
        w.one_look()
        fake.now += W.LOOK_SEC
        w.one_look()
        return w


class CatchTests(Base):
    def test_permission_prompt_is_caught_on_the_second_look(self):
        fake = Fake({LEAD: BUSY, WORK: PROMPT})
        self.two_looks(fake)
        tabs = fake.events("tab")
        self.assertEqual(len(tabs), 1)
        self.assertIn("APPROVAL_WAIT", tabs[0])
        self.assertIn(WORK, tabs[0])

    def test_high_context_is_caught_on_the_first_look(self):
        fake = Fake({LEAD: BUSY, WORK: FULL})
        fake.watcher(self.state).one_look()
        self.assertIn("context at 93 percent", fake.events("tab")[0])

    def test_stuck_tab_that_cannot_be_read_is_told_as_unseen(self):
        fake = Fake({LEAD: BUSY, WORK: None})
        fake.watcher(self.state).one_look()
        self.assertIn("could not be read", fake.events("tab")[0])

    def test_frozen_busy_tab_is_caught_on_the_second_look(self):
        frozen = ["\u273b Working (1m 1s)", "\u2500" * 40, "\u276f", "\u2500" * 40, "  esc to interrupt"]
        fake = Fake({LEAD: IDLE, WORK: frozen})
        self.two_looks(fake)
        tabs = fake.events("tab")
        self.assertEqual(len(tabs), 1)
        self.assertIn("FROZEN", tabs[0])
        self.assertIn(WORK, tabs[0])

    def test_busy_tab_whose_timer_moves_is_not_frozen(self):
        fake = Fake()
        w = fake.watcher(self.state)
        for n in range(4):
            fake.screens[WORK] = ["Working (%dm)" % n, "\u2500" * 40, "\u276f", "\u2500" * 40, "  esc to interrupt"]
            self.looks(w, 1)
        self.assertEqual(fake.events("tab"), [])

    def test_second_different_permission_prompt_is_not_dropped(self):
        def dialog(command):
            return [" Bash command", "   " + command, " Do you want to proceed?", " \u276f 1. Yes", "   2. No"]
        fake = Fake({LEAD: BUSY, WORK: dialog("rm -r build")})
        w = fake.watcher(self.state)
        self.looks(w, 3)
        fake.screens[WORK] = IDLE
        self.looks(w, 2)
        fake.screens[WORK] = dialog("git push origin topic")
        self.looks(w, 4)
        self.assertEqual(len(fake.events("tab")), 2)
        self.assertIn("git push origin topic", fake.events("tab")[1])

    def test_prompt_replaced_between_looks_is_not_dropped(self):
        fake = Fake({LEAD: BUSY, WORK: PROMPT})
        w = fake.watcher(self.state)
        self.looks(w, 3)
        fake.screens[WORK] = ["   rm -r other"] + PROMPT
        self.looks(w, 2)
        self.assertEqual(len(fake.events("tab")), 2)

    def test_long_turn_does_not_stall_the_looks(self):
        fake = Fake({LEAD: BUSY, WORK: FULL})
        free = threading.Event()
        listed_while_blocked, released = [], []

        def ask(prompt, schema, timeout):
            released.append(free.wait(2))       # False: nothing ran while this turn did
            return None
        w = fake.watcher(self.state, threaded=True)
        w.ask = ask

        def sleep(seconds):
            fake.now += seconds
            if fake.now >= NOW + 1500 and not free.is_set():
                listed_while_blocked.append(sum(c[1:3] == ["terminal", "list"] for c in fake.calls))
                free.set()
        w.sleep = sleep
        w.loop()
        self.assertEqual(listed_while_blocked, [5])
        self.assertTrue(released[0])

    def test_same_pr_on_two_rows(self):
        fake = Fake(rows=[row("ORD-1", agent="Desktop coordinator", prs=["o/r#7"]),
                          row("ORD-2", agent="Orca orchestrator", prs=["https://github.com/o/r/pull/7"])])
        self.two_looks(fake)
        found = fake.events("board findings")
        self.assertEqual(len(found), 1)
        self.assertIn("o/r#7 is on rows of both machines: ORD-1, ORD-2", found[0])

    def test_two_rows_of_one_machine_are_not_a_double_claim(self):
        rows = [row("ORD-1", prs=["o/r#7"]), row("ORD-2", prs=["o/r#7"]),
                row("ORD-3", agent="someone else", prs=["o/r#7"])]
        self.assertEqual(W.board_findings(rows, "Desktop coordinator", "busy", NOW), [])

    def test_idle_lead_with_an_open_row(self):
        fake = Fake({LEAD: IDLE}, rows=[row("ORD-3", status="Open")])
        self.two_looks(fake)
        self.assertIn("idle while 1 row(s) are Open: ORD-3", fake.events("board findings")[0])

    def test_stale_claim(self):
        found = W.board_findings([row("ORD-4", ago=3601), row("ORD-5", ago=3599)],
                                 "Desktop coordinator", "busy", NOW)
        self.assertEqual([k for k, _ in found], ["STALE|ORD-4"])


class NotClaimedTests(Base):
    def test_busy_or_unseen_lead_is_not_called_idle(self):
        for screens, lead in (({LEAD: BUSY}, LEAD), ({LEAD: None}, LEAD), ({LEAD: IDLE}, None)):
            fake = Fake(screens, rows=[row("ORD-3", status="Open")])
            fake.watcher(self.state, lead=lead).one_look()
            self.assertEqual(fake.events("board findings"), [], (screens, lead))

    def test_board_not_read_is_no_finding(self):
        fake = Fake({LEAD: IDLE})
        w = fake.watcher(self.state)
        w.ask = lambda *a: None
        w.board()
        w.collect()
        self.assertEqual((w.reported, fake.sent), ({}, []))


class QuietAndEndTests(Base):
    def test_quiet_hours_with_idle_and_finished_tabs_use_only_the_board_check(self):
        fake = Fake({LEAD: IDLE, "term_done": ["all tests passed", "user@host %"], "term_idle": IDLE})
        w = fake.watcher(self.state, hours=4)
        self.assertEqual(w.loop(), 0)
        self.assertEqual([e for e, _, _ in fake.prompts], ["board read"] * 4)
        self.assertEqual(fake.now, NOW + 4 * 3600)
        self.assertEqual(sum(c[1:3] == ["terminal", "list"] for c in fake.calls), 48)
        self.assertEqual(fake.sent, [])

    def test_a_catch_that_stays_is_told_once(self):
        fake = Fake({LEAD: BUSY, WORK: FULL})
        fake.watcher(self.state, hours=3).loop()
        self.assertEqual(len(fake.events("tab")), 1)

    def test_a_failing_turn_rests_after_three_tries(self):
        fake = Fake({LEAD: BUSY, WORK: FULL})
        w = fake.watcher(self.state)
        tries = []
        w.ask = lambda prompt, schema, timeout: tries.append(prompt) if "EVENT: tab" in prompt else None
        self.looks(w, 8)
        self.assertEqual(len(tries), 3)

    def test_until(self):
        noon = datetime.datetime(2026, 12, 23, 12, 0).timestamp()
        self.assertEqual(W.parse_until("13:00", noon), noon + 3600)
        self.assertEqual(W.parse_until("11:00", noon), noon + 23 * 3600)
        for bad in ("", "25:00", "2026-12-23T11:00", "2026-12-25T12:00"):
            with self.assertRaises(ValueError, msg=bad):
                W.parse_until(bad, noon)


class WakeTests(Base):
    def test_one_fixed_line_to_the_idle_lead_once_an_hour_even_after_a_restart(self):
        fake = Fake({LEAD: IDLE})
        fake.watcher(self.state).wake()
        fake.watcher(self.state).wake()
        self.assertEqual(len(fake.sent), 1)
        argv = fake.sent[0]
        self.assertEqual(argv[argv.index("--to") + 1], LEAD)
        self.assertEqual(argv[argv.index("--body") + 1], W.G.load_ticks(W.G.roles_dir())["coordinator"])
        fake.now += W.WAKE_SEC
        fake.watcher(self.state, hours=3).wake()
        self.assertEqual(len(fake.sent), 2)

    def test_nothing_is_sent_to_a_lead_that_is_busy_prompting_unseen_or_unnamed(self):
        for screen in (BUSY, PROMPT, None, ["❯ half a draft"]):
            fake = Fake({LEAD: screen})
            fake.watcher(self.state).wake()
            self.assertEqual(fake.sent, [], screen)
        for lead, sender in ((None, ME), (LEAD, None)):
            fake = Fake({LEAD: IDLE})
            fake.watcher(self.state, lead=lead, sender=sender).wake()
            self.assertEqual(fake.sent, [])

    def test_only_list_read_and_send_are_ever_run(self):
        fake = Fake({LEAD: IDLE, WORK: PROMPT}, rows=[row("ORD-3", status="Open")], wake=True)
        fake.watcher(self.state).loop()
        self.assertEqual({tuple(c[1:3]) for c in fake.calls},
                         {("terminal", "list"), ("terminal", "read"), ("orchestration", "send")})
        self.assertEqual(len(fake.sent), 1)


class CodexCommandTests(unittest.TestCase):
    def test_turns_are_read_only_and_never_ask(self):
        argv = W.codex_argv("codex", "s", "a", "root")
        self.assertIn("read-only", argv)
        self.assertIn("approval_policy=never", argv)
        self.assertFalse([a for a in argv if a.startswith("--dangerously")])

    def test_a_turn_is_left_with_three_notion_tools_and_nothing_else(self):
        catalog = json.dumps({"models": [{"slug": "m-1", "shell_type": "unified_exec", "tool_mode": "code_mode_only",
                                          "multi_agent_version": "v2",
                                          "experimental_supported_tools": ["send_message_to_user_async"]}]})
        with tempfile.TemporaryDirectory() as tmp:
            flags = W.locked_flags("codex", lambda argv, timeout: (0, catalog), tmp)
            with open(os.path.join(tmp, W.CATALOG_NAME), encoding="utf-8") as f:
                model = json.load(f)["models"][0]
            self.assertIsNone(W.locked_flags("codex", lambda argv, timeout: (1, ""), tmp))
        self.assertIn("--ignore-user-config", flags)
        self.assertIn("web_search=disabled", flags)
        self.assertIn("mcp_servers.notion.enabled_tools=['notion-fetch','notion-query-data-sources',"
                      "'notion-update-page']", flags)
        self.assertEqual((model["shell_type"], model["tool_mode"], model["multi_agent_version"],
                          model["experimental_supported_tools"]), ("disabled", "direct", "disabled", []))


if __name__ == "__main__":
    unittest.main()
