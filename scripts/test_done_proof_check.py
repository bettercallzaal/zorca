#!/usr/bin/env python3
"""Tests for scripts/done-proof-check. No network: the opener is injected.

Run: python3 scripts/test_done_proof_check.py
"""
import importlib.machinery
import importlib.util
import io
import json
import socket
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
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
        # Codex NEEDS_WORK 3: on a blob link the path is what is proven, never a fragment.
        self.assertEqual(g("https://github.com/o/r/blob/gone/a.md#issuecomment-99"),
                         "repos/o/r/contents/a.md?ref=gone")
        self.assertEqual(g("https://github.com/o/r/blob/main/a.md#L4-L9"), "repos/o/r/contents/a.md?ref=main")
        self.assertEqual(g("https://github.com/o/r/issues/7"), "repos/o/r/issues/7")
        self.assertEqual(g("https://github.com/o/r/commit/abc123"), "repos/o/r/commits/abc123")
        self.assertEqual(g("https://github.com/o/r/actions/runs/55"), "repos/o/r/actions/runs/55")
        self.assertEqual(g("https://github.com/o/r/blob/main/a/b.md"), "repos/o/r/contents/a/b.md?ref=main")
        self.assertEqual(g("https://github.com/o/r"), "repos/o/r")
        # Claude NEEDS_WORK: an unmapped sub-path must not fall back to the repo root.
        self.assertEqual(g("https://github.com/o/r/releases/tag/v1"), dpc.UNMAPPED)
        self.assertEqual(g("https://github.com/o/r/wiki/Page"), dpc.UNMAPPED)
        self.assertEqual(dpc.open_link("https://github.com/o/r/releases/tag/v1",
                                       gh=lambda p, t: (True, "should not be called"))[0], None)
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

    def test_proof_in_top_line_counts(self):
        # Results put the newest line on top (ORD-1406, ORD-757). A proof in the top
        # line counts the same as one in any other line; position is never read.
        top = "[W5] 03:00Z CLOSE, Done: https://ok.test/proof<br />[W1] 01:00Z Stays Needs check."
        bottom = "[W5] 03:00Z CLOSE, Done.<br />[W1] 01:00Z proof https://ok.test/proof"
        v, _ = self.run_rows([{"Order ID": "1", "Result": top}, {"Order ID": "2", "Result": bottom}],
                             {"https://ok.test/proof"})
        self.assertEqual(v, {"1": "PROVEN", "2": "PROVEN"})

    def test_notion_plus_dead_outside_is_dead(self):
        v, _ = self.run_rows([{"Order ID": "9", "Result": "https://app.notion.com/p/q https://dead.test/"}], set())
        self.assertEqual(v["9"], "DEAD")


def http_error(code):
    def urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
    return urlopen


def raising(exc):
    def urlopen(req, timeout=None):
        raise exc
    return urlopen


