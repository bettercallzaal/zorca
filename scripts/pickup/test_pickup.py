"""Tests for gate.py and watch.py. All data is synthetic. Run: python -B -m unittest test_pickup"""
import ast
import datetime as dt
import json
import os
import tempfile
import threading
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

    def receipt(self, run_id, written, says=None):
        name = "receipt-ORD-1-%s.json" % run_id
        self.put(name, {"order": "ORD-1", "run_id": run_id, "at": stamp(says or written)})
        os.utime(self.path(name), (written.timestamp(), written.timestamp()))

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

    def test_an_order_that_woke_never_wakes_again(self):
        for _ in range(12):
            self.cycle([row(1)])
            self.cycle([])
        self.cycle([row(2)])
        self.assertEqual(self.cycle([row(1)])[0], gate.SKIP)
        self.assertFalse(self.off())

    def test_becoming_urgent_wakes_once(self):
        self.cycle([row(1)])
        self.assertEqual(self.cycle([row(1, urgent=True)])[0], gate.WAKE)
        for urgent in (False, True, True):
            self.assertEqual(self.cycle([row(1, urgent=urgent)])[0], gate.SKIP)
        self.assertFalse(self.off())

    def test_the_second_new_order_is_picked_up_next(self):
        self.assertEqual(self.cycle([row(1), row(2)])[1]["order"], "ORD-2")
        self.assertEqual(self.cycle([row(1), row(2)])[1]["order"], "ORD-1")
        self.assertEqual(self.cycle([row(1), row(2)])[0], gate.SKIP)
        self.assertFalse(self.off())

    def test_urgent_as_text_is_refused(self):
        for value in ("__NO__", "__YES__", None, 0, 1):
            self.assertEqual(self.cycle([row(1, urgent=value)])[0], gate.ERROR, value)

    def test_approved_list_with_a_byte_order_mark(self):
        with open(self.path("approved.txt"), "w", encoding="utf-8-sig") as fh:
            fh.write("ORD-1\n")
        self.assertEqual(self.cycle([row(1)])[0], gate.WAKE)
        self.assertFalse(self.off())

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
        self.put("wake.json", {"order": "ORD-1", "urgent": False, "at": "a"})
        self.assertIsNone(self.check())
        self.put("wake.json", {"order": "ORD-1", "urgent": False, "at": "b"})
        self.assertEqual(self.check(), "woke with nothing new")
        self.assertEqual(self.cycle([row(1)])[0], gate.ERROR)

    def test_2_wrong_order(self):
        self.put("wake.json", {"order": "ORD-9", "urgent": False})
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
                self.receipt("r%d" % n, self.now)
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


class Reviewed(Base):
    """Holes the Dec 24 review found, or breakages its probes got past the tests."""

    def run_record(self, run_id, deadline, order="ORD-1"):
        self.put("run.json", {"order": order, "run_id": run_id, "deadline": stamp(deadline)})

    def test_a_late_receipt_is_a_failed_run(self):
        for n in (1, 2):
            deadline = self.now
            self.run_record("r%d" % n, deadline)
            self.receipt("r%d" % n, deadline + dt.timedelta(hours=5))
            self.now += dt.timedelta(hours=6)
            why = self.check()
        self.assertIn("no receipt", why)

    def test_a_backdated_receipt_field_does_not_count(self):
        for n in (1, 2):
            deadline = self.now
            self.run_record("r%d" % n, deadline)
            self.receipt("r%d" % n, deadline + dt.timedelta(hours=5), says=deadline)
            self.now += dt.timedelta(hours=6)
            why = self.check()
        self.assertIn("no receipt", why)

    def test_a_receipt_for_another_run_does_not_count(self):
        for n in (1, 2):
            self.run_record("r%d" % n, self.now)
            self.put("receipt-ORD-1-r%d.json" % n, {"order": "ORD-1", "run_id": "other", "at": stamp(self.now)})
            self.now += dt.timedelta(minutes=1)
            why = self.check()
        self.assertIn("no receipt", why)

    def test_a_run_for_an_unapproved_order_turns_it_off(self):
        self.run_record("r1", self.now, order="ORD-9")
        self.assertIn("wrong order", self.check())

    def test_order_fields_that_are_not_text_turn_it_off(self):
        for bad in (["ORD-1"], {"id": 1}, 7):
            self.put("wake.json", {"order": bad, "urgent": False})
            self.assertIn("unreadable", self.check())
            os.remove(self.path("OFF"))
            self.run_record("r1", self.now, order=bad)
            os.remove(self.path("wake.json"))
            self.assertIn("wrong order", self.check())
            os.remove(self.path("OFF"))

    def test_usage_outside_0_to_100_is_unreadable(self):
        for pct in (float("nan"), -5, 101, float("inf")):
            self.assertEqual(self.cycle([row(1)], pct=pct)[1]["blocked_by"], ["usage-unreadable"], pct)

    def test_old_and_future_times_are_refused(self):
        self.put("approved.json", {})
        for read_at, snapshot_code in ((NOW - dt.timedelta(seconds=901), gate.ERROR),
                                       (NOW + dt.timedelta(seconds=1), gate.ERROR)):
            self.put("snap.json", {"read_at": stamp(read_at), "switch": "on", "orders": [row(1)]})
            code, _ = gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                                  self.d, 100.0, NOW)
            self.assertEqual(code, snapshot_code)
        self.put("sign.json", {"at": stamp(NOW), "ok": True})
        self.put("snap.json", {"read_at": stamp(NOW), "switch": "on", "orders": [row(1)]})
        for read_at in (NOW - dt.timedelta(seconds=3601), NOW + dt.timedelta(seconds=1)):
            self.put("usage.json", {"read_at": stamp(read_at), "week_pct": 1})
            _, rec = gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                                 self.d, 100.0, NOW)
            self.assertEqual(rec["blocked_by"], ["usage-unreadable"])

    def test_a_sign_that_is_not_ok_blocks(self):
        for ok in (False, None, "true"):
            self.put("sign.json", {"at": stamp(self.now + dt.timedelta(minutes=5)), "ok": ok})
            self.assertEqual(self.cycle([row(1)], checker=False)[1]["blocked_by"], ["no-fresh-sign"], ok)

    def test_a_missing_state_folder_exits_2(self):
        gone = os.path.join(self.d, "no-such-folder")
        self.assertEqual(gate.main(["--snapshot", "x", "--approved", "x", "--usage", "x", "--state", gone]), 2)
        self.assertEqual(watch.main(["--approved", self.path("approved.txt"), "--state", gone]), 2)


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


