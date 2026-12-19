"""Synthetic tests for local overlap protection and generation fencing."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.environ.get("LEASE_TARGET", os.path.join(HERE, "lease.py"))
SPEC = importlib.util.spec_from_file_location("lease", TARGET)
LEASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LEASE)


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zorca-lease-test-")
        self.lock = os.path.join(self.temp.name, "run.lock")
        self.state = os.path.join(self.temp.name, "run.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_generation_increments_and_old_generation_is_fenced(self):
        cmd = [sys.executable, "-c", "pass"]
        self.assertEqual(LEASE.run_once(self.lock, self.state, 2, cmd), 0)
        with open(self.state, encoding="utf-8") as stream:
            first = json.load(stream)
        self.assertTrue(LEASE.is_current(self.state, 1, first["run_id"]))
        self.assertEqual(LEASE.run_once(self.lock, self.state, 2, cmd), 0)
        with open(self.state, encoding="utf-8") as stream:
            second = json.load(stream)
        self.assertTrue(LEASE.is_current(self.state, 2, second["run_id"]))
        self.assertFalse(LEASE.is_current(self.state, 1, first["run_id"]))

    def test_deleted_state_cannot_revalidate_old_generation_token(self):
        self.assertEqual(LEASE.run_once(self.lock, self.state, 2, [sys.executable, "-c", "pass"]), 0)
        with open(self.state, encoding="utf-8") as stream:
            old = json.load(stream)
        os.unlink(self.state)
        self.assertEqual(LEASE.run_once(self.lock, self.state, 2, [sys.executable, "-c", "pass"]), 0)
        with open(self.state, encoding="utf-8") as stream:
            new = json.load(stream)
        self.assertEqual(old["generation"], new["generation"])
        self.assertNotEqual(old["run_id"], new["run_id"])
        self.assertFalse(LEASE.is_current(self.state, old["generation"], old["run_id"]))

    def test_lock_conflict_skips_command(self):
        marker = os.path.join(self.temp.name, "ran")
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl,sys,time; f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(2)", self.lock])
        try:
            time.sleep(0.1)
            code = LEASE.run_once(self.lock, self.state, 1,
                                  [sys.executable, "-c", "open(sys.argv[1],'w').close()", marker])
            self.assertEqual(code, LEASE.BUSY)
            self.assertFalse(os.path.exists(marker))
            self.assertFalse(os.path.exists(self.state))
        finally:
            holder.terminate()
            holder.wait()

    def test_runner_signal_stops_child_before_releasing_lock(self):
        ready = os.path.join(self.temp.name, "child-ready")
        done = os.path.join(self.temp.name, "child-done")
        runner = subprocess.Popen([sys.executable, TARGET,
                                   "--lock-file", self.lock, "--state-file", self.state,
                                   "--timeout-seconds", "10", "--", sys.executable,
                                   "-c", "import os,sys,time; open(sys.argv[1],'w').write(os.environ['ZORCA_RUN_ID']); time.sleep(1); open(sys.argv[2],'w').close()", ready, done])
        try:
            deadline = time.time() + 2
            while not os.path.exists(ready) and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(os.path.exists(ready), "child did not reach its readiness marker")
            runner.terminate()
            runner.wait()
            self.assertNotEqual(runner.returncode, 0)
            self.assertEqual(LEASE.run_once(self.lock, self.state, 1, [sys.executable, "-c", "pass"]), 0)
            time.sleep(1.1)
            self.assertFalse(os.path.exists(done), "child continued after runner termination")
        finally:
            if runner.poll() is None:
                runner.kill()
                runner.wait()

    def test_timeout_stops_process_group(self):
        code = LEASE.run_once(self.lock, self.state, 0.1,
                              [sys.executable, "-c", "import time; time.sleep(5)"])
        self.assertEqual(code, LEASE.TIMED_OUT)
        with open(self.state, encoding="utf-8") as stream:
            self.assertEqual(json.load(stream)["generation"], 1)

    def test_timeout_kills_descendant_when_group_leader_exits_on_term(self):
        ready = os.path.join(self.temp.name, "descendant-ready")
        alive = os.path.join(self.temp.name, "descendant-survived")
        child = (
            "import signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "open(sys.argv[1],'w').close(); time.sleep(0.25); open(sys.argv[2],'w').close()"
        )
        parent = (
            "import os,subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c',sys.argv[1],"
            "sys.argv[2],sys.argv[3]]); "
            "limit=time.time()+2; "
            "\nwhile not os.path.exists(sys.argv[2]) and time.time()<limit: time.sleep(0.01)"
            "\nopen(sys.argv[4],'w').write(str(p.pid)); time.sleep(5)"
        )
        original = LEASE.terminate_group
        try:
            LEASE.terminate_group = lambda process: original(process, grace_seconds=0.05)
            code = LEASE.run_once(self.lock, self.state, 0.1,
                                  [sys.executable, "-c", parent, child, ready, alive,
                                   os.path.join(self.temp.name, "descendant.pid")])
        finally:
            LEASE.terminate_group = original
        self.assertEqual(code, LEASE.TIMED_OUT)
        time.sleep(0.35)
        self.assertFalse(os.path.exists(alive), "a descendant outlived timeout cleanup")

    def test_exited_runner_child_cannot_leave_background_worker_unleased(self):
        ready = os.path.join(self.temp.name, "worker-ready")
        alive = os.path.join(self.temp.name, "worker-survived")
        child = "import sys,time; open(sys.argv[1],'w').close(); time.sleep(0.25); open(sys.argv[2],'w').close()"
        parent = (
            "import os,subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3]]); "
            "limit=time.time()+2; "
            "\nwhile not os.path.exists(sys.argv[2]) and time.time()<limit: time.sleep(0.01)"
        )
        original = LEASE.terminate_group
        try:
            LEASE.terminate_group = lambda process: original(process, grace_seconds=0.05)
            code = LEASE.run_once(self.lock, self.state, 0.1,
                                  [sys.executable, "-c", parent, child, ready, alive])
        finally:
            LEASE.terminate_group = original
        self.assertEqual(code, LEASE.TIMED_OUT)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(alive), "background worker outlived its lease")

    def test_identical_lock_and_state_paths_are_rejected_before_command(self):
        marker = os.path.join(self.temp.name, "ran")
        with open(self.lock, "w", encoding="utf-8") as stream:
            json.dump({"generation": 0}, stream)
        with self.assertRaises(LEASE.LeaseError):
            LEASE.run_once(self.lock, self.lock, 1,
                           [sys.executable, "-c", "open(sys.argv[1],'w').close()", marker])
        self.assertFalse(os.path.exists(marker))

    def test_corrupt_state_fails_closed_without_starting_command(self):
        marker = os.path.join(self.temp.name, "ran")
        with open(self.state, "w", encoding="utf-8") as stream:
            stream.write("not json")
        with self.assertRaises(LEASE.LeaseError):
            LEASE.run_once(self.lock, self.state, 1,
                           [sys.executable, "-c", "open(sys.argv[1],'w').close()", marker])
        self.assertFalse(os.path.exists(marker))


if __name__ == "__main__":
    unittest.main()
