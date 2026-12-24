"""Tests for gate.py and watch.py. All data is synthetic. Run: python -B -m unittest test_pickup"""
import ast
import datetime as dt
import json
import os
import tempfile
import unittest

import gate
import watch

NOW = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
HERE = os.path.dirname(os.path.abspath(__file__))


def stamp(t):
    return t.strftime(gate.ISO)


def row(n, **kw):
    r = {"id": "ORD-%d" % n, "status": "Open", "agent": gate.AGENT, "machine": "Desktop",
         "urgent": False, "created": "2026-01-01T0%d:00:00Z" % (n % 10)}
    r.update(kw)
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name
        self.now = NOW
        self.approved("ORD-1", "ORD-2", "ORD-3")

    def path(self, name):
        return os.path.join(self.d, name)

    def put(self, name, data):
        with open(self.path(name), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def approved(self, *ids):
        with open(self.path("approved.txt"), "w", encoding="utf-8") as fh:
            fh.write("# Zaal's list\n" + "\n".join(ids) + "\n")

    def cycle(self, orders, switch="on", pct=10, free=100.0, checker=True):
        """One watch then gate, five minutes after the last one."""
        self.now += dt.timedelta(minutes=5)
        if checker:
            watch.check(self.path("approved.txt"), self.d, self.now)
        self.put("snap.json", {"read_at": stamp(self.now), "switch": switch, "orders": orders})
        self.put("usage.json", {"read_at": stamp(self.now), "week_pct": pct})
        return gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                           self.d, free, self.now)

    def check(self):
        return watch.check(self.path("approved.txt"), self.d, self.now)

    def off(self):
        return os.path.exists(self.path("OFF"))


class Picking(Base):
    def test_wakes_once_then_stays_quiet(self):
        code, rec = self.cycle([row(1)])
        self.assertEqual((code, rec["order"]), (gate.WAKE, "ORD-1"))
        for _ in range(30):
            self.assertEqual(self.cycle([row(1)])[0], gate.SKIP)
        self.assertFalse(self.off())

    def test_urgent_first_then_newest(self):
        self.assertEqual(self.cycle([row(1), row(2)])[1]["order"], "ORD-2")
        self.assertEqual(self.cycle([row(1, urgent=True), row(2)])[1]["order"], "ORD-1")

    def test_only_approved_open_desktop_rows(self):
        orders = [row(9), row(1, status="Blocked"), row(2, agent="Orca orchestrator"), row(3, machine="Mac")]
        code, rec = self.cycle(orders)
        self.assertEqual((code, rec["why"]), (gate.SKIP, "no eligible order"))

    def test_a_judged_wake_is_not_judged_again(self):
        self.cycle([row(1)])
        self.assertIsNone(self.check())
        self.approved("ORD-2")
        self.assertIsNone(self.check())

    def test_state_seen_before_is_still_a_change(self):
        for orders in ([row(1)], [row(2)], [row(3)], [row(2)]):
            self.assertEqual(self.cycle(orders)[0], gate.WAKE)

    def test_same_order_does_not_wake_again_next_day(self):
        self.cycle([row(1)])
        self.now += dt.timedelta(hours=25)
        self.assertEqual(self.cycle([row(1)])[0], gate.SKIP)


class OffSwitch(Base):
    def test_off_file_stops_everything(self):
        open(self.path("OFF"), "w").close()
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)

    def test_switch_from_the_snapshot(self):
        for value in ("off", None, "ON", ""):
            self.assertEqual(self.cycle([row(1)], switch=value)[0], gate.SKIP)