class RealFetchPath(unittest.TestCase):
    """Codex NEEDS_WORK 1 and 4: the real http_opens and gh_opens, with only the
    network call swapped. A refusal or a timeout is UNKNOWN, never PROVEN."""

    def setUp(self):
        self.real_urlopen = urllib.request.urlopen
        self.real_run = subprocess.run

    def tearDown(self):
        urllib.request.urlopen = self.real_urlopen
        subprocess.run = self.real_run

    def opens(self, urlopen, url="https://site.test/p"):
        urllib.request.urlopen = urlopen
        return dpc.open_link(url, timeout=1)[0]

    def test_403_and_429_are_unknown(self):
        for code in (401, 403, 405, 429, 500, 503):
            self.assertIsNone(self.opens(http_error(code)), code)

    def test_404_and_410_are_missing(self):
        for code in (404, 410):
            self.assertIs(self.opens(http_error(code)), False, code)

    def test_timeouts_are_unknown(self):
        self.assertIsNone(self.opens(raising(socket.timeout("t"))))
        self.assertIsNone(self.opens(raising(TimeoutError("t"))))
        self.assertIsNone(self.opens(raising(urllib.error.URLError(socket.timeout("t")))))

    def test_other_4xx_is_unknown(self):
        # Claude NEEDS_WORK 7687030525: only a real 404 or 410 is DEAD.
        for code in (400, 406, 418, 451):
            self.assertIsNone(self.opens(http_error(code)), code)

    def test_dns_failure_is_unknown(self):
        self.assertIsNone(self.opens(raising(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")))))

    def test_ssl_and_certificate_failure_is_unknown(self):
        cert = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
        self.assertIsNone(self.opens(raising(urllib.error.URLError(cert))))
        self.assertIsNone(self.opens(raising(urllib.error.URLError(ssl.SSLError(1, "handshake")))))
        self.assertIsNone(self.opens(raising(ssl.SSLError(1, "bare"))))

    def test_refused_connection_is_unknown(self):
        self.assertIsNone(self.opens(raising(urllib.error.URLError(ConnectionRefusedError(10061, "refused")))))

    def blob(self, answers, url):
        """gh answers keyed by the ref in the contents read: True, 404 or 'rate'."""
        asked = []

        def run(cmd, **kw):
            path = next(x for x in cmd if "contents/" in x)
            ref = urllib.parse.unquote(path.split("?ref=")[1])
            asked.append(ref)
            a = answers.get(ref, 404)
            if a is True:
                return subprocess.CompletedProcess(cmd, 0, "{}", "")
            err = "gh: Not Found (HTTP 404)" if a == 404 else "gh: API rate limit exceeded (HTTP 403)"
            return subprocess.CompletedProcess(cmd, 1, "", err)
        subprocess.run = run
        return dpc.open_link(url, timeout=1)[0], asked

    def test_branch_with_a_slash_is_resolved(self):
        # Claude NEEDS_WORK note: blob/feature/x/a.md is ref feature/x + a.md.
        ok, asked = self.blob({"feature/x": True}, "https://github.com/o/r/blob/feature/x/a.md")
        self.assertIs(ok, True)
        self.assertEqual(asked, ["feature", "feature/x"])

    def test_blob_missing_only_when_every_split_is_404(self):
        self.assertIs(self.blob({}, "https://github.com/o/r/blob/feature/x/a.md")[0], False)
        self.assertIsNone(self.blob({"feature/x": "rate"}, "https://github.com/o/r/blob/feature/x/a.md")[0])

    def gh(self, rc, stderr):
        subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, rc, "", stderr)
        return dpc.open_link("https://github.com/o/r/pull/1", timeout=1)[0]

    def test_gh_paths(self):
        self.assertIs(self.gh(0, ""), True)
        self.assertIs(self.gh(1, "gh: Not Found (HTTP 404)"), False)
        self.assertIsNone(self.gh(1, "gh: API rate limit exceeded (HTTP 403)"))
        self.assertIsNone(self.gh(1, "gh: HTTP 429"))
        self.assertIsNone(self.gh(1, "error connecting to api.github.com"))

    def test_row_with_only_a_refused_link_is_unknown_and_red(self):
        urllib.request.urlopen = http_error(403)
        res = dpc.check([{"Order ID": "7", "Result": "Proof: https://site.test/p"}], workers=1)
        self.assertEqual(res[0]["verdict"], "UNKNOWN")
        urllib.request.urlopen = http_error(429)
        out = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({"results": [{"Order ID": "7", "Result": "https://site.test/p"}], "has_more": False}, f)
        try:
            with redirect_stdout(out):
                rc = dpc.main([f.name])
        finally:
            os.unlink(f.name)
        self.assertEqual(rc, 1)
        self.assertIn("UNKNOWN      ORD-7", out.getvalue())
        self.assertNotIn("1 PROVEN", out.getvalue())


class Main(unittest.TestCase):
    def run_main(self, payload, good, more_pages=()):
        real = dpc.open_link
        dpc.open_link = fake_opener(good)
        names = []
        try:
            for page in (payload, *more_pages):
                with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
                    f.write(page if isinstance(page, str) else json.dumps(page))
                names.append(f.name)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = dpc.main(names)
            return rc, out.getvalue(), err.getvalue()
        finally:
            dpc.open_link = real
            for n in names:
                os.unlink(n)

    def test_partial_page_is_refused(self):
        # Codex NEEDS_WORK 2: a first page that says has_more must not exit 0.
        page1 = {"results": [{"Order ID": "1", "Result": "https://ok.test/"}], "has_more": True, "next_cursor": "c1"}
        rc, out, err = self.run_main(page1, {"https://ok.test/"})
        self.assertEqual(rc, 2)
        self.assertIn("partial input", err)
        self.assertEqual(out, "")

    def test_every_page_passed_is_checked(self):
        page1 = {"results": [{"Order ID": "1", "Result": "https://ok.test/"}], "has_more": True, "next_cursor": "c1"}
        page2 = {"results": [{"Order ID": "2", "Result": "https://ok.test/"},
                             {"Order ID": "1", "Result": "https://ok.test/"}], "has_more": False}
        rc, out, _ = self.run_main(page1, {"https://ok.test/"}, more_pages=(page2,))
        self.assertEqual(rc, 0)
        self.assertIn("2 PROVEN of 2 rows", out)

    def test_pages_out_of_order_are_refused(self):
        last = {"results": [{"Order ID": "2", "Result": "https://ok.test/"}], "has_more": False}
        first = {"results": [{"Order ID": "1", "Result": "https://ok.test/"}], "has_more": True, "next_cursor": "c1"}
        rc, _, err = self.run_main(last, {"https://ok.test/"}, more_pages=(first,))
        self.assertEqual(rc, 2)
        self.assertIn("partial input", err)

    def test_green_when_every_row_proven(self):
        rc, out, _ = self.run_main({"results": [{"Order ID": "1", "Result": "https://ok.test/"}]}, {"https://ok.test/"})
        self.assertEqual(rc, 0)
        self.assertIn("TOTAL: 0 DEAD, 0 UNKNOWN, 0 NO-LINK, 0 NOTION-ONLY, 1 PROVEN of 1 rows", out)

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
