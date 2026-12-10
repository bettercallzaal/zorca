import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent))
import doorbell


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
        self.temp = tempfile.TemporaryDirectory(dir=SCRIPT.parent)
        self.home = Path(self.temp.name)
        self.zao = self.home / ".zao"
        self.zao.mkdir()
        self.fixture = self.home / "fixture.json"

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, data=None, args=(), env=None, ring_error=None):
        if data is not None:
            self.fixture.write_text(json.dumps({"results": data}), encoding="utf-8")
            args = (*args, "--fixture", str(self.fixture))
        return self.run_poll(args, env, ring_error)

    def run_poll(self, args, env, ring_error):
        with (
            patch.object(doorbell.Path, "home", return_value=self.home),
            patch.object(doorbell, "utcnow", return_value=NOW),
            patch.dict(os.environ, {"DOORBELL_MAC_CMD": "fake-ring", **(env or {})}, clear=True),
            patch.object(doorbell.subprocess, "run", side_effect=ring_error) as ring,
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
        ):
            code = doorbell.main(args)
        return Mock(returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue(), ring=ring)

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
        result = self.run_script()
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout.strip(), "no token file")

    def test_loose_token_permissions_refused(self):
        path = Mock()
        path.stat.return_value.st_mode = 0o644
        with patch.object(doorbell.os, "name", "posix"):
            with self.assertRaisesRegex(PermissionError, "permissions"):
                doorbell.token_from(path)
        path.read_text.assert_not_called()

    def test_windows_permissions_and_env_format(self):
        path = Mock()
        path.stat.return_value.st_mode = 0o666
        for contents in ("fixture-value", 'OTHER=x\nexport NOTION_TOKEN="fixture-value"\n',
                         "NOTION_TOKEN='fixture-value'"):
            with self.subTest(contents=contents):
                path.read_text.return_value = contents
                with patch.object(doorbell.os, "name", "nt"):
                    self.assertEqual(doorbell.token_from(path), "fixture-value")

    def test_machine_filter_and_json_input(self):
        desktop = row("desktop", "Desktop coordinator")
        result = self.run_script(
            [row(), desktop], ("--machine", "Desktop", "--json-candidates"),
            {"DOORBELL_MACHINE": "Mac", "DOORBELL_DESKTOP_CMD": 'python "C:\\repo path\\ring.py"'},
        )
        result.ring.assert_called_once()
        args, kwargs = result.ring.call_args
        self.assertEqual(args[0][:-1], ["python", r"C:\repo path\ring.py"])
        self.assertEqual(args[0][-1], "New row: Check the door. Run it now.")
        self.assertEqual(json.loads(kwargs["input"]), {
            "id": "desktop", "order_id": "ORD-17", "title": "Check the door",
            "kind": "new", "machine": "Desktop",
        })

    def test_notion_query_includes_machine_and_stale_filter(self):
        response = Mock()
        response.__enter__ = Mock(return_value=Mock(read=lambda: b'{"results": []}'))
        response.__exit__ = Mock(return_value=False)
        with (
            patch.object(doorbell, "token_from", return_value="fixture-value") as token_from,
            patch.object(doorbell.urllib.request, "urlopen", return_value=response) as urlopen,
        ):
            result = self.run_script(env={"DOORBELL_MACHINE": "Desktop",
                                          "DOORBELL_TOKEN_FILE": "fixture.env"})
        self.assertEqual(result.returncode, 0)
        token_from.assert_called_once_with(Path("fixture.env"))
        request = urlopen.call_args.args[0]
        branches = json.loads(request.data)["filter"]["or"]
        for branch in branches:
            self.assertIn({"property": "Agent", "select": {"equals": "Desktop coordinator"}},
                          branch["and"])
        self.assertIn({"timestamp": "last_edited_time", "last_edited_time": {
            "before": (NOW - dt.timedelta(hours=2)).isoformat(),
        }}, branches[-1]["and"])

    def test_stale_claim_can_ring_again_after_two_hours(self):
        stale = row("desktop", "Desktop coordinator", (NOW - dt.timedelta(hours=3)).isoformat())
        stale["properties"]["Status"]["status"]["name"] = "Doing"
        env = {"DOORBELL_MACHINE": "Desktop", "DOORBELL_DESKTOP_CMD": "fake-ring"}
        first = self.run_script([stale], ("--json-candidates",), env)
        self.assertEqual(json.loads(first.ring.call_args.kwargs["input"])["kind"], "stale")
        state_path = self.zao / "doorbell-state.json"
        state = json.loads(state_path.read_text())
        for minutes, should_ring in ((119, False), (120, True)):
            then = (NOW - dt.timedelta(minutes=minutes)).isoformat()
            state["last_ring"]["Desktop"] = then
            state["events"]["desktop:stale"] = then
            state_path.write_text(json.dumps(state))
            self.assertEqual(self.run_script([stale], env=env).ring.called, should_ring)

    def test_failed_ring_leaves_page_retryable_and_continues(self):
        result = self.run_script([row(), row("success")], ring_error=[
            subprocess.CalledProcessError(4, ["fake-ring"]), None,
        ])
        self.assertEqual(result.returncode, 1)
        self.assertIn("ORD-17", result.stderr)
        self.assertEqual(json.loads((self.zao / "doorbell-state.json").read_text())["pages"], ["success"])

    def test_desktop_rings_for_changed_open_row_and_later_answer(self):
        desktop = row("desktop", "Desktop coordinator")
        env = {"DOORBELL_MACHINE": "Desktop", "DOORBELL_DESKTOP_CMD": "fake-ring"}
        state_path = self.zao / "doorbell-state.json"

        def poll():
            result = self.run_script([desktop], ("--json-candidates",), env)
            state = json.loads(state_path.read_text())
            state["last_ring"].clear()
            state_path.write_text(json.dumps(state))
            if result.ring.called:
                return json.loads(result.ring.call_args.kwargs["input"])["kind"]
            return None

        self.assertEqual(poll(), "new")
        self.assertIsNone(poll())
        desktop["last_edited_time"] = (NOW - dt.timedelta(minutes=1)).isoformat()
        self.assertEqual(poll(), "new")
        desktop["properties"]["Zaal's answer"]["rich_text"] = [{"plain_text": "Proceed"}]
        desktop["properties"]["Status"]["status"]["name"] = "Doing"
        self.assertEqual(poll(), "answer")
        desktop["last_edited_time"] = NOW.isoformat()
        self.assertIsNone(poll())


if __name__ == "__main__":
    unittest.main()
