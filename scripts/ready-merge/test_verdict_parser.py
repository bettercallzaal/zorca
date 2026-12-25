#!/usr/bin/env python3
"""Offline unit tests for scripts/ready-merge/verdict_parser.py.

Supports `--against FILE` for red-control verification.
"""
import importlib.machinery
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "verdict_parser.py")
H1 = "a" * 40
H2 = "b" * 40


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("verdict_parser_ut", path)
    spec = importlib.util.spec_from_loader("verdict_parser_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


vp = None


class VerdictParserTests(unittest.TestCase):
    def test_accepts_both_canonical_40_char_forms(self):
        c1 = [{"body": f"Seat evaluator verdict (read-only code review), head {H1}: **CLEAN**\n\nAll good."}]
        self.assertEqual(vp.classify_pr_verdict(c1, H1), ("CLEAN", True, H1))

        c2 = [{"body": f"VERDICT: CLEAN at {H1} (Codex read-only, ORD-1135)\n\nReserved: none"}]
        self.assertEqual(vp.classify_pr_verdict(c2, H1), ("CLEAN", True, H1))

    def test_rejects_short_sha_prefix_as_not_pinned(self):
        c = [{"body": f"VERDICT: CLEAN at {H1[:8]} (Codex read-only, standing grader ORD-1135)\n"}]
        status, pinned, sha = vp.classify_pr_verdict(c, H1)
        self.assertEqual(status, "SHORT_SHA_CLEAN")
        self.assertFalse(pinned)
        self.assertEqual(sha, H1[:8])

    def test_ignores_second_opinion_and_body_mentions_and_tracks_newest(self):
        comments = [
            {"body": f"Seat evaluator verdict (read-only), head {H1}: **CLEAN**\n"},
            {"body": f"Mac second-opinion verdict (Codex, not a gate), head {H1}: **NEEDS_WORK**\n"},
        ]
        self.assertEqual(vp.classify_pr_verdict(comments, H1), ("CLEAN", True, H1))

        comments2 = [
            {"body": f"Seat evaluator verdict (read-only), head {H1}: **CLEAN**\n"},
            {"body": f"VERDICT: NEEDS_WORK at {H1} (Codex)\n"},
        ]
        self.assertEqual(vp.classify_pr_verdict(comments2, H1), ("NEEDS_WORK", True, H1))

        body_only = [{"body": f"Discussion note\nVERDICT: CLEAN at {H1}\n"}]
        self.assertEqual(vp.classify_pr_verdict(body_only, H1), ("UNGRADED", False, None))

        stale = [{"body": f"VERDICT: CLEAN at {H2}\n"}]
        self.assertEqual(vp.classify_pr_verdict(stale, H1), ("STALE_GRADE", False, H2))

    def test_a_verdict_that_does_not_say_clean_is_never_clean(self):
        seat = f"Seat evaluator verdict (Codex, read-only), head {H1}: "
        clean = {"body": seat + "**CLEAN**\n"}
        for bad in (seat + "NOT **CLEAN** - **NEEDS_WORK**", seat + "NOT CLEAN", seat + "not yet: CLEAN", seat + "**CLEAN**\\n\\nx",
                    seat + "**CLEAN** for the docs, **NEEDS_WORK** for the code", seat + "pending",
                    f"Seat evaluator verdict withdrawn, head {H1}: **CLEAN**",
                    f"Seat evaluator verdict (x), head {H1[:8]}: NOT **CLEAN**",
                    f"VERDICT: NOT CLEAN at {H1}", f"VERDICT: HOLD at {H1}"):
            for comments in ([{"body": bad}], [clean, {"body": bad}]):  # an older CLEAN does not stand behind it
                status, pinned, _ = vp.classify_pr_verdict(comments, H1)
                self.assertEqual((status, pinned), ("UNREADABLE", False), bad)
            self.assertEqual(vp.classify_pr_verdict([{"body": bad}, clean], H1), ("CLEAN", True, H1), bad)
        self.assertEqual(vp.classify_pr_verdict([{"body": seat.replace(H1, H2) + "NOT **CLEAN**"}], H1)[0], "STALE_GRADE")

    def test_reads_a_re_verdict(self):
        clean = {"body": f"Seat evaluator verdict (x), head {H1}: **CLEAN**\n"}
        again = f"Seat evaluator re-verdict 2 of 2 today (x), head {H1}: "
        self.assertEqual(vp.classify_pr_verdict([clean, {"body": again + "**NEEDS_WORK** (security)"}], H1), ("NEEDS_WORK", True, H1))
        for good in ("**CLEAN**", "**CLEAN**.", "**CLEAN** (docs only)", "**CLEAN**. The NEEDS_WORK blocker is fixed."):
            self.assertEqual(vp.classify_pr_verdict([{"body": again + good}], H1), ("CLEAN", True, H1), good)

    def test_an_unbolded_clean_re_verdict_does_not_override_needs_work(self):
        bad = {"body": f"Seat evaluator verdict (x), head {H1}: **NEEDS_WORK**"}
        for word in ("CLEAN", "**CLEAN", "CLEAN**"):
            again = {"body": f"Seat evaluator re-verdict (x), head {H1}: {word}"}
            self.assertEqual(vp.classify_pr_verdict([bad, again], H1), ("NEEDS_WORK", True, H1), word)

    def test_parse_dry_run_output_pass_flags_and_refused(self):
        p = vp.parse_dry_run_output(0, "DRY RUN: every pre-merge gate passed, so a real run would merge here.")
        self.assertEqual(p["status"], "PASS")

        f = vp.parse_dry_run_output(
            1,
            "REFUSED: this PR removes NOTHING; 1 path(s) only shrink: README.md.\n  --allow-shrink README.md\n",
        )
        self.assertEqual(f["status"], "NEEDS_FLAGS")
        self.assertEqual(f["flags"], ["--allow-shrink README.md"])

        m = vp.parse_dry_run_output(0, "ALREADY MERGED by bettercallzaal at 2026-12-10T20:18:42Z.")
        self.assertEqual(m["status"], "ALREADY_MERGED")

        r = vp.parse_dry_run_output(1, "REFUSED: base is dev, not main.")
        self.assertEqual(r["status"], "REFUSED")
        self.assertIn("base is dev", r["reason"])

    def test_extract_superseded_prs(self):
        self.assertEqual(
            vp.extract_superseded_prs("Clean squash (supersedes #272 and #271; also replaces #5)."),
            [5, 271, 272],
        )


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
    vp = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
