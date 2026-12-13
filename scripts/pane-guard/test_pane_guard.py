"""Tests for pane-guard. Run: python3 -m unittest scripts/pane-guard/test_pane_guard.py (or python3 test_pane_guard.py).
The red control: test_exited_control_fails_without_rule shows the exited rule is what closes the dummy pane."""
import importlib.machinery
import importlib.util
import os
import stat
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("pane_guard", os.path.join(HERE, "pane-guard"))
spec = importlib.util.spec_from_loader("pane_guard", loader)
PG = importlib.util.module_from_spec(spec)
loader.exec_module(PG)

NOW = int(time.time() * 1000)
EXITED = "Resume this session with:\nclaude --resume abc-123\nzaal@Mac lane % "
IDLE = "[WAITING FOR YOU] x ctx 20% . done 10:00"
WORK = "[WORKING] x ctx 20%"


def pane(title="ORD-9 dummy", agent="claude", orphaned=False, last_min=None, handle="term_x"):
    return {"handle": handle, "title": title, "agentIdentity": agent, "orphaned": orphaned,
            "lastOutputAt": None if last_min is None else NOW - last_min * 60000,
            "worktreePath": "/w", "branch": "b"}


class Classify(unittest.TestCase):
    def test_exited_bare_shell_closes(self):
        self.assertEqual(PG.classify(pane(agent=None, orphaned=True), EXITED, NOW, set())[0], "exited")

    def test_exited_control_fails_without_rule(self):
        # same pane, but Claude is still the agent and no resume footer: must stay open
        self.assertIsNone(PG.classify(pane(), IDLE, NOW, set())[0])

    def test_resume_text_in_live_agent_pane_is_not_exit(self):
        self.assertIsNone(PG.classify(pane(), EXITED, NOW, set())[0])

    def test_working_never_closed(self):
        self.assertIsNone(PG.classify(pane(last_min=90), WORK, NOW, {9})[0])

    def test_prompt_never_closed(self):
        self.assertIsNone(PG.classify(pane(last_min=90), IDLE + "\nDo you want to proceed?", NOW, {9})[0])

    def test_done_ord_closes(self):
        self.assertEqual(PG.classify(pane(last_min=1), IDLE, NOW, {9})[0], "done")

    def test_idle_30_closes_29_stays(self):
        self.assertTrue(PG.classify(pane(last_min=31), IDLE, NOW, set())[0].startswith("idle"))
        self.assertIsNone(PG.classify(pane(last_min=29), IDLE, NOW, set())[0])

    def test_protected_roles_skip_idle_and_done(self):
        for t in ("Mac orchestrator hourly tick ORD-9", "Idle watchdog ORD-9", "grader, Codex (Mac)"):
            self.assertIsNone(PG.classify(pane(title=t, last_min=99), IDLE, NOW, {9})[0], t)

    def test_protected_roles_skip_the_exited_path_too(self):
        for t in ("grader, Codex (Mac)", "Mac orchestrator hourly tick", "Idle watchdog", "Stall watchdog, 10 min"):
            self.assertIsNone(PG.classify(pane(title=t, agent=None, orphaned=True), EXITED, NOW, set())[0], t)

    def test_own_pane_never(self):
        self.assertIsNone(PG.classify(pane(agent=None, handle="me"), EXITED, NOW, set(), own="me")[0])

    def test_unreadable_screen_kept(self):
        self.assertIsNone(PG.classify(pane(last_min=99), None, NOW, {9})[0])


class Flow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        PG.STATE = self.d
        self.closed = []
        self.panes = [pane(agent=None, orphaned=True, handle="dummy"), pane(handle="live", title="ORD-1 work")]
        PG.list_panes = lambda: self.panes
        PG.fleet = lambda: None
        PG.read_screen = lambda h: EXITED if h == "dummy" else WORK
        PG.orca = lambda a, timeout=30: (self.closed.append(a[-1]) or (0, ""))

    def test_reaper_closes_dummy_exited_pane_and_writes_handoff_first(self):
        out = PG.reap(True)
        self.assertEqual(self.closed, ["dummy"])
        self.assertTrue(out[0].startswith("CLOSED dummy"))
        line = open(os.path.join(self.d, "handoffs.log")).read()
        self.assertIn("dummy", line)
        self.assertIn("claude --resume abc-123", line)

    def test_dry_run_closes_nothing(self):
        PG.reap(False)
        self.assertEqual(self.closed, [])

    def test_cap_waits(self):
        PG.CAP = 2
        self.panes = [pane(handle="a"), pane(handle="b")]
        self.assertEqual(PG.can_open()[0], 4)
        PG.CAP = 3
        self.assertEqual(PG.can_open()[0], 0)

    def test_stop_flag_waits_and_mem_sets_and_clears_it(self):
        PG.CAP = 12
        PG.NOTIFY = "/nonexistent"
        self.panes = [pane(handle="a", last_min=40)]
        PG.read_screen = lambda h: IDLE
        out = PG.mem_guard(True, used=90)
        self.assertIn("stop-new set", out)
        self.assertEqual(PG.can_open()[0], 4)
        self.assertEqual(self.closed, ["a"])
        PG.mem_guard(True, used=79)
        self.assertEqual(PG.can_open()[0], 0)

    def test_mem_between_80_and_85_changes_nothing(self):
        PG.mem_guard(True, used=83)
        self.assertFalse(os.path.exists(PG.stop_flag()))

    def test_cap_uses_the_shared_claude_count(self):
        PG.CAP = 2
        PG.fleet = lambda: {"claude": 2, "codex": 5, "shells": 0, "cap": 2, "sessions": []}
        self.assertEqual(PG.can_open()[0], 4)
        PG.fleet = lambda: {"claude": 1, "codex": 5, "shells": 0, "cap": 2, "sessions": []}
        self.assertEqual(PG.can_open()[0], 0)

    def test_orphans_close_only_under_orca_workspaces_and_after_a_handoff_line(self):
        killed = []
        real = PG.os.kill
        PG.os.kill = lambda pid, sig: killed.append((pid, sig))
        PG.orphans = lambda d: [
            {"pid": 11, "agent": "claude", "cwd": PG.HOME + "/orca/workspaces/x", "age_s": 9, "safe_to_close": True},
            {"pid": 22, "agent": "claude", "cwd": "/Users/z/Documents/mine", "age_s": 99, "safe_to_close": False}]
        try:
            out = PG.close_orphans({}, True, 5)
        finally:
            PG.os.kill = real
        self.assertEqual(killed, [(11, 15)])
        self.assertTrue(any(l.startswith("KEPT orphan pid 22") for l in out))
        self.assertIn("pid 11", open(os.path.join(self.d, "handoffs.log")).read())

    def test_dry_run_kills_nothing(self):
        PG.orphans = lambda d: [{"pid": 11, "agent": "claude", "cwd": "/w", "age_s": 9, "safe_to_close": True}]
        real = PG.os.kill
        PG.os.kill = lambda *a: self.fail("killed in a dry run")
        try:
            self.assertTrue(PG.close_orphans({}, False, 5)[0].startswith("WOULD CLOSE"))
        finally:
            PG.os.kill = real

    def test_unreadable_pane_list_waits(self):
        def boom():
            raise RuntimeError("x")
        PG.list_panes = boom
        self.assertEqual(PG.can_open()[0], 4)


if __name__ == "__main__":
    unittest.main()
