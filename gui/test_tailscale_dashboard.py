#!/usr/bin/env python3
"""Offline unit tests for gui/tailscale-dashboard.py.

Supports `--against FILE` for red-control verification.
Run: python3 gui/test_tailscale_dashboard.py [--against FILE]
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "tailscale-dashboard.py")


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("tailscale_dashboard_ut", path)
    spec = importlib.util.spec_from_loader("tailscale_dashboard_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


td = None


class FakeRunner:
    def __init__(self, mac_terms=None, desk_fail=False):
        self.mac_terms = mac_terms or []
        self.desk_fail = desk_fail

    def __call__(self, args, env=None, timeout=12):
        cmd = " ".join(args)
        is_desk = bool(env and env.get("ORCA_ENVIRONMENT") == "desktop")
        if "tailscale" in args[0]:
            return 0, "100.81.77.87\n", ""
        if "terminal" in args and "list" in args:
            if is_desk and self.desk_fail:
                return 1, "", "desktop unreachable"
            terms = [] if is_desk else self.mac_terms
            return 0, json.dumps({"result": {"terminals": terms}}), ""
        if "automations" in args and "list" in args:
            autos = [{"name": "Mac hourly tick", "enabled": True, "reuseSession": True,
                      "precheck": {"command": "pane-reset --threshold 18"}, "rrule": "27 * * * *"}]
            return 0, json.dumps({"result": {"automations": autos}}), ""
        if args[0] == "df":
            return 0, "Filesystem 1024-blocks Used Available Capacity\n/dev/disk3 482344960 440000000 42344960 91%\n", ""
        return 1, "", f"unhandled: {cmd}"


class TailscaleDashboardTests(unittest.TestCase):
    def test_detect_tailscale_ip(self):
        self.assertEqual(td.detect_tailscale_ip(FakeRunner()), "100.81.77.87")

    def test_parse_claude_and_codex_panes(self):
        p = td.parse_pane({
            "handle": "term_1",
            "title": "Mac orchestrator hourly tick ORD-1901",
            "preview": "Working on ORD-2074\n[WORKING] Mac tick ctx 19% week 4%\nauto mode on",
        })
        self.assertEqual(p["state"], "WORKING")
        self.assertEqual(p["ctx"], 19)
        self.assertEqual(p["week"], 4)
        self.assertIn("ORD-2074", p["snippet"])

        c = td.parse_pane({"handle": "term_2", "title": "grader", "preview": "› Ask Codex to do anything"})
        self.assertEqual(c["state"], "CODEX")
        self.assertIsNone(c["ctx"])

    def test_snapshot_alerts_and_safe_html_escaping(self):
        runner = FakeRunner(
            mac_terms=[{
                "handle": "term_1",
                "title": "Tick <script>alert(1)</script>",
                "preview": "[WAITING FOR YOU] Mac ctx 19% week 4% cache COLD: 120k",
            }],
            desk_fail=True,
        )
        cache = td.StateCache(enable_gh=False, run=runner)
        snap = cache.snapshot(sync_gh=False, now=datetime.datetime(2026, 12, 10, 14, 52, 0))
        self.assertTrue(snap["mac"]["reachable"])
        self.assertFalse(snap["desktop"]["reachable"])
        self.assertEqual(snap["week_pct"], 4)
        self.assertEqual(snap["countdown"]["singapore_days"], 14)
        # Alerts should flag Desktop offline and pane >= 18% ctx
        alert_texts = " ".join(a["text"] for a in snap["alerts"])
        self.assertIn("Desktop", alert_texts)
        self.assertIn("18%", alert_texts)

        page = td.render_html(snap, ts_ip="100.81.77.87")
        self.assertIn("ZAO Fleet Command", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("Offline / unreachable", page)

    def test_desktop_host_lists_local_as_desktop_and_reaches_mac_by_env(self):
        seen = []

        def runner(args, env=None, timeout=12):
            target = (env or {}).get("ORCA_ENVIRONMENT")
            if "terminal" in args and "list" in args:
                seen.append(target)
                if target == "mac":
                    return 1, "", "mac offline"
                terms = [{"handle": "term_9", "title": "Desktop seat", "preview": "[WORKING] seat ctx 12% week 30%"}]
                return 0, json.dumps({"result": {"terminals": terms}}), ""
            if "automations" in args:
                return 0, json.dumps({"result": {"automations": []}}), ""
            if args[0] == "df":
                return 0, "Filesystem 1024-blocks Used Available Capacity\nC: 100 50 50 50%\n", ""
            return 1, "", "unhandled"

        cache = td.StateCache(enable_gh=False, run=runner, local="desktop")
        snap = cache.snapshot(sync_gh=False, now=datetime.datetime(2026, 12, 13, 16, 0, 0))
        self.assertIn("mac", seen)
        self.assertNotIn("desktop", seen)
        self.assertFalse(snap["mac"]["reachable"])
        self.assertTrue(snap["desktop"]["reachable"])
        self.assertEqual(snap["desktop"]["panes"][0]["title"], "Desktop seat")
        with self.assertRaises(ValueError):
            td.StateCache(enable_gh=False, run=runner, local="laptop")

    def test_desktop_readings_are_not_reported_as_the_macs(self):
        def runner(args, env=None, timeout=12):
            if "terminal" in args and "list" in args:
                if (env or {}).get("ORCA_ENVIRONMENT") == "mac":
                    return 1, "", "mac offline"
                return 0, json.dumps({"result": {"terminals": []}}), ""
            if "automations" in args:
                return 0, json.dumps({"result": {"automations": []}}), ""
            if args[0] == "df":
                return 0, ("Filesystem 1024-blocks Used Available Capacity\n"
                           "C: 482344960 462422016 19922944 96%\n"), ""
            return 1, "", "unhandled"

        def texts(snap):
            return [a["text"] for a in snap["alerts"]]

        when = datetime.datetime(2026, 12, 23, 12, 0, 0)
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            with mock.patch.dict(os.environ, env):
                cache = td.StateCache(enable_gh=False, run=runner, local="desktop")
                snap = cache.snapshot(sync_gh=False, now=when)
                self.assertEqual(snap["local"], "desktop")
                self.assertIn("Desktop SSD low: 19G free", texts(snap))
                self.assertIn("Mac Orca unreachable", texts(snap))
                self.assertFalse([t for t in texts(snap) if "Mac SSD" in t or "ZOE" in t])

                # A status file that is present still raises the ZOE alert.
                os.makedirs(os.path.join(home, ".zao"))
                with open(os.path.join(home, ".zao", "status.json"), "w", encoding="utf-8") as fh:
                    fh.write('{"zoe": "down"}')
                snap = cache.snapshot(sync_gh=False, now=when)
                self.assertIn("ZOE VPS status: down", texts(snap))

        page = td.render_html(snap)
        self.assertNotIn(">Mac SSD Free<", page)
        self.assertNotIn(">Mac load ", page)
        self.assertIn("${localName} SSD Free", page)
        self.assertIn("${localName} load ", page)

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the page script")
    def test_desktop_page_says_mac_offline_and_marks_totals_partial(self):
        def page_text(local, down):
            def runner(args, env=None, timeout=12):
                if "terminal" in args and "list" in args:
                    target = (env or {}).get("ORCA_ENVIRONMENT") or local
                    if target in down:
                        return 1, "", target + " offline"
                    return 0, json.dumps({"result": {"terminals": []}}), ""
                return 1, "", "unhandled"

            with tempfile.TemporaryDirectory() as home:
                with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
                    os.environ.pop("ORCA_ENVIRONMENT", None)
                    cache = td.StateCache(enable_gh=False, run=runner, local=local)
                    snap = cache.snapshot(sync_gh=False, now=datetime.datetime(2026, 12, 23, 12, 0, 0))
            script = td.render_html(snap).split("<script>")[1].split("</script>")[0]
            stub = """
