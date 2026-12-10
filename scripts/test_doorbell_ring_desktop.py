import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "doorbell_ring_desktop", Path(__file__).with_name("doorbell-ring-desktop.py")
)
helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(helper)


class DesktopRingTests(unittest.TestCase):
    def run_helper(self, answer, terminals, args=()):
        payload = {"id": "page", "order_id": "ORD-17", "title": "Check the door",
                   "kind": "new", "machine": "Desktop"}

        def run(command, **kwargs):
            if command[0] == "claude":
                self.assertEqual(command[:4], ["claude", "-p", "--model", "haiku"])
                self.assertEqual(command[command.index("--tools") + 1], "")
                self.assertEqual(kwargs["timeout"], 120)
                for value in ("ORD-17", "Check the door", "new"):
                    self.assertIn(value, command[-1])
                if isinstance(answer, Exception):
                    raise answer
                return subprocess.CompletedProcess(command, 0, answer, "")
            if command[1:3] == ["terminal", "list"]:
                return subprocess.CompletedProcess(command, 0, json.dumps({
                    "ok": True, "result": {"terminals": terminals},
                }), "")
            return subprocess.CompletedProcess(command, 0, '{"ok":true}', "")

        with (
            tempfile.TemporaryDirectory(dir=Path(__file__).parent) as home,
            patch.object(helper.Path, "home", return_value=Path(home)),
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(helper.subprocess, "run", side_effect=run) as proc,
        ):
            code = helper.main(args)
            log = (Path(home) / ".zao" / "logs" / "doorbell-desktop.log").read_text()
            self.assertEqual(len(log.splitlines()), 1)
            return code, [call.args[0] for call in proc.call_args_list], log, stderr.getvalue(), stdout.getvalue()

    def terminal(self, handle="term_new", **overrides):
        return {"title": "Desktop Coordinator", "cwd": r"C:\work\zorca-desktop",
                "connected": True, "handle": handle, "lastActiveAt": 20} | overrides

    def test_wake_sends_exact_line_to_most_recent_connected_pane(self):
        code, commands, log, _, _ = self.run_helper("Analysis\nWAKE\n", [
            self.terminal("term_old", lastActiveAt=5),
            self.terminal(),
            self.terminal("term_offline", connected=False, lastActiveAt=30),
            self.terminal("term_other", cwd=r"C:\work\zorca-desktop-old", lastActiveAt=40),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(commands[-1], [
            "orca", "terminal", "send", "--terminal", "term_new", "--text",
            "New: Check the door. Run it now.", "--enter", "--json",
        ])
        self.assertIn("ORD-17 new WAKE ok", log)

    def test_real_orca_field_shape_worktreepath_and_lastoutputat(self):
        # The shape orca terminal list --json returns on the Desktop (Dec 10):
        # the folder is worktreePath, activity is lastOutputAt in ms, no cwd.
        def real(handle, last, **extra):
            return {"handle": handle, "title": "Zorca coordinator.md hourly tick",
                    "worktreePath": "C:/work/zorca-desktop", "connected": True,
                    "writable": True, "orphaned": False, "lastOutputAt": last} | extra
        code, commands, log, _, _ = self.run_helper("WAKE\n", [
            real("term_a", 1796947000000),
            real("term_b", 1796947020304),
            real("term_orphan", 1796947099999, orphaned=True),
            real("term_ro", 1796947099999, writable=False),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(commands[-1][3:5], ["--terminal", "term_b"])
        self.assertIn("WAKE ok", log)

    def test_skip_never_calls_orca(self):
        code, commands, log, _, _ = self.run_helper("SKIP\n", [])
        self.assertEqual(code, 0)
        self.assertEqual(len(commands), 1)
        self.assertIn("ORD-17 new SKIP", log)

    def test_haiku_failures_wake(self):
        for answer in (subprocess.TimeoutExpired("claude", 120),
                       subprocess.CalledProcessError(1, "claude"), "unclear"):
            with self.subTest(answer=answer):
                code, commands, log, _, _ = self.run_helper(answer, [self.terminal()])
                self.assertEqual(code, 0)
                self.assertEqual(commands[-1][1:3], ["terminal", "send"])
                self.assertIn("WAKE ok", log)

    def test_no_pane_exits_four(self):
        code, commands, log, stderr, _ = self.run_helper("WAKE", [])
        self.assertEqual(code, 4)
        self.assertEqual(len(commands), 2)
        self.assertIn("no connected", stderr)
        self.assertIn("no connected", log)

    def test_dry_run_prints_send_without_executing_it(self):
        code, commands, log, _, stdout = self.run_helper("WAKE", [self.terminal()], ["--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(len(commands), 2)
        self.assertIn("New: Check the door. Run it now.", stdout)
        self.assertIn("dry-run", log)
