#!/usr/bin/env python3
"""Tests for scripts/office-view. Standard library only.

Run from the repo root:  python3 -m unittest scripts/test_office_view.py -v

Fixtures are made up. No network, no orca call.
"""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "office-view")
loader = importlib.machinery.SourceFileLoader("office_view", SCRIPT)
spec = importlib.util.spec_from_loader("office_view", loader)
ov = importlib.util.module_from_spec(spec)
loader.exec_module(ov)

NOW = 1_800_000_000_000


def pane(title, preview="", last=NOW - 1000, **kw):
    d = {"title": title, "preview": preview, "lastOutputAt": last, "connected": True}
    d.update(kw)
    return d


def write(obj):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(obj, f)
    f.close()
    return f.name


def run(terminals, orders=None, needs=None):
    desks = ov.build_desks(terminals, orders or [], NOW)
    return desks, ov.render(desks, needs or [], "2000-01-01 00:00:00 UTC")


class OfficeViewTest(unittest.TestCase):
    def test_parse_ctx_week(self):
        self.assertEqual(ov.parse_pct(ov.CTX_RE, "x ctx 24% y"), 24)
        self.assertEqual(ov.parse_pct(ov.WEEK_RE, "week 65%"), 65)
        self.assertIsNone(ov.parse_pct(ov.CTX_RE, "nothing here"))
        self.assertIsNone(ov.parse_pct(ov.CTX_RE, None))
        self.assertEqual(ov.pct_text(None), "unknown")

    def test_matched_desk_values(self):
        desks, _ = run([pane("Mac orchestrator tick", "ctx 24% | week 65%")])
        d = desks[0]
        self.assertEqual((d["status"], d["ctx"], d["week"]), ("working", 24, 65))

    def test_the_leads_new_names(self):
        for title, desk in (("Mac: LEAD", 0), ("\u2733 Desktop: LEAD", 1)):
            desks, _ = run([pane(title, "ctx 24% | week 65%")])
            self.assertEqual(desks[desk]["status"], "working", title)
        desks, _ = run([pane("Mac: lead form", "ctx 24%")])
        self.assertNotEqual(desks[0]["status"], "working")

    def test_idle_and_unknown(self):
        desks, _ = run([pane("Fractal lane x", last=NOW - 10 * 60_000)])
        self.assertEqual(desks[2]["status"], "idle")
        desks, _ = run([pane("Fractal lane x", last=None)])
        self.assertEqual(desks[2]["status"], "unknown")
        self.assertEqual(desks[2]["ctx"], None)

    def test_unmatched_lane_not_hidden(self):
        desks, page = run([pane("Mac orchestrator")])
        self.assertEqual(len(desks), 10)
        self.assertIn("no pane seen", page)
        self.assertEqual(page.count("<article"), 10)

    def test_escaping(self):
        bad = '<script>alert(1)</script>"&'
        _, page = run([pane("Paragraph " + bad)],
                      [{"agent": "Paragraph", "order_id": "ORD-1", "title": bad,
                        "url": "javascript:alert(1)", "last_heartbeat": bad}],
                      [{"text": bad, "url": 'https://x.test/"onmouseover="y'}])
        self.assertNotIn("<script>", page)
        self.assertNotIn('href="javascript', page)
        self.assertNotIn('"onmouseover="', page)
        self.assertIn("&lt;script&gt;", page)

    def test_orders_and_needs(self):
        orders = [{"agent": "watchers", "order_id": "ORD-9", "title": "Made up",
                   "url": "https://example.test/o", "status": "stuck",
                   "last_heartbeat": "12:00"}]
        desks, page = run([pane("Zorca watcher x")], orders,
                          [{"text": "Decide thing", "url": "https://example.test/n"}])
        self.assertEqual(desks[5]["status"], "stuck")
        self.assertIn('href="https://example.test/o"', page)
        self.assertIn("Decide thing", page)
        self.assertIn("12:00", page)

    def test_empty_inputs(self):
        desks, page = run([])
        self.assertTrue(all(d["status"] == "no pane seen" for d in desks))
        self.assertIn("Nothing waiting", page)
        self.assertIn("Data read at", page)

    def test_no_em_dash_or_emoji_in_output(self):
        _, page = run([pane("ZOE")])
        self.assertFalse(any(c == chr(0x2014) or ord(c) > 0x1F000 for c in page))

    def test_main_writes_file(self):
        t = write({"result": {"terminals": [pane("Muse ZAO", "ctx 5%")]}})
        out = tempfile.NamedTemporaryFile(suffix=".html", delete=False).name
        self.assertEqual(ov.main(["--terminals", t, "--out", out]), 0)
        with open(out, encoding="utf-8") as f:
            self.assertIn("Muse ZAO", f.read())

    def test_failing_inputs(self):
        with self.assertRaises(SystemExit):
            ov.main(["--terminals", write({"nope": 1})])
        with self.assertRaises(SystemExit):
            ov.main(["--terminals", "/nonexistent/x.json"])
        t = write([pane("ZOE")])
        with self.assertRaises(SystemExit):
            ov.main(["--terminals", t, "--orders", write({"a": 1})])
        with self.assertRaises(SystemExit):
            ov.main(["--terminals", t, "--needs-you", "/nonexistent/n.json"])


if __name__ == "__main__":
    unittest.main()