class SecondReview(Base):
    """The three problems the second review of 24 Dec found."""

    def ready(self):
        self.put("sign.json", {"at": stamp(NOW), "ok": True})
        self.put("usage.json", {"read_at": stamp(NOW), "week_pct": 1})
        self.put("snap.json", {"read_at": stamp(NOW), "switch": "on", "orders": [row(1)]})

    def decide(self):
        return gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                           self.d, 100.0, NOW)

    def test_two_gates_at_once_never_both_wake(self):
        self.ready()
        for _ in range(25):
            barrier, codes = threading.Barrier(2), []

            def one():
                barrier.wait()
                codes.append(self.decide()[0])

            threads = [threading.Thread(target=one) for _ in range(2)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(codes.count(gate.WAKE), 1, codes)
            os.remove(self.path("gate.json"))

    def test_a_held_lock_exits_2_and_writes_nothing(self):
        self.ready()
        open(self.path("gate.lock"), "w").close()
        self.assertEqual(self.decide()[0], gate.ERROR)
        for name in ("gate.json", "wake.json", "shadow.jsonl"):
            self.assertFalse(os.path.exists(self.path(name)), name)
        self.assertTrue(os.path.exists(self.path("gate.lock")))

    def test_a_broken_snapshot_is_an_error_not_a_quiet_read(self):
        self.ready()
        good = {"read_at": stamp(NOW), "switch": "on", "orders": [row(1)]}
        bad = [{k: v for k, v in good.items() if k != "switch"}]
        bad += [dict(good, orders=o) for o in ({}, "", None, [1], [row(1, id=1)], [row(1, id="1")])]
        for snap in bad:
            self.put("snap.json", snap)
            self.assertEqual(self.decide()[0], gate.ERROR, snap)

    def test_an_old_lock_switches_off_and_is_not_removed(self):
        lock = self.path("gate.lock")
        open(lock, "w").close()
        for age, why in ((60, None), (601, "gate.lock left by a killed run")):
            os.utime(lock, (NOW.timestamp() - age,) * 2)
            self.assertEqual(self.check(), why, age)
        self.assertTrue(self.off())
        self.assertTrue(os.path.exists(lock))

    def test_a_failed_log_line_does_not_lose_the_order(self):
        self.ready()
        os.mkdir(self.path("shadow.jsonl"))
        with self.assertRaises(OSError):
            self.decide()
        self.assertFalse(os.path.exists(self.path("gate.json")))
        self.assertFalse(os.path.exists(self.path("gate.lock")))
        os.rmdir(self.path("shadow.jsonl"))
        self.assertEqual(self.decide()[0], gate.WAKE)


def starts_or_calls_out(source):
    """Every way found in this source to start a program or call out. An allow list, not a block list."""
    modules = {"argparse", "datetime", "json", "os", "re", "shutil", "sys", "gate"}
    members = {"os": {"path", "replace", "remove"}, "shutil": {"disk_usage"}, "sys": {"exit"}}
    names = {"__import__", "__builtins__", "eval", "exec", "compile", "getattr", "globals", "vars", "locals"}
    found = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            found += [a.name for a in n.names if a.name not in modules or (a.asname and a.name in members)]
        elif isinstance(n, ast.ImportFrom) and n.module != "gate":
            found.append("from %s" % n.module)
        elif isinstance(n, ast.Name) and n.id in names:
            found.append(n.id)
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in members:
            if n.attr not in members[n.value.id]:
                found.append("%s.%s" % (n.value.id, n.attr))
    return found


class ShadowOnly(unittest.TestCase):
    def test_nothing_can_start_or_call_out(self):
        for name in ("gate.py", "watch.py"):
            with open(os.path.join(HERE, name), encoding="utf-8") as fh:
                self.assertEqual(starts_or_calls_out(fh.read()), [], name)

    def test_the_guard_catches_program_starts(self):
        for source in ('import os\nos.posix_spawn("x", [], {})', '__import__("subprocess")', 'import subprocess',
                       'from os import system', 'import os as o', 'import os\nos.system("x")',
                       'import shutil\nshutil.rmtree("x")', 'exec("x")'):
            self.assertTrue(starts_or_calls_out(source), source)


if __name__ == "__main__":
    unittest.main()
