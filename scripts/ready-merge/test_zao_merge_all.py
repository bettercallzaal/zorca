"""Tests for zao-merge-all. Run: python3 test_zao_merge_all.py"""
import importlib.machinery
import importlib.util
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
# ZAO_MERGE_ALL_PATH points the suite at another artifact (the red control uses this)
TARGET = os.environ.get("ZAO_MERGE_ALL_PATH") or os.path.join(HERE, "zao-merge-all")
ld = importlib.machinery.SourceFileLoader("zao_merge_all", TARGET)
MA = importlib.util.module_from_spec(importlib.util.spec_from_loader("zao_merge_all", ld))
ld.exec_module(MA)
H1, H2, H3 = "a" * 40, "b" * 40, "c" * 40


class FakeGo:
    def __init__(self, entries, statuses=None):
        self.entries, self.calls = entries, []
        self.statuses = statuses or {}

    def load_entries_from_dashboard(self):
        return list(self.entries)

    def parse_batch_line(self, ln):
        return None

    def run_batch(self, entries, execute, skip_failed, max_workers, on_progress):
        self.calls.append((entries, execute, skip_failed))
        pre = [{"repo": e["repo"], "number": e["number"], "head": e["head"],
                "status": self.statuses.get(e["number"], "PASS"), "reason": "x"} for e in entries]
        merged = [{"repo": r["repo"], "number": r["number"], "merged": True} for r in pre if r["status"] == "PASS"] if execute else []
        return {"preflight": pre, "merged": merged, "verified": [], "superseded_to_close": [], "aborted": False, "exit_code": 0}

    def format_report(self, res, execute):
        return "REPORT"


def E(n, head):
    return {"repo": "o/r", "number": n, "head": head, "extra_args": []}


def run(argv, go, agent=lambda: False):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = MA.main(argv, go=go, agent=agent)
    return rc, out.getvalue(), err.getvalue()


