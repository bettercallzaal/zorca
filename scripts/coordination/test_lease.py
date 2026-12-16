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
        self.assertTrue(LEASE.is_current(self.state, 1))
        self.assertEqual(LEASE.run_once(self.lock, self.state, 2, cmd), 0)
        self.assertTrue(LEASE.is_current(self.state, 2))
        self.assertFalse(LEASE.is_current(self.state, 1))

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

    def test_child_holds_lock_if_runner_is_interrupted(self):
        runner = subprocess.Popen([sys.executable, TARGET,
                                   "--lock-file", self.lock, "--state-file", self.state,
                                   "--timeout-seconds", "10", "--", sys.executable,
                                   "-c", "import time; time.sleep(1.2)"])
        try:
            deadline = time.time() + 2
            while not os.path.exists(self.state) and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(os.path.exists(self.state))
            runner.terminate()
            runner.wait()
            code = LEASE.run_once(self.lock, self.state, 1, [sys.executable, "-c", "pass"])
            self.assertEqual(code, LEASE.BUSY)
            time.sleep(1.3)
            self.assertEqual(LEASE.run_once(self.lock, self.state, 1, [sys.executable, "-c", "pass"]), 0)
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
