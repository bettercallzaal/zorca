#!/usr/bin/env python3
"""Tests for scripts/merge-claim-check. No network: gh is swapped at subprocess.run.

Run: python3 scripts/test_merge_claim_check.py
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("mcc", os.path.join(HERE, "merge-claim-check"))
_spec = importlib.util.spec_from_loader("mcc", _loader)
mcc = importlib.util.module_from_spec(_spec)
_loader.exec_module(mcc)

HEAD = "0170a8e6d38ed27d025d3651fa842fbca75b34b9"
MERGE = "2096e8e0000000000000000000000000000000aa"
PR = "https://github.com/o/r/pull/68"


def gh_says(answers):
    """A fake subprocess.run for gh: answers maps 'o/r#N' to a state dict, or to
    ('err', stderr) for a failed call, or ('timeout',) to raise TimeoutExpired."""
    asked = []

    def run(cmd, **kw):
        path = cmd[2]
        repo = "/".join(path.split("/")[1:3])
        n = path.rsplit("/", 1)[1]
        key = f"{repo}#{n}"
        asked.append(key)
        a = answers[key]
        if a == ("timeout",):
            raise subprocess.TimeoutExpired(cmd, 1)
        if isinstance(a, tuple) and a[0] == "err":
            return subprocess.CompletedProcess(cmd, 1, "", a[1])
        return subprocess.CompletedProcess(cmd, 0, json.dumps(a), "")
    run.asked = asked
    return run


MERGED_OK = {"merged": True, "state": "closed", "head": HEAD, "merge_commit": MERGE, "merged_at": "2026-12-14T01:00:00Z"}
OPEN = {"merged": False, "state": "open", "head": HEAD, "merge_commit": None, "merged_at": None}


class Claims(unittest.TestCase):
    def test_plain_claim(self):
        c = mcc.claims_in(f"Proof: {PR} MERGED at 2026-12-14T01:00Z.")
        self.assertEqual([(x[0], x[1], x[2]) for x in c], [("o/r", 68, None)])

    def test_sha_after_at_or_head(self):
        self.assertEqual(mcc.claims_in(f"{PR} merged at 0170a8e6")[0][2], "0170a8e6")
        self.assertEqual(mcc.claims_in(f"merged: {PR}, head {HEAD}")[0][2], HEAD)

    def test_negations_are_not_claims(self):
        for text in (f"{PR} is open, not merged.", f"Nothing merged. {PR} waits on Zaal.",
                     f"{PR}: never merged", f"{PR} not yet merged", f"{PR} is unmerged",
                     f"grade {PR} before it merged", f"{PR} merged nothing"):
            self.assertEqual(mcc.claims_in(text), [], text)

    def test_merged_on_another_line_is_not_a_claim_for_this_pr(self):
        # Results stack lines; "merged" on one line says nothing about a PR on another.
        self.assertEqual(mcc.claims_in(f"PR opened: {PR}<br />Older line: #12 merged."), [])

    def test_line_order_does_not_matter(self):
        # Newest line on top (ORD-1406, ORD-757): every line is read.
        top = f"[W5] CLOSE: {PR} MERGED<br />[W1] Stays Needs check."
        self.assertEqual(len(mcc.claims_in(top)), 1)

    def test_neighbour_merged_does_not_leak(self):
        # Live ORD-1206 and ORD-1923: "#496 MERGED (head ba04388), #497 OPEN" and
        # "#56 MERGED (head 9f9219a); #53 CLOSED". Only the merged PRs are claims.
        a = "https://github.com/o/r/pull/496"
        b = "https://github.com/o/r/pull/497"
        line = f"[{a}]({a}) MERGED 2026-12-02 (head ba04388), [{b}]({b}) OPEN (head 984eea0)"
        self.assertEqual([(x[1], x[2]) for x in mcc.claims_in(line)], [(496, "ba04388")])
        line2 = f"{a} MERGED (head 9f9219a); {b} CLOSED 2026-12-10, closing comment names #56"
        self.assertEqual([x[1] for x in mcc.claims_in(line2)], [496])

    def test_merged_before_the_only_link_counts(self):
        self.assertEqual(len(mcc.claims_in(f"Merged: {PR} at 0170a8e6")), 1)

    def test_short_and_full_sha_of_one_pr_count_once(self):
        c = mcc.claims_in(f"{PR} merged at 0170a8e6<br />{PR} merged, head {HEAD}")
        self.assertEqual(len(c), 1)

    def test_no_claim(self):
        self.assertEqual(mcc.claims_in("Done, checked live."), [])
        self.assertEqual(mcc.claims_in(None), [])


class Judge(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(mcc.judge(None, MERGED_OK), "CONFIRMED")
        self.assertEqual(mcc.judge("0170a8e6", MERGED_OK), "CONFIRMED")
        self.assertEqual(mcc.judge("2096e8e0", MERGED_OK), "CONFIRMED", "merge commit sha counts too")
        self.assertEqual(mcc.judge("deadbeef", MERGED_OK), "SHA-MISMATCH")
        self.assertEqual(mcc.judge(None, OPEN), "NOT-MERGED")
        self.assertEqual(mcc.judge(None, {"missing": True}), "NOT-MERGED")
        self.assertEqual(mcc.judge(None, None), "UNKNOWN")


class RealGhPath(unittest.TestCase):
    """gh_pr runs for real; only subprocess.run is swapped. Fail closed."""

    def setUp(self):
        self.real = subprocess.run

    def tearDown(self):
        subprocess.run = self.real

    def state(self, answer):
        subprocess.run = gh_says({"o/r#68": answer})
        return mcc.gh_pr("o/r", 68, 1)[0]

    def test_merged(self):
        self.assertEqual(self.state(MERGED_OK)["merged"], True)

    def test_404_is_missing(self):
        self.assertEqual(self.state(("err", "gh: Not Found (HTTP 404)")), {"missing": True})

    def test_rate_limit_auth_and_timeout_are_unknown(self):
        self.assertIsNone(self.state(("err", "gh: API rate limit exceeded (HTTP 403)")))
        self.assertIsNone(self.state(("err", "gh: HTTP 429")))
        self.assertIsNone(self.state(("err", "gh auth login required")))
        self.assertIsNone(self.state(("timeout",)))


class Main(unittest.TestCase):
    def setUp(self):
        self.real = subprocess.run

    def tearDown(self):
        subprocess.run = self.real

    def run_main(self, pages, answers):
        subprocess.run = gh_says(answers)
        names = []
        try:
            for page in pages:
                with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
                    f.write(page if isinstance(page, str) else json.dumps(page))
                names.append(f.name)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = mcc.main(names)
            return rc, out.getvalue(), err.getvalue()
        finally:
            for n in names:
                os.unlink(n)

    def test_green_when_every_claim_confirmed(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "1", "Result": f"{PR} merged at 0170a8e6"},
            {"Order ID": "2", "Result": "Done, no PR."}], "has_more": False}], {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 0)
        self.assertIn("1 CONFIRMED, 1 NO-CLAIM of 2 rows (1 merge claims)", out)

    def test_red_control_claimed_merged_but_open(self):
        # A Done row that says MERGED for a PR GitHub shows open MUST turn the run red.
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "9", "Result": f"CLOSE: {PR} MERGED."}], "has_more": False}], {"o/r#68": OPEN})
        self.assertEqual(rc, 1)
        self.assertIn("NOT-MERGED    ORD-9  o/r#68 NOT-MERGED", out)

    def test_sha_mismatch_is_red(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "5", "Result": f"{PR} merged at deadbeef1"}], "has_more": False}], {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 1)
        self.assertIn("SHA-MISMATCH", out)

    def test_unknown_is_red_never_confirmed(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "6", "Result": f"{PR} merged"}], "has_more": False}],
            {"o/r#68": ("err", "gh: API rate limit exceeded (HTTP 403)")})
        self.assertEqual(rc, 1)
        self.assertIn("UNKNOWN       ORD-6", out)
        self.assertNotIn("1 CONFIRMED", out)

    def test_each_pr_read_once(self):
        subprocess.run = gh_says({"o/r#68": MERGED_OK})
        mcc.check([{"Order ID": "1", "Result": f"{PR} merged"},
                   {"Order ID": "2", "Result": f"{PR} merged"}], workers=2)
        self.assertEqual(subprocess.run.asked, ["o/r#68"])

    def test_partial_page_is_refused(self):
        rc, out, err = self.run_main([{"results": [{"Order ID": "1", "Result": f"{PR} merged"}],
                                       "has_more": True, "next_cursor": "c"}], {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 2)
        self.assertIn("partial input", err)
        self.assertEqual(out, "")

    def refused(self, *pages):
        rc, out, err = self.run_main(list(pages), {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 2, err)
        self.assertEqual(out, "")
        return err

    def test_page_set_shape_is_checked(self):
        # The same reader as done-proof-check after its Codex NEEDS_WORK: order and cursors.
        row = lambda n: {"Order ID": str(n), "Result": f"{PR} merged"}
        self.assertIn("partial input", self.refused({"results": [row(1)], "next_cursor": "c1"}))
        self.assertIn("partial input", self.refused(
            {"results": [row(1)], "has_more": True}, {"results": [row(2)], "has_more": False}))
        self.assertIn("partial input", self.refused(
            {"results": [row(1)], "has_more": True, "next_cursor": "c1"},
            {"results": [row(2)], "has_more": False, "start_cursor": "c9"}))
        self.assertIn("partial input", self.refused(
            {"results": [row(1)], "has_more": True, "next_cursor": "c1"},
            {"results": [row(2)], "has_more": True, "next_cursor": "c1"},
            {"results": [row(3)], "has_more": False}))

    def test_two_full_pages_in_order_are_read(self):
        rc, out, err = self.run_main([
            {"results": [{"Order ID": "1", "Result": f"{PR} merged"}], "has_more": True, "next_cursor": "c1"},
            {"results": [{"Order ID": "2", "Result": "no PR"}], "has_more": False, "start_cursor": "c1"}],
            {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 0, err)
        self.assertIn("of 2 rows", out)

    def test_duplicate_row_is_refused_not_dropped(self):
        err = self.refused(
            {"results": [{"Order ID": "1", "Result": f"{PR} merged"}], "has_more": True, "next_cursor": "c1"},
            {"results": [{"Order ID": "1", "Result": f"{PR} merged"}], "has_more": False})
        self.assertIn("appears twice", err)

    def test_malformed_rows_exit_2(self):
        self.assertIn("not a row object", self.refused({"results": ["just text"]}))
        self.assertIn("Result is not text", self.refused({"results": [{"Order ID": "1", "Result": {"x": 1}}]}))
        self.assertIn("no Order ID or url", self.refused({"results": [{"Result": f"{PR} merged"}]}))
        self.assertIn("not a JSON object", self.refused(7))

    def test_empty_and_bad_input(self):
        self.assertEqual(self.run_main([{"results": []}], {})[0], 2)
        self.assertEqual(self.run_main(["not json"], {})[0], 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