class SixFailures(Base):
    """Each of the six causes, made on purpose. None may end in a start."""

    def test_1_woke_for_nothing(self):
        self.put("wake.json", {"order": "ORD-1", "fingerprint": "aa", "previous": "aa"})
        self.assertEqual(self.check(), "woke with nothing new")
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)

    def test_2_wrong_order(self):
        self.put("wake.json", {"order": "ORD-9", "fingerprint": "bb", "previous": "aa"})
        self.assertIn("wrong order", self.check())
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)

    def test_3_two_runs_with_no_receipt(self):
        for n in (1, 2):
            self.put("run.json", {"order": "ORD-1", "run_id": "r%d" % n, "deadline": stamp(self.now)})
            self.now += dt.timedelta(minutes=1)
            why = self.check()
        self.assertIn("no receipt", why)
        self.assertEqual(self.cycle([row(2)])[0], gate.ERROR)

    def test_3_a_receipt_resets_the_count(self):
        for n, has_receipt in enumerate((False, True, False)):
            self.put("run.json", {"order": "ORD-1", "run_id": "r%d" % n, "deadline": stamp(self.now)})
            if has_receipt:
                self.put("receipt-ORD-1-r%d.json" % n, {"order": "ORD-1", "run_id": "r%d" % n})
            self.now += dt.timedelta(minutes=1)
            self.assertIsNone(self.check())

    def test_4_usage_at_95_or_unreadable(self):
        for pct in (95, 99, None, "90", True):
            code, rec = self.cycle([row(1)], pct=pct)
            self.assertEqual(code, gate.SKIP, pct)
            self.assertTrue({"usage-limit", "usage-unreadable"} & set(rec["blocked_by"]))

    def test_5_disk_under_25_gb_or_unreadable(self):
        for free in (24.9, 16.0, None):
            code, rec = self.cycle([row(1)], free=free)
            self.assertEqual((code, rec["blocked_by"]), (gate.SKIP, ["disk-low"]))

    def test_6_checker_stopped(self):
        code, rec = self.cycle([row(1)], checker=False)
        self.assertEqual((code, rec["blocked_by"]), (gate.SKIP, ["no-fresh-sign"]))
        self.cycle([row(1, status="Done")])
        self.now += dt.timedelta(minutes=30)
        self.assertEqual(self.cycle([row(2)], checker=False)[1]["blocked_by"], ["no-fresh-sign"])

    def test_blocked_order_is_picked_up_after_the_block_clears(self):
        self.cycle([row(1)], free=1.0)
        self.assertEqual(self.cycle([row(1)])[0], gate.WAKE)


class OneAtATime(Base):
    def test_no_start_while_a_run_is_in_flight(self):
        self.put("run.json", {"order": "ORD-1", "run_id": "r1", "deadline": stamp(NOW + dt.timedelta(hours=1))})
        code, rec = self.cycle([row(2)])
        self.assertEqual((code, rec["blocked_by"]), (gate.SKIP, ["run-in-flight"]))

    def test_checker_never_signs_again_once_off(self):
        open(self.path("OFF"), "w").close()
        self.assertEqual(self.check(), "already off")
        self.assertFalse(os.path.exists(self.path("sign.json")))


class Unreadable(Base):
    def test_bad_inputs_never_wake(self):
        self.put("usage.json", {})
        code, _ = gate.decide(self.path("missing.json"), self.path("approved.txt"), self.path("usage.json"),
                              self.d, 100.0, NOW)
        self.assertEqual(code, gate.ERROR)
        self.assertEqual(self.cycle([{"id": "ORD-1"}])[0], gate.ERROR)
        self.put("gate.json", [])
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)
        self.approved("not an order")
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)
        self.assertTrue(self.off())


class ShadowOnly(unittest.TestCase):
    def test_nothing_can_start_or_call_out(self):
        allowed = {"argparse", "datetime", "hashlib", "json", "os", "re", "shutil", "sys", "gate"}
        for name in ("gate.py", "watch.py"):
            with open(os.path.join(HERE, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertLessEqual(mods, allowed, name)
            calls = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertFalse(calls & {"system", "popen", "startfile", "spawnl", "spawnv", "execv", "remove", "unlink", "rmtree"}, name)


if __name__ == "__main__":
    unittest.main()