class T(unittest.TestCase):
    def setUp(self):
        MA.HOLD_FILE = os.path.join(tempfile.mkdtemp(), "none.txt")

    def test_agent_session_is_refused_and_touches_nothing(self):
        go = FakeGo([E(1, H1)])
        rc, out, err = run([], go, agent=lambda: True)
        self.assertEqual((rc, go.calls), (2, []))
        self.assertIn("REFUSED", err)

    def test_control_same_call_outside_an_agent_merges(self):
        go = FakeGo([E(1, H1)])
        rc, out, _ = run([], go)
        self.assertEqual(rc, 0)
        self.assertTrue(go.calls[0][1])           # execute
        self.assertIn("TOTAL: 1 merged, 0 refused, 0 on hold", out)

    def test_dry_run_does_not_execute(self):
        go = FakeGo([E(1, H1)])
        rc, out, _ = run(["--dry-run"], go)
        self.assertFalse(go.calls[0][1])
        self.assertIn("nothing merged", out)

    def test_hold_flag_and_hold_file_skip(self):
        with open(MA.HOLD_FILE, "w") as f:
            f.write("o/r#3\n")
        go = FakeGo([E(1, H1), E(2, H2), E(3, H3)])
        rc, out, _ = run(["--hold", "o/r#2"], go)
        self.assertEqual([e["number"] for e in go.calls[0][0]], [1])
        self.assertIn("TOTAL: 1 merged, 0 refused, 2 on hold", out)

    def test_a_refused_pr_does_not_stop_the_rest_and_exit_is_1(self):
        go = FakeGo([E(1, H1), E(2, H2)], statuses={2: "FAIL"})
        rc, out, _ = run([], go)
        self.assertEqual(rc, 1)
        self.assertTrue(go.calls[0][2])           # skip_failed
        self.assertIn("TOTAL: 1 merged, 1 refused", out)

    def test_nothing_ready_is_not_an_error(self):
        rc, out, _ = run([], FakeGo([]))
        self.assertEqual(rc, 0)
        self.assertIn("0 PRs", out)

    def test_in_agent_session_sees_env_marker_and_ancestor(self):
        self.assertTrue(MA.in_agent_session(env={"CLAUDECODE": "1"}))
        self.assertTrue(MA.in_agent_session(env={"CODEX_THREAD_ID": "x"}, ps=lambda pid: ["1", "login"]))
        self.assertTrue(MA.in_agent_session(env={}, ps=lambda pid: ["1", "Codex.exe"]))
        chain = {os.getppid(): ["50", "zsh"], 50: ["1", "/x/claude"]}
        self.assertTrue(MA.in_agent_session(env={}, ps=lambda pid: chain[pid]))
        chain2 = {os.getppid(): ["50", "zsh"], 50: ["1", "login"]}
        self.assertFalse(MA.in_agent_session(env={}, ps=lambda pid: chain2[pid]))

    def test_unreadable_hold_file_refuses_and_merges_nothing(self):
        with open(MA.HOLD_FILE, "w") as f:
            f.write("o/r#1\n")
        os.chmod(MA.HOLD_FILE, 0)
        self.addCleanup(os.chmod, MA.HOLD_FILE, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(MA.HOLD_FILE, os.R_OK):
            self.skipTest("running as a user that can read mode 0 files")
        go = FakeGo([E(1, H1)])
        rc, out, err = run([], go)
        self.assertEqual((rc, go.calls), (2, []))
        self.assertIn("REFUSED", err)

    def test_malformed_hold_file_refuses(self):
        with open(MA.HOLD_FILE, "wb") as f:
            f.write(b"\xff\xfe\x00bad")
        go = FakeGo([E(1, H1)])
        rc, _, err = run([], go)
        self.assertEqual((rc, go.calls), (2, []))

    def test_a_hold_written_without_its_repo_refuses_and_a_comment_does_not(self):
        for text in ("#12\n", "# held today\n#12 waits on art\n", "  # 12\n"):
            with open(MA.HOLD_FILE, "w") as f:
                f.write(text)
            go = FakeGo([E(1, H1)])
            rc, _, err = run([], go)
            self.assertEqual((rc, go.calls), (2, []), text)
            self.assertIn("is not OWNER/REPO#N", err)
        with open(MA.HOLD_FILE, "w") as f:
            f.write("# held today\n#none\n")
        self.assertEqual(MA.read_holds([]), set())

    def test_unreadable_process_listing_is_treated_as_agent(self):
        self.assertTrue(MA.in_agent_session(env={}, ps=lambda pid: []))          # empty ps output
        self.assertTrue(MA.in_agent_session(env={}, ps=lambda pid: ["x"]))       # one field only
        self.assertTrue(MA.in_agent_session(env={}, ps=lambda pid: ["notanint", "zsh"]))

    def test_red_control_suite_fails_against_an_unsafe_artifact(self):
        """The same suite, pointed at a copy with the fail-closed code removed, must FAIL."""
        if os.environ.get("ZAO_MERGE_ALL_PATH"):
            self.skipTest("already running against an alternate artifact")
        src = open(TARGET, encoding="utf-8").read()
        unsafe = src.replace("        return True  # cannot inspect the process tree: refuse rather than assume it is safe",
                             "        return False")
        unsafe = unsafe.replace("        raise HoldReadError(\"cannot read hold file %s: %s\" % (path, e))", "        pass")
        self.assertNotEqual(unsafe, src)
        self.assertEqual(src.count("return False"), unsafe.count("return False") - 1)
        d = tempfile.mkdtemp()
        alt = os.path.join(d, "zao-merge-all")
        open(alt, "w", encoding="utf-8").write(unsafe)
        env = dict(os.environ, ZAO_MERGE_ALL_PATH=alt)
        r = subprocess.run([sys.executable, os.path.join(HERE, "test_zao_merge_all.py")], env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, "suite passed against an unsafe artifact: it cannot fail")


if __name__ == "__main__":
    unittest.main()
