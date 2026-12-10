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
import sys
import unittest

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
