import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("doorbell.py")
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def row(page_id="page-1", machine="Orca orchestrator", created=None):
    created = created or (NOW - dt.timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
    return {
        "id": page_id,
        "created_time": created,
        "last_edited_time": created,
        "properties": {
            "Order ID": {"unique_id": {"prefix": "ORD-", "number": 17}},
            "Order": {"title": [{"plain_text": "Check the door"}]},
            "Status": {"status": {"name": "Open"}},
            "Agent": {"select": {"name": machine}},
            "Created": {"date": {"start": created}},
            "Zaal's answer": {"rich_text": []},
        },
    }


class DoorbellTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.zao = self.home / ".zao"
        self.zao.mkdir()
        self.fixture = self.home / "fixture.json"

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, data=None):
        if data is not None:
            self.fixture.write_text(json.dumps({"results": data}), encoding="utf-8")
        env = dict(os.environ, HOME=str(self.home), DOORBELL_MAC_CMD="/usr/bin/true")
        env.pop("DOORBELL_DESKTOP_CMD", None)
        args = [sys.executable, str(SCRIPT)]
        if data is not None:
            args += ["--fixture", str(self.fixture)]
        return subprocess.run(args, env=env, capture_output=True, text=True)

    def test_new_open_row_rings_once_and_never_again(self):
        first = self.run_script([row()])
        self.assertEqual(first.returncode, 0)
        self.assertEqual(len(first.stdout.splitlines()), 1)
        self.assertIn("Mac ORD-17 Check the door", first.stdout)
        second = self.run_script([row()])
        self.assertEqual(second.stdout, "")
        self.assertEqual(len(json.loads((self.zao / "doorbell-state.json").read_text())["pages"]), 1)

    def test_rate_limit_per_machine(self):
        self.run_script([row()])
        second_row = row("page-2", "Orca orchestrator")
        result = self.run_script([second_row])
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(json.loads((self.zao / "doorbell-state.json").read_text())["pages"]), 1)

    def test_no_rows_has_no_output_or_state_side_effect(self):
        result = self.run_script([])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.zao / "doorbell-state.json").exists())

    def test_missing_token_exits_three(self):
        env = dict(os.environ, HOME=str(self.home))
        result = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout.strip(), "no token file")

    def test_loose_token_permissions_refused(self):
        token = self.zao / "notion-token"
        token.write_text("not-a-real-secret", encoding="utf-8")
        token.chmod(0o644)
        env = dict(os.environ, HOME=str(self.home))
        result = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("permissions", result.stderr)
        self.assertNotIn("not-a-real-secret", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
