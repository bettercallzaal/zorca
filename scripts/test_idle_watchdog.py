import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("idle-watchdog.py")
spec = importlib.util.spec_from_file_location("idle_watchdog", SCRIPT)
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)

# 15:00 UTC on 11 Dec 2026 is 10:00 in New York, inside the 05:00-22:00 window.
NOW = dt.datetime(2026, 12, 11, 15, 0, tzinfo=dt.timezone.utc)


def iso(minutes_ago):
    return (NOW - dt.timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


def row(order_id, agent, status="Open", created=90, edited=90, claimed=None, urgent="false"):
    return {"order_id": order_id, "order": "title " + order_id, "agent": agent, "status": status,
            "urgent": urgent, "created": iso(created), "last_edited": iso(edited),
            "claimed_at": iso(claimed) if claimed is not None else None}


class EvaluateTests(unittest.TestCase):
    def test_pages_when_old_open_rows_and_no_claim(self):
        rows = [row("ORD-1", "Desktop coordinator"), row("ORD-2", "Desktop coordinator", created=45)]
        pages, _ = wd.evaluate(rows, NOW, {})
        self.assertEqual([p["machine"] for p in pages], ["Desktop"])
        self.assertIn("2 Open row(s)", pages[0]["message"])
        self.assertIn("Oldest ORD-1", pages[0]["message"])

    def test_red_control_young_row_does_not_page(self):
        pages, _ = wd.evaluate([row("ORD-1", "Orca orchestrator", created=10, edited=10)], NOW, {})
        self.assertEqual(pages, [])

    def test_red_control_recent_claimed_at_does_not_page(self):
        rows = [row("ORD-1", "Orca orchestrator"), row("ORD-2", "Orca orchestrator", status="Doing", claimed=20)]
        pages, _ = wd.evaluate(rows, NOW, {})
        self.assertEqual(pages, [])

    def test_recent_edit_of_active_row_counts_as_claim_without_claimed_at(self):
        rows = [row("ORD-1", "Desktop coordinator"),
                row("ORD-2", "Desktop coordinator", status="Needs check", edited=15)]
        pages, _ = wd.evaluate(rows, NOW, {})
        self.assertEqual(pages, [])

    def test_old_claim_does_not_count(self):
        rows = [row("ORD-1", "Orca orchestrator"),
                row("ORD-2", "Orca orchestrator", status="Needs check", edited=120, claimed=120)]
        pages, _ = wd.evaluate(rows, NOW, {})
        self.assertEqual(len(pages), 1)

    def test_page_at_most_once_per_hour_per_machine(self):
        rows = [row("ORD-1", "Orca orchestrator")]
        again, _ = wd.evaluate(rows, NOW, {"Mac": iso(30)})
        self.assertEqual(again, [])
        later, _ = wd.evaluate(rows, NOW, {"Mac": iso(61)})
        self.assertEqual(len(later), 1)

    def test_machines_are_independent(self):
        rows = [row("ORD-1", "Orca orchestrator"), row("ORD-2", "Desktop coordinator")]
        pages, _ = wd.evaluate(rows, NOW, {"Mac": iso(10)})
        self.assertEqual([p["machine"] for p in pages], ["Desktop"])

    def test_quiet_hours(self):
        night = dt.datetime(2026, 12, 11, 8, 0, tzinfo=dt.timezone.utc)  # 03:00 New York
        rows = [row("ORD-1", "Orca orchestrator", created=500, edited=500)]
        pages, notes = wd.evaluate(rows, night, {})
        self.assertEqual(pages, [])
        self.assertIn("outside", notes[0])
        late = dt.datetime(2026, 12, 12, 3, 0, tzinfo=dt.timezone.utc)  # 22:00 New York, edge excluded
        self.assertEqual(wd.evaluate(rows, late, {})[0], [])

    def test_cause_urgent_vs_nonurgent(self):
        urgent, _ = wd.evaluate([row("ORD-1", "Orca orchestrator", urgent="true")], NOW, {})
        self.assertIn("urgent check is not claiming", urgent[0]["message"])
        plain, _ = wd.evaluate([row("ORD-1", "Orca orchestrator", edited=10)], NOW, {})
        self.assertIn("hourly full tick", plain[0]["message"])

    def test_other_agents_are_ignored(self):
        pages, _ = wd.evaluate([row("ORD-1", "Griller")], NOW, {})
        self.assertEqual(pages, [])


class CliTests(unittest.TestCase):
    def run_cli(self, rows, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "rows.json"
            fixture.write_text(json.dumps(rows))
            return subprocess.run([sys.executable, str(SCRIPT), "--fixture", str(fixture),
                                   "--now", NOW.isoformat(), "--state", str(Path(tmp) / "s.json"),
                                   *extra], capture_output=True, text=True)

    def test_dry_run_prints_page_and_sends_nothing(self):
        result = self.run_cli([row("ORD-1", "Orca orchestrator")], ["--dry-run"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("PAGE IDLE Mac", result.stdout)

    def test_no_token_never_reports_clean(self):
        # Without a fixture and with HOME pointing at an empty dir, the run must fail loudly.
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                                    env={"HOME": tmp, "PATH": "/usr/bin:/bin"})
        self.assertEqual(result.returncode, 3)
        self.assertNotIn("no Open row", result.stdout)


if __name__ == "__main__":
    unittest.main()
