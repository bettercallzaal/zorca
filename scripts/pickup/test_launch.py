"""Tests for reader.py, usage.py and launch.py. All data is made up, and Orca is a fake script.

Run: python -B -m unittest test_launch
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import gate
import launch
import reader
import usage
import watch
from test_pickup import starts_or_calls_out

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
LINK = "https://app.notion.com/p/" + "0123456789abcdef" * 2

FAKE_ORCA = r'''
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(d, "orca.log"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
def setting(name, default):
    try:
        with open(os.path.join(d, name), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return default
verb = sys.argv[2] if len(sys.argv) > 2 else ""
if verb == "worker-list" and os.path.exists(os.path.join(d, "list.json")):
    print(setting("list.json", ""))  # a whole answer given by the test
elif verb == "worker-list":
    if setting("jobs", "0") == "broken":
        print("not json"); sys.exit(0)
    one = {"liveness": "live", "outcome": "in_progress", "dispatchId": "ctx_aaaaaaaaaaaa"}
    result = {"workers": [one] * int(setting("jobs", "0")), "scope": {"source": setting("scope", "all")}}
    if setting("scope", "all") == "missing":
        del result["scope"]
    print(json.dumps({"ok": True, "result": result}))
elif verb == "worker-start":
    mode = setting("mode", "ok")
    if mode == "ok":
        print(json.dumps({"ok": True, "result": {"dispatchId": "ctx_0123456789ab", "state": "ready"}}))
    elif mode == "fail":
        print(json.dumps({"ok": False, "error": {"failedStage": "agent_readiness"}})); sys.exit(1)
    elif mode == "unknown-flag":  # the real CLI's answer to a flag it does not know, copied in shape
        print(json.dumps({"ok": False, "error": {"code": "invalid_argument",
              "message": "Unknown flag --task-title for command: orchestration worker-start",
              "data": {"validFlags": ["agent", "json", "spec-file", "worktree"], "suggestions": []}}})); sys.exit(1)
    elif mode == "turned-down-after-sending":  # the request reached Orca: it carries a request id
        print(json.dumps({"ok": False, "error": {"code": "invalid_argument", "message": "Missing --task or --spec",
              "data": {"orchestrationRequestId": "cc3302e5-9bbe-4589-a611-81500fe4bdab"}}})); sys.exit(1)
    elif mode == "unclear-with-id":
        print(json.dumps({"ok": True, "result": {"dispatchId": "ctx_0123456789ab", "state": "outcome_unknown"}})); sys.exit(1)
    elif mode == "answer":  # a whole answer given by the test: its exit code, then what to print
        code, _, out = setting("answer", "0\n").partition("\n")
        sys.stdout.write(out); sys.exit(int(code))
    else:
        print("something that is not json")
elif verb == "worker-stop":
    print(json.dumps({"ok": True, "result": {}}))
else:
    sys.exit(3)
'''


def stamp(t):
    return t.strftime(gate.ISO)


def raw_row(n, **kw):
    r = {"Order ID": n, "Status": "Open", "Agent": gate.AGENT, "Machine": None, "Urgent": "__NO__",
         "Created": "2026-01-01 09:00:00Z", "Last edited time": "2026-01-02 10:00:00Z", "url": LINK,
         "read_at": stamp(NOW)}
    r.update(kw)
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name
        self.text("approved.txt", "ORD-7\n")

    def path(self, name):
        return os.path.join(self.d, name)

    def text(self, name, body):
        with open(self.path(name), "w", encoding="utf-8") as fh:
            fh.write(body)

    def put(self, name, data):
        self.text(name, json.dumps(data))

    def get(self, name):
        with open(self.path(name), encoding="utf-8") as fh:
            return json.load(fh)


class Reader(Base):
    def build(self, rows=None, n=None, has_more=False, count_at=None, now=NOW):
        rows = [raw_row(7)] if rows is None else rows
        self.put("rows.json", {"results": rows, "has_more": has_more})
        self.put("count.json", {"results": [{"n": len(rows) if n is None else n, "read_at": count_at or stamp(NOW)}],
                                "has_more": False})
        self.text("SWITCH", "on\n")
        return reader.build(self.path("rows.json"), self.path("count.json"), self.path("approved.txt"),
                            self.path("SWITCH"), now)

    def refused(self, word, **kw):
        with self.assertRaises(reader.Refused) as got:
            self.build(**kw)
        self.assertIn(word, str(got.exception))

    def test_a_good_read_becomes_a_snapshot_the_gate_takes(self):
        snap = self.build()
        self.assertEqual(snap, {"read_at": stamp(NOW), "switch": "on", "orders": [
            {"id": "ORD-7", "status": "Open", "agent": gate.AGENT, "machine": "", "urgent": False,
             "created": "2026-01-01T09:00:00Z", "edited": "2026-01-02T10:00:00Z", "url": LINK}]})
        self.put("snap.json", snap)
        self.put("sign.json", {"at": stamp(NOW), "ok": True})
        self.put("usage.json", {"read_at": stamp(NOW), "week_pct": 1})
        code, _ = gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                              self.d, 100.0, NOW)
        self.assertEqual(code, gate.WAKE)

    def test_missing_column(self):
        for col in reader.COLUMNS:
            row = raw_row(7)
            del row[col]
            self.refused("missing column", rows=[row])

    def test_bad_old_and_future_read_time(self):
        self.refused("unreadable", rows=[raw_row(7, read_at="yesterday")])
        self.refused("unreadable", count_at=None, rows=[raw_row(7, read_at=None)])
        self.refused("too old", now=NOW + dt.timedelta(minutes=16))
        self.refused("future", now=NOW - dt.timedelta(minutes=2))
        self.refused("apart", count_at=stamp(NOW - dt.timedelta(minutes=5)))

    def test_unknown_status(self):
        self.refused("unknown status", rows=[raw_row(7, Status="Parked")])
        self.refused("unknown status", rows=[raw_row(7, Status=None)])

    def test_duplicate_id(self):
        self.refused("duplicate id", rows=[raw_row(7), raw_row(7)])

    def test_a_list_cut_short(self):
        self.refused("cut short", n=2)
        self.refused("cut short", has_more=True)
        self.refused("cut short", has_more=None)
        self.refused("whole number", n="1")

    def test_a_row_that_was_not_asked_for(self):
        self.refused("not on the approved list", rows=[raw_row(8)])

    def test_odd_fields(self):
        self.refused("urgent", rows=[raw_row(7, Urgent="yes")])
        self.refused("link", rows=[raw_row(7, url="https://example.com/x")])
        self.refused("created", rows=[raw_row(7, Created="last week")])
        self.refused("order number", rows=[raw_row(True)])

    def test_switch_is_off_unless_the_file_says_on(self):
        self.build()
        os.remove(self.path("SWITCH"))
        snap = reader.build(self.path("rows.json"), self.path("count.json"), self.path("approved.txt"),
                            self.path("SWITCH"), NOW)
        self.assertEqual(snap["switch"], "off")

    def test_a_refusal_writes_nothing_and_shows_no_row_text(self):
        self.put("rows.json", {"results": [raw_row(7, Status="SECRET TITLE TEXT")], "has_more": False})
        self.put("count.json", {"results": [{"n": 1, "read_at": stamp(NOW)}], "has_more": False})
        with self.assertRaises(reader.Refused) as got:
            reader.build(self.path("rows.json"), self.path("count.json"), self.path("approved.txt"),
                         self.path("SWITCH"), NOW)
        self.assertNotIn("SECRET", str(got.exception))
        code = reader.main(["--rows", self.path("rows.json"), "--count", self.path("count.json"), "--approved",
                            self.path("approved.txt"), "--switch-file", self.path("SWITCH"), "--out",
                            self.path("snap.json")])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.path("snap.json")))

    def test_the_queries_ask_for_no_title_or_row_text(self):
        self.text("approved.txt", "ORD-7\nORD-12\n")
        rows, count = reader.queries(gate.read_approved(self.path("approved.txt")))
        self.assertEqual(rows["data"]["params"], [7, 12])
        self.assertEqual(count["data"]["params"], [7, 12])
        for word in ('"Order"', '"Details"', '"Result"', '"Ask"', "*  "):
            self.assertNotIn(word, rows["data"]["query"])
        self.assertIn("COUNT(*)", count["data"]["query"])

    def test_reader_cannot_start_or_call_out(self):
        with open(os.path.join(HERE, "reader.py"), encoding="utf-8") as fh:
            self.assertEqual(starts_or_calls_out(fh.read()), [])


class Usage(Base):
    def rec(self, name, at, pct, **kw):
        self.put(name, dict({"at": at.timestamp(), "seven_day": pct, "session_id": "s", "cwd": "PRIVATE"}, **kw))

    def test_highest_number_from_the_last_hour(self):
        self.rec("a.json", NOW - dt.timedelta(minutes=5), 40)
        self.rec("b.json", NOW - dt.timedelta(minutes=50), 61)
        self.rec("c.json", NOW - dt.timedelta(hours=3), 99)
        self.rec("d.json", NOW, None)
        self.assertEqual(usage.from_records(self.d, NOW), (61, stamp(NOW - dt.timedelta(minutes=50))))

    def test_nothing_fresh_writes_nothing(self):
        self.rec("c.json", NOW - dt.timedelta(hours=3), 9)
        os.mkdir(self.path("out"))
        out = os.path.join(self.d, "out", "usage.json")
        self.assertEqual(usage.main(["--out", out, "--dir", self.d]), 2)
        self.assertFalse(os.path.exists(out))

    def test_written_file_holds_no_session_or_folder(self):
        self.rec("a.json", dt.datetime.now(dt.timezone.utc), 12)
        os.mkdir(self.path("out"))
        out = os.path.join(self.d, "out", "usage.json")
        self.assertEqual(usage.main(["--out", out, "--dir", self.d]), 0)
        with open(out, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertEqual(sorted(got), ["read_at", "source", "week_pct"])
        self.assertEqual(got["week_pct"], 12)

    def test_hand_number_fresh_is_taken_old_is_refused(self):
        self.put("hand.json", {"read_at": stamp(NOW), "week_pct": 30})
        self.assertEqual(usage.from_hand(self.path("hand.json"), NOW), (30, stamp(NOW)))
        self.assertIsNone(usage.from_hand(self.path("hand.json"), NOW + dt.timedelta(hours=2)))
        self.put("hand.json", {"read_at": "today", "week_pct": 30})
        self.assertIsNone(usage.from_hand(self.path("hand.json"), NOW))
        self.put("hand.json", {"read_at": stamp(NOW), "week_pct": 130})
        self.assertIsNone(usage.from_hand(self.path("hand.json"), NOW))

    def test_usage_opens_no_program_and_no_network(self):
        with open(os.path.join(HERE, "usage.py"), encoding="utf-8") as fh:
            self.assertLessEqual(set(starts_or_calls_out(fh.read())), {"os.listdir", "os.environ"})


class LauncherBase(Base):
    def setUp(self):
        super().setUp()
        self.text("fake_orca.py", FAKE_ORCA)
        self.orca = [sys.executable, self.path("fake_orca.py")]
        self.put("snap.json", {"read_at": stamp(NOW), "switch": "on", "orders": [
            {"id": "ORD-7", "status": "Open", "agent": gate.AGENT, "machine": "", "urgent": False,
             "created": "2026-01-01T09:00:00Z", "edited": "2026-01-02T10:00:00Z", "url": LINK}]})
        self.put("usage.json", {"read_at": stamp(NOW), "week_pct": 10})
        self.put("sign.json", {"at": stamp(NOW), "ok": True})
        self.put("wake.json", {"at": stamp(NOW), "order": "ORD-7", "urgent": False})

    def go(self, now=NOW, free=lambda d: 100.0, **kw):
        kw.setdefault("order", "ORD-7")
        kw.setdefault("test_start", True)
        return launch.launch(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"), self.d,
                             now, orca=self.orca, free=free, **kw)

    def calls(self, verb="worker-start"):
        try:
            with open(self.path("orca.log"), encoding="utf-8") as fh:
                return [a for a in map(json.loads, fh) if a[1] == verb]
        except OSError:
            return []

    def refused(self, word, **kw):
        code, rec = self.go(**kw)
        self.assertEqual(code, launch.REFUSED, rec)
        self.assertTrue(any(word in w for w in rec["why"]), rec)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.path("run.json")))


class Launcher(LauncherBase):
    def test_default_is_a_dry_run_that_starts_and_writes_nothing(self):
        before = sorted(os.listdir(self.d))
        code, rec = self.go(test_start=False, order=None)
        self.assertEqual((code, rec["result"]), (launch.OK, "dry-run"))
        self.assertEqual(rec["command"][len(self.orca):len(self.orca) + 3], ["orchestration", "worker-start", "--environment"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(sorted(set(os.listdir(self.d)) - {"orca.log"}), before)

    def test_command_line_default_is_a_dry_run(self):
        code = launch.main(["--snapshot", self.path("snap.json"), "--approved", self.path("approved.txt"), "--usage",
                            self.path("usage.json"), "--state", self.d, "--orca"] + self.orca)
        self.assertIn(code, (launch.OK, launch.REFUSED))  # refused on a PC with under 15 GB free
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.path("run.json")))
        self.assertEqual(launch.main(["--snapshot", "x", "--approved", "x", "--usage", "x", "--state", self.d,
                                      "--test-start"]), launch.ERROR)

    def test_a_test_start_records_first_then_starts_once(self):
        seen = {}

        def before_start():
            seen["run"] = self.get("run.json")
            seen["started"] = self.get("started.json")
            seen["calls"] = self.calls()

        code, rec = self.go(before_start=before_start)
        self.assertEqual((code, rec["result"], rec["dispatch"]), (launch.OK, "started", "ctx_0123456789ab"))
        self.assertEqual(seen["run"]["state"], "starting")
        self.assertIn("ORD-7", seen["started"]["orders"])
        self.assertEqual(seen["calls"], [])
        self.assertEqual(len(self.calls()), 1)
        run = self.get("run.json")
        self.assertEqual((run["state"], run["dispatch"]), ("started", "ctx_0123456789ab"))
        self.assertEqual(gate.parse(run["deadline"]) - NOW, dt.timedelta(hours=1))
        # watch.py accepts the record: an approved order, a plain run id, a readable deadline
        self.assertIsNone(watch.check(self.path("approved.txt"), self.d, NOW))

    def test_order_text_never_reaches_the_command_and_the_brief_forbids(self):
        snap = self.get("snap.json")
        snap["orders"][0]["title"] = "ROW TEXT; rm -rf"
        self.put("snap.json", snap)
        code, rec = self.go()
        self.assertEqual(code, launch.OK)
        argv = self.calls()[0]
        self.assertNotIn("ROW TEXT", json.dumps(argv))
        self.assertNotIn(LINK, json.dumps(argv))
        with open(argv[argv.index("--spec-file") + 1], encoding="utf-8") as fh:
            brief = fh.read()
        self.assertIn(LINK, brief)
        self.assertNotIn("ROW TEXT", brief)
        for word in ("merge", "publish", "post", "send", "delete", "restart", "setting", "money", "key"):
            self.assertIn(word, brief)

    def brief(self):
        code, rec = self.go(test_start=False)
        self.assertEqual(code, launch.OK)
        return rec["brief"]

    def test_the_brief_forbids_what_the_manifest_blocks(self):
        # review blocker 2: package.install, one order only, approved_list.write and self.modify.live
        forbidden = self.brief().split("You must NOT do any of these")[1].split("If the order needs one of those")[0]
        for line in ("- install any package or program\n",
                     "- start or message any other agent or worker\n",
                     "- change the pickup scripts, the approved list or the state folder (except the receipt)\n"):
            self.assertIn(line, forbidden)
        with open(launch.MANIFEST, encoding="utf-8") as fh:
            manifest = fh.read()
        for blocked in ("package.install", "approved_list.write", "self.modify.live"):
            self.assertIn(blocked, manifest)

    def test_the_brief_checks_the_page_before_anything_else(self):
        # review blocker 3: an edited or old snapshot can point at another page, or at an order since taken
        brief = self.brief()
        first = "Before anything else, check that the page's Order ID is ORD-7 and its Status is\nOpen. If not, write the receipt and stop."
        self.assertIn(first, brief)
        self.assertLess(brief.index(first), brief.index("Read the order yourself"))
        self.assertLess(brief.index(LINK), brief.index(first))

    def test_crash_between_record_and_start(self):
        def crash():
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.go(before_start=crash)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.get("run.json")["state"], "starting")
        self.assertFalse(os.path.exists(self.path("launch.lock")))
        code, rec = self.go(now=NOW + dt.timedelta(minutes=10))
        self.assertEqual(code, launch.REFUSED)
        self.assertIn("run-in-flight", rec["why"])
        self.assertIn("this order was already started once", rec["why"])
        # even after the run record is put away, the order never starts again
        os.replace(self.path("run.json"), self.path("run-ORD-7-x.json"))
        code, rec = self.go(now=NOW + dt.timedelta(minutes=10))
        self.assertEqual(code, launch.REFUSED)
        self.assertEqual(self.calls(), [])

    def test_two_launchers_at_once_start_one(self):
        barrier, codes = threading.Barrier(2), []

        def one():
            barrier.wait()
            codes.append(self.go()[0])

        threads = [threading.Thread(target=one) for _ in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(codes.count(launch.OK), 1, codes)
        self.assertEqual(len(self.calls()), 1)

    def test_a_held_lock_exits_2(self):
        open(self.path("launch.lock"), "w").close()
        code, rec = self.go()
        self.assertEqual(code, launch.ERROR)
        self.assertEqual(self.calls(), [])

    def test_off(self):
        self.text("OFF", "by hand\n")
        self.refused("off")

    def test_bad_snapshot(self):
        self.text("snap.json", "{not json")
        self.refused("snapshot unreadable or stale")
        self.put("snap.json", {"read_at": stamp(NOW - dt.timedelta(hours=1)), "switch": "on", "orders": []})
        self.refused("snapshot unreadable or stale")
        self.put("snap.json", {"read_at": stamp(NOW), "switch": "off", "orders": []})
        self.refused("switch not on")
        self.put("snap.json", {"read_at": stamp(NOW), "switch": "on", "orders": []})
        self.refused("not in the snapshot")

    def test_not_approved(self):
        self.text("approved.txt", "ORD-8\n")
        self.refused("not approved")
        self.text("approved.txt", "ORD-7\nORD-8\n")
        self.refused("exactly one order")
        self.text("approved.txt", "ORD-7; rm\n")
        code, rec = self.go()
        self.assertEqual(code, launch.ERROR)
        self.assertEqual(self.calls(), [])

    def test_over_the_usage_limit(self):
        self.put("usage.json", {"read_at": stamp(NOW), "week_pct": 95})
        self.refused("usage-limit")
        self.put("usage.json", {"read_at": stamp(NOW - dt.timedelta(hours=2)), "week_pct": 5})
        self.refused("usage-unreadable")

    def test_order_already_doing(self):
        snap = self.get("snap.json")
        snap["orders"][0]["status"] = "Doing"
        self.put("snap.json", snap)
        self.refused("no longer Open")

    def test_the_gate_did_not_say_wake_for_it(self):
        os.remove(self.path("wake.json"))
        self.refused("has not said wake")
        self.put("wake.json", {"at": stamp(NOW), "order": "ORD-9", "urgent": False})
        self.refused("not for this order")
        self.put("wake.json", {"at": stamp(NOW - dt.timedelta(hours=1)), "order": "ORD-7", "urgent": False})
        self.refused("old or unreadable")

    def test_free_space_on_c_and_d(self):
        self.refused("15 GB", free=lambda d: 100.0 if d.startswith("C") else 14.0)
        self.refused("15 GB", free=lambda d: None)
        self.refused("disk-low", free=lambda d: 20.0)  # the gate's own 25 GB floor on C

    def test_three_job_limit(self):
        self.text("jobs", "3")
        self.refused("job limit")
        self.text("jobs", "broken")
        self.refused("job count unreadable")
        self.text("jobs", "2")
        self.assertEqual(self.go()[0], launch.OK)

    def test_a_job_list_that_is_not_for_every_run_is_refused(self):
        # review blocker 1: from a terminal with a Run bound, worker-list counts that Run only
        for scope in ("bound", "flag", "missing", ""):
            with self.subTest(scope):
                self.text("scope", scope)
                self.refused("job count unreadable, or not for every Run")
        self.text("scope", "all")
        self.assertEqual(self.go()[0], launch.OK)

    def test_a_real_start_from_the_command_line_needs_a_named_worktree(self):
        base = ["--snapshot", self.path("snap.json"), "--approved", self.path("approved.txt"), "--usage",
                self.path("usage.json"), "--state", self.d, "--test-start", "--order", "ORD-7"]
        for extra in ([], ["--worktree", "current"], ["--worktree", "active"]):
            self.assertEqual(launch.main(base + extra + ["--orca"] + self.orca), launch.ERROR)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.path("started.json")))

    def test_no_fresh_sign(self):
        self.put("sign.json", {"at": stamp(NOW), "ok": False})
        self.refused("no-fresh-sign")

    def test_an_unclear_answer_is_never_retried_and_switches_off(self):
        for mode in ("fail", "garbage"):
            with self.subTest(mode):
                for name in ("run.json", "started.json", "OFF", "orca.log"):
                    if os.path.exists(self.path(name)):
                        os.remove(self.path(name))
                self.text("mode", mode)
                code, rec = self.go()
                self.assertEqual((code, rec["result"]), (launch.ERROR, "unknown"))
                self.assertEqual(self.get("run.json")["state"], "unknown")
                self.assertTrue(os.path.exists(self.path("OFF")))
                self.assertTrue(os.path.exists(self.path("NOTICE.txt")))
                self.text("mode", "ok")
                self.assertEqual(self.go(now=NOW + dt.timedelta(minutes=10))[0], launch.REFUSED)
                os.remove(self.path("OFF"))
                os.replace(self.path("run.json"), self.path("run-old.json"))
                code, rec = self.go(now=NOW + dt.timedelta(minutes=10))
                self.assertIn("this order was already started once", rec["why"])
                self.assertEqual(len(self.calls()), 1)

    def second_order(self, at):
        """ORD-7 was started at `at`; ORD-8 is now the one approved order the gate woke."""
        self.put("started.json", {"orders": {"ORD-7": {
            "order": "ORD-7", "run_id": "r1", "at": stamp(at), "dispatch": "ctx_0123456789ab",
            "deadline": stamp(at + dt.timedelta(hours=1))}}})
        self.text("approved.txt", "ORD-8\n")
        snap = self.get("snap.json")
        snap["orders"][0]["id"] = "ORD-8"
        self.put("snap.json", snap)
        self.put("wake.json", {"at": stamp(NOW), "order": "ORD-8", "urgent": False})

    def test_cooldown_from_the_manifest(self):
        self.second_order(NOW - dt.timedelta(seconds=200))
        self.put("receipt-ORD-7-r1.json", {})
        self.refused("cooldown", order="ORD-8")
        self.second_order(NOW - dt.timedelta(seconds=301))
        self.assertEqual(self.go(order="ORD-8")[0], launch.OK)

    def test_time_limit_blocks_and_stop_is_printed_unless_asked(self):
        self.second_order(NOW - dt.timedelta(hours=2))
        code, rec = self.go(order="ORD-8")
        self.assertEqual(code, launch.REFUSED)
        self.assertEqual(rec["overdue"][0]["stop_command"][-4:], ["worker-stop", "--dispatch", "ctx_0123456789ab", "--json"])
        self.assertEqual(self.calls("worker-stop"), [])
        code, rec = self.go(order="ORD-8", stop_late=True)
        self.assertEqual((code, rec["overdue"]), (launch.REFUSED, [{"order": "ORD-7", "stopped": True}]))
        self.assertEqual(len(self.calls("worker-stop")), 1)
        self.assertEqual(self.go(order="ORD-8")[0], launch.OK)
        self.assertEqual(len(self.calls()), 1)

    def test_after_an_unclear_start_the_time_limit_still_has_a_stop(self):
        # review blocker 4: the unclear answer writes OFF, and the overdue check came after the OFF check
        self.text("mode", "unclear-with-id")
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "unknown"))
        self.assertTrue(os.path.exists(self.path("OFF")))
        self.assertEqual(self.get("started.json")["orders"]["ORD-7"]["dispatch"], "ctx_0123456789ab")
        later = NOW + dt.timedelta(hours=2)
        code, rec = self.go(now=later)
        self.assertEqual(code, launch.REFUSED)
        self.assertEqual(rec["overdue"][0]["stop_command"][-4:], ["worker-stop", "--dispatch", "ctx_0123456789ab", "--json"])
        self.assertEqual(self.calls("worker-stop"), [])
        code, rec = self.go(now=later, stop_late=True)
        self.assertEqual((code, rec["overdue"]), (launch.REFUSED, [{"order": "ORD-7", "stopped": True}]))
        self.assertEqual(len(self.calls("worker-stop")), 1)
        # the stop turns nothing back on, and the overdue check itself never starts anything
        code, rec = self.go(now=later)
        self.assertEqual((code, rec["why"]), (launch.REFUSED, ["off"]))
        self.assertEqual(len(self.calls()), 1)

    def test_an_unclear_start_with_no_id_says_a_person_must_look(self):
        self.text("mode", "garbage")
        self.go()
        self.assertTrue(os.path.exists(self.path("OFF")))
        code, rec = self.go(now=NOW + dt.timedelta(hours=2), stop_late=True)
        self.assertEqual(code, launch.REFUSED)
        self.assertIn("a person must look", rec["overdue"][0]["stop"])
        self.assertEqual(self.calls("worker-stop"), [])
        self.assertEqual(len(self.calls()), 1)

    def test_a_receipt_on_file_means_not_overdue(self):
        self.second_order(NOW - dt.timedelta(hours=2))
        self.put("receipt-ORD-7-r1.json", {"order": "ORD-7"})
        self.assertEqual(self.go(order="ORD-8")[0], launch.OK)

    def test_odd_orca_or_order_arguments_are_refused(self):
        self.assertEqual(self.go(order="ORD-7 && x")[0], launch.ERROR)
        self.assertEqual(self.go(agent="claude & x")[0], launch.ERROR)
        self.assertEqual(self.calls(), [])

    def test_limits_come_from_the_manifest(self):
        self.assertEqual(launch.limits(), (300, 3600))


class WakeAgain(LauncherBase):
    """A refusal before any start leaves the order able to wake later. A start, or a possible one, never repeats."""

    def setUp(self):
        super().setUp()
        for name in ("sign.json", "wake.json"):
            os.remove(self.path(name))
        self.t = NOW - dt.timedelta(minutes=5)

    def cycle(self, launch_it=True, **kw):
        """Five minutes on: the checker, the gate, then the launcher. Returns (checker, gate code, launcher)."""
        self.t += dt.timedelta(minutes=5)
        off = watch.check(self.path("approved.txt"), self.d, self.t)
        snap = self.get("snap.json")
        snap["read_at"] = stamp(self.t)
        self.put("snap.json", snap)
        self.put("usage.json", {"read_at": stamp(self.t), "week_pct": 10})
        code, _ = gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"),
                              self.d, 100.0, self.t)
        return off, code, self.go(now=self.t, **kw) if launch_it else None

    def test_a_refusal_before_any_start_lets_the_order_wake_and_start_later(self):
        self.text("jobs", "3")
        off, code, (launched, rec) = self.cycle()
        self.assertEqual((off, code, launched), (None, gate.WAKE, launch.REFUSED))
        self.assertTrue(rec["wake_listed_as_refused"])
        self.assertFalse(os.path.exists(self.path("started.json")))
        off, code, (launched, rec) = self.cycle()  # still full: woken again, refused again
        self.assertEqual((off, code, launched), (None, gate.WAKE, launch.REFUSED))
        self.text("jobs", "0")
        off, code, (launched, rec) = self.cycle()
        self.assertEqual((off, code, launched, rec["result"]), (None, gate.WAKE, launch.OK, "started"))
        # started once: it never wakes and never starts again, and the checker stays content
        for _ in range(4):
            off, code, (launched, rec) = self.cycle()
            self.assertEqual((off, code, launched), (None, gate.SKIP, launch.REFUSED))
            self.assertIn("this order was already started once", rec["why"])
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(os.path.exists(self.path("OFF")))

    def test_a_refused_dry_run_also_lets_the_order_wake_later(self):
        self.text("jobs", "3")
        self.assertEqual(self.cycle(test_start=False)[2][0], launch.REFUSED)
        self.text("jobs", "0")
        off, code, (launched, rec) = self.cycle(test_start=False)
        self.assertEqual((off, code, launched, rec["result"]), (None, gate.WAKE, launch.OK, "dry-run"))
        self.assertEqual(self.calls(), [])

    def test_each_refusal_allows_one_more_wake_and_no_more(self):
        self.text("jobs", "3")
        self.assertEqual(self.cycle()[1], gate.WAKE)
        self.assertEqual(self.cycle(launch_it=False)[1], gate.WAKE)  # this wake is never refused
        for _ in range(5):
            self.assertEqual(self.cycle(launch_it=False)[:2], (None, gate.SKIP))

    def test_with_no_refusal_an_order_wakes_once(self):
        self.assertEqual(self.cycle(launch_it=False)[1], gate.WAKE)
        for _ in range(5):
            self.assertEqual(self.cycle(launch_it=False)[:2], (None, gate.SKIP))

    def started_then_cleared(self, mode=None, crash=False):
        """One start that did happen, or might have. Then a person clears OFF and the run record."""
        if mode:
            self.text("mode", mode)
        self.t += dt.timedelta(minutes=5)
        watch.check(self.path("approved.txt"), self.d, self.t)
        self.put("snap.json", dict(self.get("snap.json"), read_at=stamp(self.t)))
        self.put("usage.json", {"read_at": stamp(self.t), "week_pct": 10})
        gate.decide(self.path("snap.json"), self.path("approved.txt"), self.path("usage.json"), self.d, 100.0, self.t)

        def stop():
            raise KeyboardInterrupt

        if crash:
            with self.assertRaises(KeyboardInterrupt):
                self.go(now=self.t, before_start=stop)
        else:
            self.go(now=self.t)
        self.text("mode", "ok")
        for name in ("OFF", "run.json"):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        # the worst case: the wake is on the refused list as well
        self.put("refused.json", {"orders": {"ORD-7": [self.get("wake.json")["at"]]}})

    def test_an_order_that_started_or_might_have_never_wakes_or_starts_again(self):
        for name, kw in (("started", {}), ("unclear answer", {"mode": "garbage"}),
                         ("unclear with an id", {"mode": "unclear-with-id"}), ("failed answer", {"mode": "fail"}),
                         ("killed before the call", {"crash": True})):
            with self.subTest(name):
                for old in os.listdir(self.d):
                    if old not in ("approved.txt", "fake_orca.py", "snap.json", "usage.json"):
                        os.remove(self.path(old))
                self.started_then_cleared(**kw)
                before = len(self.calls())
                self.assertIn("ORD-7", self.get("started.json")["orders"])
                for _ in range(3):
                    off, code, (launched, rec) = self.cycle()
                    self.assertEqual((off, code, launched), (None, gate.SKIP, launch.REFUSED), rec)
                    self.assertIn("this order was already started once", rec["why"])
                self.assertEqual(len(self.calls()), before)

    def test_unreadable_lists_leave_the_order_quiet(self):
        self.text("jobs", "3")
        self.assertEqual(self.cycle()[1], gate.WAKE)
        good = self.get("refused.json")
        for name, body in (("refused.json", "{not json"), ("refused.json", '{"orders": []}'),
                           ("refused.json", '{"orders": {"ORD-7": "all"}}'), ("started.json", "{not json"),
                           ("started.json", '{"orders": []}'), ("gate.json", '{"woke": {"ORD-7": false}}')):
            with self.subTest(name + body):
                self.put("refused.json", good)
                if os.path.exists(self.path("started.json")):
                    os.remove(self.path("started.json"))
                self.put("gate.json", {"woke": {"ORD-7": False}, "woke_at": {"ORD-7": good["orders"]["ORD-7"][0]}})
                self.text(name, body)
                self.assertEqual(self.cycle(launch_it=False)[:2], (None, gate.SKIP))

    def test_the_checker_still_turns_off_a_wake_after_a_start(self):
        self.started_then_cleared()
        first = self.get("wake.json")
        self.assertIsNone(watch.check(self.path("approved.txt"), self.d, self.t))
        # a gate that forgot: it wakes the started order again, with the old wake on the refused list
        self.t += dt.timedelta(minutes=5)
        self.put("wake.json", dict(first, at=stamp(self.t)))
        self.assertEqual(watch.check(self.path("approved.txt"), self.d, self.t), "woke with nothing new")

    def test_the_checker_still_turns_off_a_second_wake_with_no_refusal(self):
        self.assertEqual(self.cycle(launch_it=False)[1], gate.WAKE)
        self.assertIsNone(watch.check(self.path("approved.txt"), self.d, self.t))
        self.put("wake.json", dict(self.get("wake.json"), at=stamp(self.t + dt.timedelta(minutes=5))))
        self.assertEqual(watch.check(self.path("approved.txt"), self.d, self.t), "woke with nothing new")


class ReviewFixes(LauncherBase):
    """One test for each point of the review of head 6d1885d. Each fails on that head."""

    def edit_snapshot(self, **kw):
        snap = self.get("snap.json")
        snap["orders"][0].update(kw)
        self.put("snap.json", snap)

    def fail_writes_after_the_answer(self, times):
        """launch.write_json raises `times` times, counted from the moment Orca has answered."""
        left = [times]

        def write(path, data):
            if self.calls() and left[0] > 0:
                left[0] -= 1
                raise PermissionError("in use")
            gate.write_json(path, data)
        for name, value in (("write_json", write), ("WRITE_WAIT_S", 0)):
            patch = mock.patch.object(launch, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    # point 2
    def test_the_reader_keeps_the_rows_last_edited_time(self):
        self.put("rows.json", {"results": [raw_row(7)], "has_more": False})
        self.put("count.json", {"results": [{"n": 1, "read_at": stamp(NOW)}], "has_more": False})
        self.text("SWITCH", "on")
        args = (self.path("rows.json"), self.path("count.json"), self.path("approved.txt"), self.path("SWITCH"), NOW)
        self.assertEqual(reader.build(*args)["orders"][0]["edited"], "2026-01-02T10:00:00Z")
        self.assertIn('"Last edited time"', reader.queries({"ORD-7"})[0]["data"]["query"])
        for bad in ("yesterday", None):
            self.put("rows.json", {"results": [raw_row(7, **{"Last edited time": bad})], "has_more": False})
            with self.assertRaises(reader.Refused):
                reader.build(*args)

    def test_an_order_edited_after_it_was_approved_is_refused(self):
        saved = os.path.getmtime(self.path("approved.txt"))
        for edited, word in ((saved + 30, "edited after"), (saved - 30, "edited after"), (None, "unreadable")):
            with self.subTest(edited=edited):
                when = stamp(dt.datetime.fromtimestamp(edited, dt.timezone.utc)) if edited else "last week"
                self.edit_snapshot(edited=when)
                self.refused(word)
                self.assertEqual(self.go(test_start=False)[0], launch.REFUSED)  # a dry run says so too
        snap = self.get("snap.json")
        del snap["orders"][0]["edited"]
        self.put("snap.json", snap)
        self.refused("unreadable")
        # Saved again after the edit: the person has read the row as it now stands.
        self.edit_snapshot(edited=stamp(dt.datetime.fromtimestamp(saved - 3600, dt.timezone.utc)))
        self.assertEqual(self.go()[1]["result"], "started")

    def test_the_readme_says_the_limits_are_only_words(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            text = " ".join(fh.read().split())
        self.assertIn("The limits on the worker are only words in its brief", text)
        self.assertIn("must be solved before anything schedules", text)

    # point 3
    def test_orcas_own_unknown_flag_error_is_a_refusal_and_the_order_can_start_later(self):
        self.text("mode", "unknown-flag")
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "error"), rec)
        self.assertIn("unknown flag --task-title", rec["why"][0])
        self.assertTrue(rec["wake_listed_as_refused"])
        self.assertEqual(self.get("started.json"), {"orders": {}})
        for name in ("run.json", "OFF", "NOTICE.txt"):
            self.assertFalse(os.path.exists(self.path(name)), name)
        self.text("mode", "ok")
        self.assertEqual(self.go()[1]["result"], "started")
        self.assertEqual(len(self.calls()), 2)

    def test_an_error_from_a_request_orca_received_is_still_unknown(self):
        self.text("mode", "turned-down-after-sending")
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "unknown"))
        self.assertEqual(self.get("started.json")["orders"]["ORD-7"]["state"], "unknown")
        self.assertTrue(os.path.exists(self.path("OFF")))

    def test_only_the_exact_unknown_flag_answer_counts_as_a_refusal(self):
        good = {"ok": False, "error": {"code": "invalid_argument", "data": {"validFlags": []},
                "message": "Unknown flag --x for command: orchestration worker-start"}}
        self.assertEqual(launch.usage_refusal(1, good), "--x")
        self.assertIsNone(launch.usage_refusal(0, good))
        self.assertIsNone(launch.usage_refusal(None, good))
        for change in ({"ok": True}, {"dispatchId": "ctx_0123456789ab"}, {"error": "Unknown flag --x"},
                       {"error": dict(good["error"], code="internal")},
                       {"error": dict(good["error"], data={"validFlags": [], "orchestrationRequestId": "r"})},
                       {"error": dict(good["error"], data={})},
                       {"error": dict(good["error"], message="Unknown flag --x for command: orchestration send")}):
            self.assertIsNone(launch.usage_refusal(1, dict(good, **change)), change)

    # point 4
    def test_a_write_that_fails_after_orca_answered_does_not_lose_the_dispatch_id(self):
        self.fail_writes_after_the_answer(10 ** 6)
        code, rec = self.go()
        self.assertEqual((code, rec["result"], rec["dispatch"]), (launch.ERROR, "unrecorded", "ctx_0123456789ab"))
        self.assertTrue(os.path.exists(self.path("OFF")))
        for name in ("launch.jsonl", "NOTICE.txt"):
            with open(self.path(name), encoding="utf-8") as fh:
                self.assertIn("ctx_0123456789ab", fh.read(), name)
        self.assertNotIn("dispatch", self.get("started.json")["orders"]["ORD-7"])
        mock.patch.stopall()
        # The record has no id, the log does: the overdue stop still finds the worker.
        code, rec = self.go(now=NOW + dt.timedelta(hours=2), stop_late=True)
        self.assertEqual(rec["overdue"], [{"order": "ORD-7", "stopped": True}])
        self.assertIn("ctx_0123456789ab", self.calls("worker-stop")[0])
        self.assertEqual(self.get("started.json")["orders"]["ORD-7"]["dispatch"], "ctx_0123456789ab")
        self.assertEqual(len(self.calls()), 1)

    def test_a_write_that_fails_at_first_is_tried_again(self):
        self.fail_writes_after_the_answer(3)
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.OK, "started"))
        for name in ("run.json", "started.json"):
            self.assertIn("ctx_0123456789ab", json.dumps(self.get(name)), name)
        self.assertFalse(os.path.exists(self.path("OFF")))

    # point 5
    def test_a_brief_that_cannot_be_written_records_nothing(self):
        spec = self.path("brief-ORD-7-%s.md" % NOW.strftime("%Y%m%dT%H%M%SZ"))
        os.mkdir(spec)  # a folder in the way: the brief cannot be written
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "error"), rec)
        self.assertIn("brief", rec["why"][0])
        self.assertTrue(rec["wake_listed_as_refused"])
        for name in ("started.json", "run.json", "OFF"):
            self.assertFalse(os.path.exists(self.path(name)), name)
        self.assertEqual(self.calls(), [])
        os.rmdir(spec)
        self.assertEqual(self.go()[1]["result"], "started")

    # point 6
    def test_the_checker_turns_off_for_a_launch_lock_left_behind(self):
        open(self.path("launch.lock"), "x").close()
        for age, off in ((800, None), (1000, "launch.lock left by a killed run")):
            os.utime(self.path("launch.lock"), (NOW.timestamp() - age,) * 2)
            self.assertEqual(watch.check(self.path("approved.txt"), self.d, NOW), off)
        with open(self.path("OFF"), encoding="utf-8") as fh:
            self.assertIn("launch.lock", fh.read())
        self.assertEqual(self.go()[0], launch.ERROR)  # the lock itself still keeps every launcher out

    # point 7
    def test_what_is_said_about_a_dry_run_is_true(self):
        before = sorted(os.listdir(self.d) + ["orca.log"])  # orca.log is the fake Orca's own
        self.assertEqual(self.go(test_start=False)[1]["result"], "dry-run")
        self.assertEqual(sorted(os.listdir(self.d)), before)  # one that passes records nothing
        self.put("usage.json", {"read_at": stamp(NOW), "week_pct": 99})
        code = launch.main(["--snapshot", self.path("snap.json"), "--approved", self.path("approved.txt"),
                            "--usage", self.path("usage.json"), "--state", self.d, "--orca"] + self.orca)
        self.assertEqual(code, launch.REFUSED)  # one that is refused does write
        self.assertEqual(sorted(set(os.listdir(self.d)) - set(before)), ["launch.jsonl", "refused.json"])
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        with open(os.path.join(HERE, "launch.py"), encoding="utf-8") as fh:
            source = fh.read()
        for text in (readme, source):
            self.assertNotIn("starts nothing and writes nothing", " ".join(text.split()))
            self.assertNotIn("nothing was written", text)
            self.assertIn("refused.json", text)
        self.assertIn("launch.lock", launch.__doc__)

    # point 8
    def test_a_person_can_clear_an_overdue_start_that_has_no_dispatch_id(self):
        self.text("mode", "garbage")
        self.go()
        late = NOW + dt.timedelta(hours=2)
        self.assertEqual(self.go(mark_stopped="ORD-7")[1]["result"], "not-marked")  # not overdue yet
        self.assertEqual(self.go(now=late, mark_stopped="ORD-9")[1]["result"], "not-marked")
        code, rec = self.go(now=late, stop_late=True)
        self.assertIn("--mark-stopped ORD-7", rec["overdue"][0]["stop"])
        code, rec = self.go(now=late, mark_stopped="ORD-7")
        self.assertEqual((code, rec["result"]), (launch.OK, "marked-stopped"))
        got = self.get("started.json")["orders"]["ORD-7"]
        self.assertEqual((got["stopped"], got["stopped_by"]), (stamp(late), "hand"))
        with open(self.path("NOTICE.txt"), encoding="utf-8") as fh:
            self.assertIn("marked stopped by hand", fh.read())
        self.assertEqual(self.go(now=late)[1]["why"], ["off"])  # no longer overdue; OFF is still a person's to remove
        self.assertEqual(self.go(now=late, mark_stopped="ORD-7")[1]["result"], "not-marked")
        self.assertEqual((len(self.calls()), self.calls("worker-stop")), (1, []))
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            self.assertIn("--mark-stopped ORD-N", fh.read())

    # point 9
    def test_a_number_that_is_not_a_whole_percent_is_refused(self):
        for bad in (0.42, 12.5, -1, 101, True, "40"):
            with self.subTest(bad=bad):
                self.put("rec.json", {"at": NOW.timestamp(), "seven_day": bad})
                self.assertIsNone(usage.from_records(self.d, NOW))
                self.put("hand.json", {"read_at": stamp(NOW), "week_pct": bad})
                self.assertIsNone(usage.from_hand(self.path("hand.json"), NOW))
                self.put("usage.json", {"read_at": stamp(NOW), "week_pct": bad})
                self.refused("usage-unreadable")
        os.remove(self.path("hand.json"))
        self.put("rec.json", {"at": NOW.timestamp(), "seven_day": 42.0})
        self.assertEqual(usage.from_records(self.d, NOW)[0], 42.0)


class RoundTwo(LauncherBase):
    """The recheck of head 8b77d59. Each test here fails on that head."""

    def listed(self, workers, **result):
        self.put("list.json", {"ok": True, "result": dict({"workers": workers, "scope": {"source": "all"}}, **result)})

    def sample(self):
        with open(os.path.join(HERE, "fixtures", "worker-list.sample.json"), encoding="utf-8") as fh:
            return json.load(fh)

    # blocker 1
    def test_workers_the_launcher_cannot_judge_stop_the_start(self):
        live = self.sample()["result"]["workers"][0]
        for name, workers in (
                ("no liveness or outcome", [{"status": "running"}] * 5),
                ("one odd worker among good ones", [live, {"status": "running"}]),
                ("a live worker with no outcome", [{k: v for k, v in live.items() if k != "outcome"}]),
                ("liveness is not text", [dict(live, liveness=True)]),
                ("outcome is not text", [dict(live, outcome=None)]),
                ("empty liveness", [dict(live, liveness="")]),
                ("a worker that is not an object", ["ctx_0123456789ab"]),
                ("workers is not a list", {"a": live})):
            with self.subTest(name):
                self.listed(workers)
                self.refused("job count unreadable")

    def test_every_worker_not_clearly_finished_counts(self):
        live = self.sample()["result"]["workers"][0]
        for name, workers in (
                ("liveness unknown", [dict(live, liveness="unknown")] * 5),
                ("three with an outcome this file does not know", [dict(live, outcome="paused")] * 3),
                ("gone but still in progress", [dict(live, liveness="exited")] * 3),
                ("two live and one unknown", [live, live, dict(live, liveness="starting", outcome="none")])):
            with self.subTest(name):
                self.listed(workers)
                self.refused("job limit")

    def test_the_real_list_shape_is_counted(self):
        sample = self.sample()
        workers = sample["result"]["workers"]
        self.assertEqual([w["liveness"] for w in workers], ["live", "live", "exited", "exited"])
        self.assertNotIn("outcome", workers[2])
        self.put("list.json", sample)
        self.assertEqual(launch.live_jobs(self.orca, launch.run_orca), 2)
        self.listed(workers + workers[:1])
        self.refused("job limit: 3 live")
        self.listed(workers[2:] * 5)  # finished workers only: none counts
        self.assertEqual(self.go()[0], launch.OK)

    # blocker 2
    def answered(self, code, out):
        for name in ("run.json", "started.json", "OFF", "NOTICE.txt", "launch.jsonl", "orca.log"):
            if os.path.exists(self.path(name)):
                os.remove(self.path(name))
        self.text("mode", "answer")
        self.text("answer", "%d\n%s" % (code, out))
        code, rec = self.go()
        with open(self.path("launch.jsonl"), encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh]
        with open(self.path("NOTICE.txt"), encoding="utf-8") as fh:
            return code, rec, lines[-1], fh.read()

    def test_a_job_number_in_a_shape_not_known_is_kept(self):
        for name, out in (
                ("under another key", {"ok": True, "result": {"dispatch": {"id": "ctx_0123456789ab"}}}),
                ("upper case", {"ok": True, "result": {"dispatchId": "CTX_0123456789AB"}}),
                ("another prefix", {"ok": True, "result": {"dispatchId": "dsp_0123456789ab"}}),
                ("a uuid", {"ok": True, "result": {"dispatchId": "0b9f6c1e-7a0d-4d0e-9d55-3c2a1b0f9e8d"}})):
            with self.subTest(name):
                number = json.dumps(out).split('"')[-2]
                code, rec, line, said = self.answered(0, json.dumps(out))
                self.assertEqual((code, rec["result"]), (launch.ERROR, "unknown"), rec)
                self.assertEqual((line["result"], line["state"], line["exit"]), ("orca-answered", "unknown", 0))
                self.assertIn(number, line["answer"])
                self.assertIn(number, said)
                self.assertIn(number, rec["orca_answer"])
                self.assertEqual(len(said.splitlines()), 1)
                self.assertTrue(os.path.exists(self.path("OFF")))

    def test_what_orca_printed_is_kept_when_it_is_not_json_or_fails(self):
        code, rec, line, said = self.answered(1, "started ctx_0123456789ab, then lost the connection")
        self.assertEqual((code, rec["result"], line["exit"]), (launch.ERROR, "unknown", 1))
        for kept in (line["answer"], said, rec["orca_answer"]):
            self.assertIn("started ctx_0123456789ab, then lost", kept)

    def test_a_clear_yes_keeps_no_raw_answer(self):
        code, rec = self.go()
        self.assertEqual(rec["result"], "started")
        self.assertNotIn("orca_answer", rec)
        with open(self.path("launch.jsonl"), encoding="utf-8") as fh:
            self.assertNotIn("answer", json.loads(fh.read().splitlines()[-1]))
        self.assertFalse(os.path.exists(self.path("NOTICE.txt")))

    def test_the_kept_answer_is_capped_and_masked(self):
        home = os.path.expanduser("~")
        out = {"ok": True, "result": {
            "id": "JOB-77", "specFile": self.path("brief-ORD-7.md"), "home": os.path.join(home, "Some Folder", "x"),
            "workspace": "00000000-0000-4000-8000-000000000000::X:/made up/checkout here",
            "unix": "/home/someone/private notes/a.txt", "share": "\\\\server\\share name\\file",
            "link": "https://example.invalid/p/secret-page?x=1", "mail": "someone@example.invalid",
            "text": "caf\u00e9 \u2014 line one\nline two\ttabbed", "pad": "z" * 5000}}
        code, rec, line, said = self.answered(0, json.dumps(out, ensure_ascii=False))
        self.assertEqual(rec["result"], "unknown")
        for kept in (line["answer"], rec["orca_answer"], said.split("cut and masked: ", 1)[1].rstrip("\n")):
            self.assertLessEqual(len(kept), launch.ANSWER_CAP + len(" (cut)"))
            self.assertTrue(kept.endswith(" (cut)"))
            self.assertIn("JOB-77", kept)
            self.assertTrue(all(" " <= c <= "~" for c in kept), kept)
            for private in (self.d, self.d.replace("\\", "/"), self.d.replace("\\", "\\\\"), home, "Some Folder",
                            "brief-ORD-7", "made up", "checkout here", "someone", "private notes", "share name",
                            "secret-page", "example.invalid", "caf\u00e9"):
                self.assertNotIn(private.lower(), kept.lower(), private)
            self.assertIn("<path>", kept)
            self.assertIn("<link>", kept)
            self.assertIn("<mail>", kept)
        self.assertEqual(len(said.splitlines()), 1)
        # with no raw text, the parsed answer is kept the same way
        self.assertEqual(launch.kept_answer(None, {"error": "TimeoutExpired"}), '{"error": "TimeoutExpired"}')
        self.assertEqual(launch.kept_answer(None, object()), "")

    # smaller: launch.py:208
    def test_a_request_id_anywhere_in_the_answer_means_orca_received_it(self):
        err = {"code": "invalid_argument", "data": {"validFlags": []},
               "message": "Unknown flag --x for command: orchestration worker-start"}
        self.assertEqual(launch.usage_refusal(1, {"ok": False, "error": err}), "--x")
        for name, answer in (
                ("at the top level", {"ok": False, "error": err, "orchestrationRequestId": "r"}),
                ("directly in error", {"ok": False, "error": dict(err, orchestrationRequestId="r")}),
                ("deeper", {"ok": False, "error": err, "meta": [{"orchestrationRequestId": "r"}]})):
            with self.subTest(name):
                self.assertIsNone(launch.usage_refusal(1, answer))
        self.text("mode", "answer")
        self.text("answer", "1\n" + json.dumps({"ok": False, "error": err, "orchestrationRequestId": "r"}))
        code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "unknown"), rec)
        self.assertEqual(self.get("started.json")["orders"]["ORD-7"]["state"], "unknown")

    # smaller: launch.py:504
    def test_a_run_record_that_cannot_be_written_leaves_the_order_off_the_started_list(self):
        def write(path, data):
            if os.path.basename(path) == "run.json":
                raise PermissionError("in use")
            gate.write_json(path, data)
        with mock.patch.object(launch, "write_json", write):
            code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "error"), rec)
        self.assertIn("run.json could not be written; nothing was started", rec["why"])
        self.assertTrue(rec["wake_listed_as_refused"])
        self.assertEqual(self.get("started.json"), {"orders": {}})
        self.assertEqual(self.calls(), [])
        for name in ("run.json", "OFF"):
            self.assertFalse(os.path.exists(self.path(name)), name)
        self.assertEqual(self.go()[1]["result"], "started")
        self.assertEqual(len(self.calls()), 1)

    def test_a_started_list_that_cannot_be_written_is_a_plain_error(self):
        def write(path, data):
            raise PermissionError("in use")
        with mock.patch.object(launch, "write_json", write):
            code, rec = self.go()
        self.assertEqual((code, rec["result"]), (launch.ERROR, "error"), rec)
        self.assertEqual(rec["why"], ["started.json could not be written"])
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.path("started.json")))

    # smaller: README.md:30-31 and 53-54
    def test_the_readme_matches_the_reader_and_the_usage_number(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as fh:
            words = " ".join(fh.read().split())
        self.assertIn("created time, last edited time and link", words)
        self.assertIn("that record is passed over", words)
        self.put("a.json", {"at": NOW.timestamp(), "seven_day": 0.97})
        self.put("b.json", {"at": NOW.timestamp(), "seven_day": 3})
        self.assertEqual(usage.from_records(self.d, NOW)[0], 3)


if __name__ == "__main__":
    unittest.main()
