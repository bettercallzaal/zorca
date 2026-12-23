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

    def test_future_negated_and_conditional_wording_is_not_a_claim(self):
        for text in (f"{PR} has not been merged", f"{PR} will be merged by Zaal",
                     f"to be merged {PR}", f"can't be merged {PR}", f"once merged, {PR}",
                     f"{PR} hasn't been merged", f"{PR} has not yet been merged",
                     f"{PR} cannot be merged", f"{PR} won\u2019t be merged", f"{PR} isn't merged",
                     f"{PR} is waiting to be merged", f"{PR} should be merged today",
                     f"{PR} will get merged", f"if merged, {PR} closes it",
                     f"once {PR} is merged, close the row", f"when [{PR}]({PR}) is merged"):
            self.assertEqual(mcc.claims_in(text), [], text)

    def test_real_claims_survive_the_wider_negation(self):
        for text in (f"{PR} was merged", f"{PR} has been merged", f"{PR} is merged",
                     f"{PR} got merged", f"once graded, {PR} merged",
                     f"when Zaal said go, {PR} merged", f"{PR}: CI could not run, merged anyway",
                     f"{PR} will not change again; merged"):
            self.assertEqual(len(mcc.claims_in(text)), 1, text)

    def test_merged_on_another_line_is_not_a_claim_for_this_pr(self):
        # Results stack lines; "merged" on one line says nothing about a PR on another.
        self.assertEqual(mcc.claims_in(f"PR opened: {PR}<br />Older line: #12 merged."), [])

    def test_line_order_does_not_matter(self):
        # Newest line on top, as real rows are written: every line is read.
        top = f"[W5] CLOSE: {PR} MERGED<br />[W1] Stays Needs check."
        self.assertEqual(len(mcc.claims_in(top)), 1)

    def test_neighbour_merged_does_not_leak(self):
        # Shapes seen on real rows: "#496 MERGED (head ...), #497 OPEN" and
        # "#56 MERGED (head ...); #53 CLOSED". Only the merged PRs are claims.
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

    def test_bare_pr_number_ends_the_stretch(self):
        # Codex NEEDS_WORK 7697390609: "pull/68; #69 merged" must not credit 68.
        for text in (f"{PR}; #69 merged", f"{PR}, PR 69 merged", f"{PR} and PR #69 merged at abc1234",
                     # Codex 7697627839: no space after the link
                     f"{PR};#69 merged", f"{PR},#69 merged", f"{PR}#69 merged", f"{PR}/files;#69 merged",
                     f"{PR}#issuecomment-1;#69 merged", f"{PR};other/repo#68 merged"):
            c = mcc.claims_in(text)
            self.assertEqual([(x[1], x[4]) for x in c], [(68, True)], text)
            self.assertIsNone(c[0][2], text)
        # the same before the link: "#69 merged; pull/68"
        self.assertEqual([x[4] for x in mcc.claims_in(f"#69 merged; {PR}")], [True])
        # its own number is not another PR
        self.assertEqual([(x[1], x[4]) for x in mcc.claims_in(f"{PR} (#68) merged")], [(68, False)])
        # its own state word comes first, so the later number does not matter
        self.assertEqual([x[4] for x in mcc.claims_in(f"{PR} merged; #69 open")], [False])
        self.assertEqual(mcc.claims_in(f"{PR} open; #69 merged"), [])

    def test_same_number_in_another_repo_is_another_pr(self):
        # Codex NEEDS_WORK 7697530960: "other/repo#68 merged" must not credit o/r 68.
        self.assertEqual([x[4] for x in mcc.claims_in(f"{PR}; other/repo#68 merged")], [True])
        self.assertEqual([x[4] for x in mcc.claims_in(f"other/repo#68 merged; {PR}")], [True])
        # its own repo and number is the same PR
        self.assertEqual([x[4] for x in mcc.claims_in(f"{PR} (o/r#68) merged")], [False])

    def test_every_pr_in_a_list_is_judged(self):
        both = [(68, False), (69, False)]
        for text in (f"{PR} and {PR2} merged", f"{PR}, {PR2} merged", f"{PR} + {PR2} are both merged",
                     f"Merged: {PR}, {PR2}", f"[#68]({PR}) and [#69]({PR2}) merged"):
            self.assertEqual(read(text), both, text)
        # a bare number in the list cannot be looked up, so it is flagged
        self.assertEqual(read(f"#68 and {PR2} merged"), [(68, True), (69, False)])
        self.assertEqual(read(f"o/r#70, #68 and {PR2} merged"), [(68, True), (69, False), (70, True)])
        for text in (f"once {PR} and {PR2} are merged", f"{PR} and {PR2} not merged"):
            self.assertEqual(read(text), [], text)
        # a member with its own state is not given the other's claim
        self.assertEqual(read(f"Merged: {PR}, {PR2} open"), [(68, False)])

    def test_merged_after_another_state_word_or_on_the_next_line(self):
        self.assertEqual(read(f"{PR} opened Monday, merged Tuesday"), [(68, False)])
        self.assertEqual(read(f"{PR} open Monday; merged Tuesday"), [(68, False)])
        for text in (f"{PR}\nmerged Tuesday", f"{PR} opened Monday<br />Merged Tuesday"):
            self.assertEqual(read(text), [(68, True)], text)
        for text in (f"{PR}\nnot merged", f"{PR}\n{PR2} is open", f"{PR} open; merged origin/main in"):
            self.assertEqual(read(text), [], text)

    def test_sha_after_as_in_capitals_or_short(self):
        for text, sha in ((f"{PR} merged as deadbeef1", "deadbeef1"), (f"{PR} merged at DEADBEEF1", "deadbeef1"),
                          (f"{PR} Merged At dead1", "dead1"), (f"{PR} merged as commit `ab12`", "ab12"),
                          (f"{PR} merged, head 1234", "1234")):
            self.assertEqual(mcc.claims_in(text)[0][2], sha, text)
        for text in (f"{PR} merged at 2026-12-14", f"{PR} merged at 1400", f"{PR} merged as a fix"):
            self.assertIsNone(mcc.claims_in(text)[0][2], text)

    def test_named_branch_is_read(self):
        for text, branch in ((f"{PR} merged into main", "main"), (f"{PR} merged to `Master`", "master"),
                             (f"{PR} merged at 0170a8e6 into origin/main.", "main"),
                             (f"Merged into release/2: {PR}", "release/2"),
                             (f"{PR} merged into one commit", None), (f"{PR} merged to unblock it", None)):
            self.assertEqual(mcc.claims_in(text)[0][5], branch, text)

    def test_honest_wording_from_the_dec_23_review_is_not_a_claim(self):
        for text in (f"Is {PR} merged?", f"{PR} merged?", f"- Has [{PR}]({PR}) been merged yet?",
                     f"after {PR} is merged", f"{PR} will be reviewed and merged",
                     f"{PR} will probably be merged", f"{PR} is **not** merged", f"{PR} is not **merged**",
                     f"{PR} merged: no", f"{PR} **Merged:** no.", f"{PR} closed without being merged",
                     f"{PR} open, not reviewed or merged"):
            self.assertEqual(mcc.claims_in(text), [], text)
        for text in (f"{PR} merged? yes", f"{PR} merged: no conflicts", f"{PR} merged (why is CI red?)",
                     f"Is CI green? {PR} merged.", f"{PR} merged; CI will be rerun and watched"):
            self.assertEqual(read(text), [(68, False)], text)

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

    def test_open_first_of_a_list_is_red(self):
        rc, out, _ = self.run_main([{"results": [
            {"Order ID": "7", "Result": f"{PR} and {PR2} merged"}], "has_more": False}],
            {"o/r#68": OPEN, "o/r#69": MERGED_OK})
        self.assertEqual(rc, 1)
        self.assertIn("o/r#68 NOT-MERGED", out)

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

    def test_confirmed_only_for_a_line_naming_exactly_one_pr(self):
        # Seat NEEDS_WORK 8002259284: a line naming several PRs is never CONFIRMED.
        answers = {"o/r#68": MERGED_OK, "o/r#69": MERGED_OK}
        for text in (f"[PR 69]({PR2}) (tests) and [PR 68]({PR}) (fix) merged",
                     f"{PR}; PRs 69 merged", f"{PR} waits, PR 69 merged<br />x", f"{PR} merged; #69 open",
                     f"{PR} merged, see repo#69", f"{PR} merged, after pull request 69",
                     f"{PR} and {PR2} merged", f"{PR} merged; PRs 68, 70 next"):
            subprocess.run = gh_says(answers)
            row = mcc.check([{"Order ID": "1", "Result": text}])[0]
            self.assertNotIn("CONFIRMED", [c["verdict"] for c in row["claims"]], text)
        # one PR, however often and however it is written
        for text in (f"{PR} merged", f"[PR 68]({PR}) merged", f"[#68]({PR}) (o/r#68, PR#68, r#68) merged",
                     f"{PR} merged<br />PR 69 is open"):
            subprocess.run = gh_says(answers)
            row = mcc.check([{"Order ID": "1", "Result": text}])[0]
            self.assertEqual(row["verdict"], "CONFIRMED", text)

    def test_one_pr_line_does_not_hide_a_later_line_naming_two(self):
        subprocess.run = gh_says({"o/r#68": MERGED_OK})
        for text in (f"{PR} merged<br />PR 69 and {PR} merged", f"PR 69 and {PR} merged<br />{PR} merged"):
            row = mcc.check([{"Order ID": "1", "Result": text}])[0]
            self.assertEqual(row["verdict"], "AMBIGUOUS", text)

    def test_the_other_verdicts_stand_on_a_line_naming_two(self):
        subprocess.run = gh_says({"o/r#68": OPEN, "o/r#69": MERGED_OK})
        row = mcc.check([{"Order ID": "1", "Result": f"{PR} and {PR2} merged"}])[0]
        self.assertEqual([c["verdict"] for c in row["claims"]], ["NOT-MERGED", "AMBIGUOUS"])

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


if __name__ == "__main__":
    unittest.main(verbosity=1)