const els = {};
const el = () => ({innerHTML: "", textContent: "", style: {}, classList: {add(){}, remove(){}, toggle(){}}});
globalThis.document = {getElementById: id => els[id] || (els[id] = el()), querySelectorAll: () => []};
globalThis.localStorage = {getItem: () => null, setItem(){}};
globalThis.window = globalThis;
globalThis.setInterval = () => 0;
"""
            dump = 'process.stdout.write(els.heroCard.innerHTML + els.kpiGrid.innerHTML);'
            proc = subprocess.run([shutil.which("node"), "-"], input=stub + script + dump,
                                  capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout

        out = page_text("desktop", {"mac"})
        self.assertIn("Mac: offline", out)
        self.assertNotIn("Mac: 0 panes", out)
        self.assertIn("No working panes seen (partial)", out)
        self.assertIn("0 busy, partial", out)

        out = page_text("desktop", set())
        self.assertIn("Mac: 0 panes (0 working)", out)
        self.assertNotIn("partial", out)

        # The Mac view is left as it was.
        out = page_text("mac", {"desktop"})
        self.assertIn("Desktop: offline", out)
        self.assertNotIn("partial", out)

    def test_run_cmd_decodes_child_output_as_utf8(self):
        code, out, _ = td.run_cmd([sys.executable, "-c",
                                   "import sys; sys.stdout.buffer.write('\\u2588 ok'.encode('utf-8'))"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "\u2588 ok")

    def test_strict_ready_gate_rejects_stale_sha_noci_and_unknown_mergeable(self):
        head = "4c05a37e4d638b334e0e6598a0e9968019141620"
        old_head = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        # Stale CLEAN on old head must NOT be ready
        v_stale, pin_stale = td.parse_pinned_verdict(
            [{"body": f"Seat evaluator verdict, head {old_head}: **CLEAN**\n"}], head
        )
        self.assertEqual(v_stale, "STALE_GRADE")
        self.assertFalse(pin_stale)

        # Unrelated comment mentioning CLEAN without head SHA must NOT be ready
        v_unp, pin_unp = td.parse_pinned_verdict(
            [{"body": "Looks CLEAN to me!\n"}], head
        )
        self.assertEqual(v_unp, "STALE_GRADE")
        self.assertFalse(pin_unp)

        # Short 8-char prefix must NOT count as a full 40-char pinned verdict
        v_short, pin_short = td.parse_pinned_verdict(
            [{"body": f"VERDICT: CLEAN at {head[:8]}\n"}], head
        )
        self.assertEqual(v_short, "STALE_GRADE")
        self.assertFalse(pin_short)

        # Pinned CLEAN on current head succeeds
        v_ok, pin_ok = td.parse_pinned_verdict(
            [{"body": f"Seat evaluator verdict, head {head}: **CLEAN**\n"}], head
        )
        self.assertEqual(v_ok, "CLEAN")
        self.assertTrue(pin_ok)

        base_row = {
            "repo": "bettercallzaal/zao-fractal-bot",
            "number": 42,
            "title": "feat: timer",
            "head": head,
            "verdict": "CLEAN",
            "verdict_pinned": True,
            "mergeable": "MERGEABLE",
            "ci": "GREEN",
            "draft": False,
        }
        self.assertTrue(td.is_pr_strictly_ready(base_row))
        self.assertFalse(td.is_pr_strictly_ready({**base_row, "ci": "NO-CI"}))
        self.assertFalse(td.is_pr_strictly_ready({**base_row, "mergeable": "UNKNOWN"}))
        self.assertFalse(td.is_pr_strictly_ready({**base_row, "verdict_pinned": False}))
        self.assertFalse(td.is_pr_strictly_ready({**base_row, "title": "HOLD: wait"}))


if __name__ == "__main__":
    argv = list(sys.argv[1:])
    target = TARGET
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--against" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    td = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
