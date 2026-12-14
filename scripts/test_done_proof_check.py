#!/usr/bin/env python3
"""Tests for scripts/done-proof-check. No network: the opener is injected.

Run: python3 scripts/test_done_proof_check.py
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("dpc", os.path.join(HERE, "done-proof-check"))
_spec = importlib.util.spec_from_loader("dpc", _loader)
dpc = importlib.util.module_from_spec(_spec)
_loader.exec_module(dpc)


def fake_opener(good):
    """Opens exactly the URLs in `good`; records every URL it was asked about."""
    asked = []

    def opener(url, timeout):
        asked.append(url)
        return (url in good, "fake 200" if url in good else "fake 404")
    opener.asked = asked
    return opener


class Links(unittest.TestCase):
    def test_markdown_bare_and_mention(self):
        r = ('Proof: [https://x.test/a](https://x.test/a), see https://y.test/b. '
             'and <mention-page url="https://app.notion.com/p/abc"/>')
        self.assertEqual(dpc.links_in(r), ["https://app.notion.com/p/abc", "https://x.test/a", "https://y.test/b"])

    def test_dedup_and_trailing_punctuation(self):
        self.assertEqual(dpc.links_in("https://x.test/a, and https://x.test/a."), ["https://x.test/a"])

    def test_escaped_underscore_from_notion_markdown(self):
        self.assertEqual(dpc.links_in("https://x.test/a\\_b"), ["https://x.test/a_b"])

    def test_none(self):
        self.assertEqual(dpc.links_in(None), [])
        self.assertEqual(dpc.links_in("Done, checked live."), [])

    def test_mangled_mention_from_live_row(self):
        # ORD-1245, Dec 13: Notion wrote an escaped mention whose url began with "[".
        r = ('(\\<mention-page url="[https://app.notion.com/p/435074f5adac819091c9f4d613246e2c">Community]'
             '(https://app.notion.com/p/435074f5adac819091c9f4d613246e2c)')
        self.assertIn("https://app.notion.com/p/435074f5adac819091c9f4d613246e2c", dpc.links_in(r))
        self.assertTrue(all(dpc.is_notion(u) for u in dpc.links_in(r)))

    def test_file_name_autolinks_are_not_links(self):
        # ORD-1396, Dec 13: "[LOOP-BRIEF.md](http://LOOP-BRIEF.md)" is a file name, not proof.
        self.assertEqual(dpc.links_in("add it to its [LOOP-BRIEF.md](http://LOOP-BRIEF.md)."), [])
        self.assertEqual(dpc.links_in("https://site.test/notes.md"), ["https://site.test/notes.md"])

    def test_bare_notion_page_id(self):
        # ORD-2278, Dec 13: the proof was a page named only by its id.
        self.assertEqual(dpc.links_in("its own page (435074f5-adac-81db-8d2f-ffc7cfef11fb): 5 jobs"),
                         ["https://app.notion.com/p/435074f5adac81db8d2fffc7cfef11fb"])
        self.assertEqual(dpc.links_in("https://app.notion.com/p/435074f5-adac-81db-8d2f-ffc7cfef11fb"),
                         ["https://app.notion.com/p/435074f5-adac-81db-8d2f-ffc7cfef11fb"])

    def test_notion_hosts(self):
        for u in ("https://app.notion.com/p/1", "https://www.notion.so/x", "https://zao.notion.site/y"):
            self.assertTrue(dpc.is_notion(u), u)
        self.assertFalse(dpc.is_notion("https://github.com/a/b"))


class GithubPaths(unittest.TestCase):
    def test_kinds(self):
        g = dpc.github_api_path
        self.assertEqual(g("https://github.com/o/r/pull/12"), "repos/o/r/pulls/12")
        self.assertEqual(g("https://github.com/o/r/pull/12/files"), "repos/o/r/pulls/12")
        self.assertEqual(g("https://github.com/o/r/pull/12#issuecomment-99"), "repos/o/r/issues/comments/99")
        self.assertEqual(g("https://github.com/o/r/issues/7"), "repos/o/r/issues/7")
        self.assertEqual(g("https://github.com/o/r/commit/abc123"), "repos/o/r/commits/abc123")
        self.assertEqual(g("https://github.com/o/r/actions/runs/55"), "repos/o/r/actions/runs/55")
        self.assertEqual(g("https://github.com/o/r/blob/main/a/b.md"), "repos/o/r/contents/a/b.md?ref=main")
        self.assertEqual(g("https://github.com/o/r"), "repos/o/r")
        self.assertIsNone(g("https://github.com/o"))
        self.assertIsNone(g("https://trysparkz.com/explore"))

    def test_open_link_routes(self):
        seen = []
        dpc.open_link("https://github.com/o/r/pull/1", gh=lambda p, t: seen.append(("gh", p)) or (True, ""),
                      http=lambda u, t: seen.append(("http", u)) or (True, ""))
        dpc.open_link("https://x.test/", gh=lambda p, t: seen.append(("gh", p)) or (True, ""),
                      http=lambda u, t: seen.append(("http", u)) or (True, ""))
        self.assertEqual(seen, [("gh", "repos/o/r/pulls/1"), ("http", "https://x.test/")])


class Verdicts(unittest.TestCase):
    def run_rows(self, rows, good):
        op = fake_opener(good)
        return {x["order"]: x["verdict"] for x in dpc.check(rows, opener=op, workers=2)}, op

    def test_all_four(self):
        rows = [
            {"Order ID": "1", "Result": "Proof: https://ok.test/a"},
            {"Order ID": "2", "Result": "Proof: https://dead.test/a"},
            {"Order ID": "3", "Result": 'Proof: <mention-page url="https://app.notion.com/p/z"/>'},
            {"Order ID": "4", "Result": "Done, checked live."},
            {"Order ID": "5", "Result": "https://dead.test/a then https://ok.test/a"},
        ]
        v, op = self.run_rows(rows, {"https://ok.test/a"})
        self.assertEqual(v, {"1": "PROVEN", "2": "DEAD", "3": "NOTION-ONLY", "4": "NO-LINK", "5": "PROVEN"})
        self.assertNotIn("https://app.notion.com/p/z", op.asked, "Notion links must not be opened")
        self.assertEqual(sorted(op.asked), ["https://dead.test/a", "https://ok.test/a"], "each URL opened once")

    def test_notion_plus_dead_outside_is_dead(self):
        v, _ = self.run_rows([{"Order ID": "9", "Result": "https://app.notion.com/p/q https://dead.test/"}], set())
        self.assertEqual(v["9"], "DEAD")


class Main(unittest.TestCase):
    def run_main(self, payload, good):
        real = dpc.open_link
        dpc.open_link = fake_opener(good)
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
                f.write(payload if isinstance(payload, str) else json.dumps(payload))
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = dpc.main([f.name])
            return rc, out.getvalue(), err.getvalue()
        finally:
            dpc.open_link = real
            os.unlink(f.name)

    def test_green_when_every_row_proven(self):
        rc, out, _ = self.run_main({"results": [{"Order ID": "1", "Result": "https://ok.test/"}]}, {"https://ok.test/"})
        self.assertEqual(rc, 0)
        self.assertIn("TOTAL: 0 DEAD, 0 NO-LINK, 0 NOTION-ONLY, 1 PROVEN of 1 rows", out)

    def test_red_control(self):
        # A Done row whose only proof link is dead MUST turn the run red. If this
        # passes as green, the checker is proving nothing.
        rc, out, _ = self.run_main({"results": [
            {"Order ID": "1", "Result": "https://ok.test/"},
            {"Order ID": "2", "Result": "Proof: https://gone.test/404"}]}, {"https://ok.test/"})
        self.assertEqual(rc, 1)
        self.assertIn("DEAD         ORD-2  https://gone.test/404 (fake 404)", out)

    def test_no_link_row_is_red(self):
        rc, out, _ = self.run_main({"results": [{"Order ID": "4", "Result": "Done."}]}, set())
        self.assertEqual(rc, 1)
        self.assertIn("NO-LINK      ORD-4", out)

    def test_empty_input_is_unknown_not_green(self):
        rc, _, err = self.run_main({"results": []}, set())
        self.assertEqual(rc, 2)
        self.assertIn("UNKNOWN", err)

    def test_bad_json(self):
        rc, _, err = self.run_main("not json", set())
        self.assertEqual(rc, 2)
        self.assertIn("could not read rows", err)


if __name__ == "__main__":
    unittest.main(verbosity=1)
