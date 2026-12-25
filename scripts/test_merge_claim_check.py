#!/usr/bin/env python3
"""Tests for scripts/merge-claim-check. No network: gh is swapped at subprocess.run.

Run: python3 scripts/test_merge_claim_check.py
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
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
PR2 = "https://github.com/o/r/pull/69"


def read(text):
    """[(number, ambiguous)] in number order, for the claims in a Result."""
    return sorted((c[1], c[4]) for c in mcc.claims_in(text))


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


MERGED_OK = {"merged": True, "state": "closed", "head": HEAD, "merge_commit": MERGE, "merged_at": "2026-12-14T01:00:00Z",
             "base": "main"}
OPEN = {"merged": False, "state": "open", "head": HEAD, "merge_commit": None, "merged_at": None}


def shaped(text):
    """(number, sha, branch) of the one judged claim; fails the test if the line is not the shape."""
    claims = mcc.claims_in(text)
    assert len(claims) == 1 and not claims[0][4], (text, claims)
    return claims[0][1], claims[0][2], claims[0][5]


class Claims(unittest.TestCase):
    def listed(self, *texts):
        """Each text is flagged: at least one claim, and none of them judged."""
        for text in texts:
            claims = mcc.claims_in(text)
            self.assertTrue(claims, text)
            self.assertEqual([c for c in claims if not c[4]], [], text)

    def test_the_allowed_shape(self):
        for text in (f"{PR} merged", f"{PR} MERGED.", f"{PR} was merged", f"{PR} has been merged",
                     f"{PR} is merged", f"{PR} got merged", f"{PR}: merged", f"{PR} - **merged**",
                     f"PR {PR} merged", f"<{PR}> merged", f"- {PR} merged", f"CLOSE: {PR} MERGED.",
                     f"Proof: {PR} merged", f"Merged: {PR}", f"merged {PR}", f"[{PR}]({PR}) merged",
                     f"[PR 68]({PR}) merged", f"[#68]({PR}) merged", f"[o/r#68]({PR}) merged"):
            self.assertEqual(shaped(text), (68, None, None), text)

    def test_one_marked_version_is_read(self):
        for text, sha in ((f"{PR} merged at 0170a8e6", "0170a8e6"), (f"Merged: {PR}, head {HEAD}", HEAD),
                          (f"{PR} merged, head: deadbee1", "deadbee1"), (f"{PR} merged (head: deadbee1)", "deadbee1"),
                          (f"{PR} merged (head ba04388)", "ba04388"), (f"{PR} merged as deadbeef1", "deadbeef1"),
                          (f"{PR} merged at DEADBEEF1", "deadbeef1"), (f"{PR} Merged At dead1", "dead1"),
                          (f"{PR} merged as commit `ab12`", "ab12"), (f"{PR} merged, head 1234", "1234")):
            self.assertEqual(shaped(text)[1], sha, text)

    def test_named_branch_is_read(self):
        for text, branch in ((f"{PR} merged into main", "main"), (f"{PR} merged to `Master`", "master"),
                             (f"{PR} merged at 0170a8e6 into origin/main.", "main"),
                             (f"{PR} merged into main at 0170a8e6", "main"), (f"Merged: {PR} into dev", "dev")):
            self.assertEqual(shaped(text)[2], branch, text)
        self.listed(f"Merged into release/2: {PR}", f"{PR} merged into one commit", f"{PR} merged to unblock it",
                    f"{PR} merged into main into dev")

    def test_round_1_and_2_another_number_takes_no_credit(self):
        self.listed(*(f"{PR}{rest}" for rest in (
            "; #69 merged", ", PR 69 merged", " and PR #69 merged at abc1234", ";#69 merged", ",#69 merged",
            "#69 merged", "/files;#69 merged", "#issuecomment-1;#69 merged", ";other/repo#68 merged",
            "; other/repo#68 merged", " merged; #69 open", " open; #69 merged", " (#68) merged")))
        self.listed(f"#69 merged; {PR}", f"other/repo#68 merged; {PR}")
        self.assertEqual(read(f"{PR}; #69 merged"), [(68, True), (69, True)])

    def test_future_negated_and_conditional_wording_is_never_judged(self):
        self.listed(*(f"{PR}{rest}" for rest in (
            " is open, not merged.", ": never merged", " not yet merged", " is unmerged", " merged nothing",
            " has not been merged", " will be merged by Zaal", " hasn't been merged", " has not yet been merged",
            " cannot be merged", " won\u2019t be merged", " isn't merged", " is waiting to be merged",
            " should be merged today", " will get merged", " will be reviewed and merged",
            " will probably be merged", " is **not** merged", " is not **merged**", " merged: no",
            " **Merged:** no.", " closed without being merged", " open, not reviewed or merged")))
        self.listed(f"Nothing merged. {PR} waits on Zaal.", f"grade {PR} before it merged", f"to be merged {PR}",
                    f"can't be merged {PR}", f"once merged, {PR}", f"if merged, {PR} closes it",
                    f"once {PR} is merged, close the row", f"when [{PR}]({PR}) is merged",
                    f"Is {PR} merged?", f"{PR} merged?", f"- Has [{PR}]({PR}) been merged yet?",
                    f"after {PR} is merged")

    def test_round_4_struck_out_hyphenated_and_conditional(self):
        self.listed(f"~~{PR} merged~~", f"{PR} ~~merged~~", f"~~{PR}~~ merged", f"{PR} un-merged",
                    f"{PR} merged once CI passes", f"{PR} merged if green", f"{PR} almost merged",
                    f"{PR} waits, issue 12 merged", f"Both merged: {PR} (fix), 69 (tests)")

    def test_round_3_wrong_pr_and_lists(self):
        self.listed(f"[PR 69]({PR2}) (tests) and [PR 68]({PR}) (fix) merged", f"{PR}; PRs 69 merged",
                    f"{PR} waits, commit abc1234 merged", f"Had to get CI green, rebased and merged PR 69",
                    f"graded at 1234abc, fixed, {PR} merged at aaaaaaa", f"{PR} merged, see repo#69",
                    f"{PR} merged, after pull request 69", f"{PR} merged; PRs 68, 70 next")
        self.assertEqual(read("Had to get CI green, rebased and merged PR 69"), [(69, True)])
        for text in (f"{PR} and {PR2} merged", f"{PR}, {PR2} merged", f"{PR} + {PR2} are both merged",
                     f"Merged: {PR}, {PR2}", f"[#68]({PR}) and [#69]({PR2}) merged", f"#68 and {PR2} merged"):
            self.assertEqual(read(text), [(68, True), (69, True)], text)

    def test_round_2_merged_later_on_the_line_or_on_the_next_line(self):
        self.listed(f"{PR} opened Monday, merged Tuesday", f"{PR} open Monday; merged Tuesday",
                    f"{PR}\nmerged Tuesday", f"{PR} opened Monday<br />Merged Tuesday", f"{PR}\nnot merged")
        self.assertEqual(mcc.claims_in(f"{PR}\n{PR2} is open"), [])

    def test_anything_extra_on_the_line_is_listed(self):
        self.listed(f"Proof: {PR} MERGED at 2026-12-14T01:00Z.", f"{PR} merged at 2026-12-14", f"{PR} merged at 1400",
                    f"{PR} merged as a fix", f"{PR} merged at 0170a8e6, head deadbee1", f"{PR} merged anyway",
                    f"{PR}/files merged", f"[not {PR}]({PR}) merged", f"[PR 69]({PR}) merged",
                    f"[other/repo#68]({PR}) merged", f"{PR} merged? yes", f"[W5] CLOSE: {PR} MERGED",
                    f"{PR} merged {PR}")

    def test_other_lines_do_not_spoil_a_plain_one(self):
        self.assertEqual(shaped(f"CLOSE: {PR} MERGED<br />[W1] Stays Needs check.")[0], 68)
        self.assertEqual(shaped(f"{PR} merged<br />PR 69 is open")[0], 68)

    def test_short_and_full_sha_of_one_pr_count_once(self):
        self.assertEqual(shaped(f"{PR} merged at 0170a8e6<br />{PR} merged, head {HEAD}")[1], HEAD)
        # the longer one is kept, so a wrong tail is still checked
        self.assertEqual(shaped(f"{PR} merged at 0170a8e6<br />{PR} merged at 0170a8e6ffff")[1], "0170a8e6ffff")

    def test_no_claim(self):
        for text in ("Done, checked live.", None, f"PR opened: {PR}", "merged main into the branch"):
            self.assertEqual(mcc.claims_in(text), [], text)


class Judge(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(mcc.judge(None, MERGED_OK), "CONFIRMED")
        self.assertEqual(mcc.judge("0170a8e6", MERGED_OK), "CONFIRMED")
        self.assertEqual(mcc.judge("2096e8e0", MERGED_OK), "CONFIRMED", "merge commit sha counts too")
        self.assertEqual(mcc.judge("deadbeef", MERGED_OK), "SHA-MISMATCH")
        self.assertEqual(mcc.judge(None, OPEN), "NOT-MERGED")
        self.assertEqual(mcc.judge(None, {"missing": True}), "NOT-MERGED")
        self.assertEqual(mcc.judge(None, None), "UNKNOWN")
        self.assertEqual(mcc.judge(None, MERGED_OK, "main"), "CONFIRMED")
        self.assertEqual(mcc.judge(None, dict(MERGED_OK, base="dev"), "main"), "BRANCH-MISMATCH")
        self.assertEqual(mcc.judge(None, dict(MERGED_OK, base=None), "main"), "UNKNOWN")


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

    def test_404_is_unknown(self):
        # also what a private repo gh cannot read answers
        self.assertIsNone(self.state(("err", "gh: Not Found (HTTP 404)")))

    def test_410_is_missing(self):
        self.assertEqual(self.state(("err", "gh: Gone (HTTP 410)")), {"missing": True})

    def test_the_base_branch_is_asked_for(self):
        seen = []
        subprocess.run = lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0, "{}", "")
        mcc.gh_pr("o/r", 68, 1)
        self.assertIn("base: .base.ref", seen[0][-1])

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

    def test_a_list_with_an_open_pr_is_red(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "7", "Result": f"{PR} and {PR2} merged"}], "has_more": False}],
            {"o/r#68": OPEN, "o/r#69": MERGED_OK})
        self.assertEqual(rc, 1)
        self.assertIn("o/r#68 AMBIGUOUS", out)
        self.assertNotIn("1 CONFIRMED", out)

    def test_other_branch_is_red(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "8", "Result": f"{PR} merged into main"}], "has_more": False}],
            {"o/r#68": dict(MERGED_OK, base="dev")})
        self.assertEqual(rc, 1)
        self.assertIn("BRANCH-MISMATCH ORD-8", out)
        self.assertIn("(named branch main, base dev)", out)

    def test_unknown_is_red_never_confirmed(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "6", "Result": f"{PR} merged"}], "has_more": False}],
            {"o/r#68": ("err", "gh: API rate limit exceeded (HTTP 403)")})
        self.assertEqual(rc, 1)
        self.assertIn("UNKNOWN       ORD-6", out)
        self.assertNotIn("1 CONFIRMED", out)

    def test_ambiguous_claim_is_red_and_not_read(self):
        subprocess.run = gh_says({})
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "4", "Result": f"{PR}; #69 merged"}], "has_more": False}], {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 1)
        self.assertIn("AMBIGUOUS     ORD-4  o/r#68 AMBIGUOUS", out)
        self.assertNotIn("1 CONFIRMED", out)

    def test_listed_lines_are_never_confirmed_and_gh_is_not_asked(self):
        for text in (f"{PR} un-merged", f"~~{PR} merged~~", f"{PR} merged once CI passes",
                     f"{PR} merged if green", f"Both merged: {PR} (fix), 69 (tests)"):
            subprocess.run = gh_says({})
            row = mcc.check([{"Order ID": "1", "Result": text}])[0]
            self.assertEqual(row["verdict"], "AMBIGUOUS", text)
            self.assertEqual(subprocess.run.asked, [], text)

    def test_the_listed_line_is_printed(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "3", "Result": f"Both merged: {PR} (fix), 69 (tests)"}], "has_more": False}], {})
        self.assertEqual(rc, 1)
        self.assertIn("69 (tests)", out)

    def test_wrong_version_in_the_colon_form_is_red(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "2", "Result": f"{PR} merged, head: deadbee1"}], "has_more": False}], {"o/r#68": MERGED_OK})
        self.assertEqual(rc, 1)
        self.assertIn("SHA-MISMATCH", out)

    def test_one_plain_line_does_not_hide_a_listed_one(self):
        subprocess.run = gh_says({"o/r#68": MERGED_OK})
        for text in (f"{PR} merged<br />PR 69 and {PR} merged", f"PR 69 and {PR} merged<br />{PR} merged"):
            row = mcc.check([{"Order ID": "1", "Result": text}])[0]
            self.assertEqual(row["verdict"], "AMBIGUOUS", text)

    def test_gh_stderr_is_trimmed_to_its_first_line(self):
        subprocess.run = gh_says({"o/r#68": ("err", "first line\nsecond line with more")})
        state, how = mcc.gh_pr("o/r", 68, 1)
        self.assertIsNone(state)
        self.assertEqual(how, "gh: first line")

    def test_token_shapes_are_masked_in_gh_stderr(self):
        # Codex 7697530960: never echo a token shape. Built in pieces so no scanner sees one here.
        fakes = ["gh" + "p_" + "A1b2" * 9, "gh" + "s_" + "z9" * 18, "github" + "_pat_" + "x_Y1" * 10]
        for fake in fakes:
            subprocess.run = gh_says({"o/r#68": ("err", f"HTTP 401: bad credentials {fake} used")})
            state, how = mcc.gh_pr("o/r", 68, 1)
            self.assertIsNone(state)
            self.assertNotIn(fake, how)
            self.assertIn("[token]", how)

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
            {"results": [{"Order ID": "1", "Result": f"{PR} merged"}], "has_more": False, "start_cursor": "c1"})
        self.assertIn("appears twice", err)

    def test_missing_first_page_is_refused(self):
        # Codex NEEDS_WORK 7697390609: a set with page 1 missing must not pass.
        page2 = {"results": [{"Order ID": "2", "Result": f"{PR} merged"}], "has_more": True,
                 "next_cursor": "c2", "start_cursor": "c1"}
        page3 = {"results": [{"Order ID": "3", "Result": f"{PR} merged"}], "has_more": False,
                 "start_cursor": "c2"}
        self.assertIn("first page is missing", self.refused(page2, page3))
        self.assertIn("first page is missing", self.refused(dict(page3, has_more=False)))
        # pages saved without start cursors cannot show they follow page 1
        bare2 = {k: v for k, v in page2.items() if k != "start_cursor"}
        bare3 = {k: v for k, v in page3.items() if k != "start_cursor"}
        self.assertIn("no start_cursor", self.refused(bare2, bare3))

    def test_middle_page_without_start_cursor_is_refused(self):
        # Codex 7697627839: only the middle page's start_cursor stripped
        row = lambda n: {"Order ID": str(n), "Result": f"{PR} merged"}
        pages = ({"results": [row(1)], "has_more": True, "next_cursor": "c1"},
                 {"results": [row(2)], "has_more": True, "next_cursor": "c2"},
                 {"results": [row(3)], "has_more": False, "start_cursor": "c2"})
        self.assertIn("page 2 has no start_cursor", self.refused(*pages))

    def test_malformed_rows_exit_2(self):
        self.assertIn("not a row object", self.refused({"results": ["just text"]}))
        self.assertIn("Result is not text", self.refused({"results": [{"Order ID": "1", "Result": {"x": 1}}]}))
        self.assertIn("no Order ID or url", self.refused({"results": [{"Result": f"{PR} merged"}]}))
        self.assertIn("not a JSON object", self.refused(7))

    def test_empty_and_bad_input(self):
        self.assertEqual(self.run_main([{"results": []}], {})[0], 2)
        self.assertEqual(self.run_main(["not json"], {})[0], 2)

    def test_row_reader_is_done_proof_checks_own(self):
        # One reader for both tools: the function that runs lives in done-proof-check.
        reader = mcc._row_reader()
        self.assertEqual(os.path.basename(reader.__code__.co_filename), "done-proof-check")
        with open(os.path.join(HERE, "merge-claim-check"), encoding="utf-8") as fh:
            self.assertFalse("appears twice" in fh.read())  # no second copy of the rules

    def test_missing_row_reader_exits_2_and_reads_no_row(self):
        # merge-claim-check alone in a folder cannot read rows: exit 2, never a pass.
        with tempfile.TemporaryDirectory() as d:
            alone = os.path.join(d, "merge-claim-check")
            shutil.copy(os.path.join(HERE, "merge-claim-check"), alone)
            loader = importlib.machinery.SourceFileLoader("mcc_alone", alone)
            mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("mcc_alone", loader))
            sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
            try:
                loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = before
            page = os.path.join(d, "page.json")
            with open(page, "w", encoding="utf-8") as fh:
                json.dump({"results": [{"Order ID": "1", "Result": f"{PR} merged"}], "has_more": False}, fh)
            subprocess.run = gh_says({"o/r#68": MERGED_OK})
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = mod.main([page])
        self.assertEqual(rc, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("row reader", err.getvalue())
        self.assertIn("could not be loaded", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
