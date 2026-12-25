"""Tests for zm. Run: python3 test_zm.py
Synthetic PRs only: GitHub and every zao-merge call are faked, so nothing is read or merged.
The verdict readers (zao-merge, zao-merge-ready) and the batch runner (zao-merge-go) are the real ones.
ZM_PATH points the suite at another zm (the red controls use this)."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    ld = importlib.machinery.SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ld))
    ld.exec_module(mod)
    return mod


import sys  # noqa: E402
sys.path.insert(0, HERE)
ZM = load("zm", os.environ.get("ZM_PATH") or os.path.join(HERE, "zm"))
GATE = load("zao_merge", ZM.find_tool("zao-merge"))
READY = load("zao_merge_ready", ZM.find_tool("zao-merge-ready"))
ME = GATE.VERDICT_LOGIN
H, H2 = "a1b2c3d4e5" * 4, "f0e1d2c3b4" * 4
AT_HEAD = "NEEDS_WORK at this head: "
STANDS = "a standing no, cleared only by a later exact CLEAN at the live head from "
NO = (AT_HEAD, STANDS)  # either reason


def verdict(word="CLEAN", head=H, who="Codex, fresh context", lane="codex-w1"):
    return (ME, "Seat evaluator verdict (%s), head %s: **%s**\n\nGrading lane: %s\n" % (who, head, word, lane))


CLAUDE = verdict(who="Claude Opus", lane="w2")


def check(name="test", conclusion="SUCCESS", status="COMPLETED"):
    return {"name": name, "status": status, "conclusion": conclusion}


def pr(**kw):
    p = {"number": 1, "title": "Docs: tidy the readme", "state": "OPEN", "isDraft": False, "baseRefName": "main", "headRefOid": H,
         "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "labels": [], "body": "Author lane: desktop\n",
         "statusCheckRollup": [check()], "files": [{"path": "README.md"}], "changedFiles": 1}
    p.update(kw)
    return p


class FakeGitHub:
    def __init__(self, prs, comments=None, workflows=True, diff="+hello\n"):
        self.prs = {("o/r", p["number"]): p for p in prs}
        self.notes = comments if comments is not None else {n: [verdict()] for _r, n in self.prs}
        self.workflows, self.text, self.reads = workflows, diff, 0

    def open_prs(self, repos=()):
        return sorted(self.prs)

    def pr(self, repo, number):
        self.reads += 1
        return self.prs[(repo, number)]

    def comments(self, repo, number):
        got = self.notes.get(number, [])
        if isinstance(got, Exception):
            raise got
        return got

    def has_workflows(self, repo):
        return self.workflows

    def diff(self, repo, number):
        return self.text


class Runner:
    """Stands in for every zao-merge and gh call the batch runner makes."""

    def __init__(self, refuse=()):
        self.calls, self.refuse = [], refuse

    def __call__(self, cmd, timeout=360):
        self.calls.append(list(cmd))
        if cmd[0] == "gh" and "state," in cmd[-1]:  # the read after a merge command that did not exit 0
            return 0, '{"state": "OPEN", "mergedAt": null, "mergeCommit": null, "headRefOid": "%s"}' % H, ""
        if cmd[0] == "gh":
            return 0, '{"mergeCommit": {"oid": "%s"}, "body": ""}' % H2, ""
        if "--verify-main-only" in cmd:
            return 0, "MAIN-GREEN: main at %s" % H2[:8], ""
        if "--dry-run" in cmd:
            return (2, "REFUSED: base is red", "") if int(cmd[2]) in self.refuse else \
                (0, "DRY RUN: every pre-merge gate passed", "")
        return 0, "merged", ""

    def merges(self):
        return [c for c in self.calls if c[0] == "zao-merge" and "--dry-run" not in c and "--verify-main-only" not in c]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.batch = load("zao_merge_all", os.path.join(HERE, "zao-merge-all"))
        self.batch.HOLD_FILE = os.path.join(tmp, "hold.txt")
        self.write(self.batch.HOLD_FILE, "# none\n")
        self.asked = []

    @staticmethod
    def write(path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def zm(self, gh, *flags, answer="y", agent=False, tty=True, runner=None, on_ask=None, clear=None):
        self.runner = runner or Runner()

        def ask(q):
            self.asked.append(q)
            if on_ask:
                on_ask()
            if isinstance(answer, BaseException):
                raise answer
            return answer
        deps = {"batch": self.batch, "gate": GATE, "ready": READY, "gh": gh, "runner": self.runner, "ask": ask,
                "agent": lambda: agent, "tty": lambda: tty,
                "clear": clear or (lambda: None)}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ZM.main(["merge", *flags], deps)
        return rc, out.getvalue() + err.getvalue()

    def skipped(self, gh, reason, **kw):
        """The PR is skipped with this reason, nobody is asked and nothing merges."""
        rc, out = self.zm(gh, **kw)
        self.assertIn("SKIP   o/r#1", out)
        self.assertTrue(any(r in out for r in ([reason] if isinstance(reason, str) else reason)), (reason, out))
        self.assertEqual((self.runner.merges(), self.asked), ([], []), out)
        return rc, out


class Merging(Base):
    def test_control_a_ready_pr_merges_once_at_its_exact_head_after_one_question(self):
        rc, out = self.zm(FakeGitHub([pr()]))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.runner.merges(), [["zao-merge", "o/r", "1", "--head", H, "--no-wait-main"]])
        self.assertEqual(self.asked, ["\nMerge these 1? y/n "])
        self.assertIn("TOTAL: 1 merged", out)

    def test_three_ready_prs_ask_only_once(self):
        rc, _ = self.zm(FakeGitHub([pr(number=n) for n in (1, 2, 3)]))
        self.assertEqual((rc, len(self.runner.merges()), len(self.asked)), (0, 3, 1))

    def test_anything_but_yes_merges_nothing(self):
        for answer in ("n", "", "yep", "Y please", EOFError(), KeyboardInterrupt()):
            with self.subTest(answer=repr(answer)):
                _, out = self.zm(FakeGitHub([pr()]), answer=answer)
                self.assertEqual(self.runner.merges(), [])
                self.assertIn("Nothing was merged", out)

    def test_dry_run_lists_without_asking_or_merging(self):
        rc, out = self.zm(FakeGitHub([pr(), pr(number=2, isDraft=True)]), "--dry-run")
        self.assertEqual((rc, self.runner.merges(), self.asked), (0, [], []))
        self.assertIn("READY  o/r#1", out)
        self.assertIn(H, out)
        self.assertIn("SKIP   o/r#2  draft", out)

    def test_agent_session_and_missing_terminal_are_refused_before_any_read(self):
        for kw in ({"agent": True}, {"tty": False}):
            with self.subTest(**kw):
                gh = FakeGitHub([pr()])
                rc, _ = self.zm(gh, **kw)
                self.assertEqual((rc, gh.reads, self.runner.calls, self.asked), (2, 0, [], []))

    def test_a_pr_zao_merge_itself_refuses_is_skipped_with_its_reason(self):
        rc, out = self.zm(FakeGitHub([pr(), pr(number=2)]), runner=Runner(refuse=(1,)))
        self.assertIn("SKIP   o/r#1  zao-merge: REFUSED: base is red", out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["2"])

    def test_a_merge_that_times_out_is_named_unknown_and_stops_the_batch(self):
        class Slow(Runner):
            def __call__(self, cmd, timeout=360):
                if cmd[0] == "zao-merge" and cmd[2] == "2" and "--dry-run" not in cmd and "--verify-main-only" not in cmd:
                    self.calls.append(list(cmd))
                    raise subprocess.TimeoutExpired(cmd, timeout)
                return super().__call__(cmd, timeout)

        rc, out = self.zm(FakeGitHub([pr(), pr(number=2), pr(number=3)]), runner=Slow())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1", "2"], out)  # 3 is never tried
        self.assertIn("TOTAL: 1 merged, 0 not merged, 1 unknown, 1 not tried, 0 skipped. UNKNOWN: o/r#2, the merge command timed out", out)
        self.assertIn("MAIN-GREEN", out)  # the merge before it is still checked

    def test_zao_merge_saying_merge_state_unknown_is_unknown_and_stops_the_batch(self):
        """zao-merge's own gh call times out: exit 3, MERGE STATE UNKNOWN, GitHub still shows the PR open."""
        class Unsure(Runner):
            def __call__(self, cmd, timeout=360):
                if cmd[0] == "zao-merge" and cmd[2] == "2" and "--dry-run" not in cmd and "--verify-main-only" not in cmd:
                    self.calls.append(list(cmd))
                    return 3, "merging...\n" + "x" * 400, "MERGE STATE UNKNOWN: gh pr merge timed out after 120s"
                if cmd[:3] == ["gh", "pr", "view"] and "2" in cmd and "state" in " ".join(cmd):
                    self.calls.append(list(cmd))
                    return 0, '{"state": "OPEN", "mergedAt": null, "mergeCommit": null, "headRefOid": "%s"}' % H, ""
                return super().__call__(cmd, timeout)

        rc, out = self.zm(FakeGitHub([pr(), pr(number=2), pr(number=3)]), runner=Unsure())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1", "2"], out)  # 3 is never tried
        self.assertIn("TOTAL: 1 merged, 0 not merged, 1 unknown, 1 not tried, 0 skipped. UNKNOWN: o/r#2, zao-merge exited 3", out)
        self.assertIn("MERGE-UNKNOWN  o/r#2", out)
        self.assertNotIn("MERGE-FAILED", out)

    def test_a_merge_zao_merge_refuses_is_counted_not_merged_and_the_batch_goes_on(self):
        class Refuses(Runner):
            def __call__(self, cmd, timeout=360):
                if cmd[0] == "zao-merge" and cmd[2] == "2" and "--dry-run" not in cmd and "--verify-main-only" not in cmd:
                    self.calls.append(list(cmd))
                    return 2, "REFUSED: head moved", ""
                if cmd[:3] == ["gh", "pr", "view"] and "2" in cmd and "state" in " ".join(cmd):
                    return 0, '{"state": "OPEN", "mergedAt": null, "mergeCommit": null, "headRefOid": "%s"}' % H, ""
                return super().__call__(cmd, timeout)

        rc, out = self.zm(FakeGitHub([pr(), pr(number=2), pr(number=3)]), runner=Refuses())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1", "2", "3"], out)
        self.assertIn("TOTAL: 2 merged, 1 not merged, 0 unknown, 0 not tried, 0 skipped.", out)

    def test_unreadable_pr_list_refuses(self):
        gh = FakeGitHub([pr()])
        gh.open_prs = lambda repos=(): (_ for _ in ()).throw(ZM.ReadError("search failed"))
        rc, out = self.zm(gh)
        self.assertEqual((rc, self.runner.calls), (2, []))
        self.assertIn("search failed", out)


class TypedAhead(Base):
    def test_a_y_typed_before_the_question_does_not_merge(self):
        keys = ["y"]  # pressed while the list was still being read

        def ask(_q):
            return keys.pop(0) if keys else ""
        deps = {"batch": self.batch, "gate": GATE, "ready": READY, "gh": FakeGitHub([pr()]), "runner": Runner(),
                "ask": ask, "agent": lambda: False, "tty": lambda: True, "clear": keys.clear}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ZM.main(["merge"], deps)
        self.assertEqual(deps["runner"].merges(), [], out.getvalue())
        self.assertIn("Nothing was merged", out.getvalue())

    def test_keys_are_cleared_once_right_before_the_question(self):
        order = []
        self.zm(FakeGitHub([pr()]), clear=lambda: order.append("clear"), on_ask=lambda: order.append("ask"))
        self.assertEqual(order, ["clear", "ask"])

    def test_keys_that_cannot_be_cleared_refuse_without_asking(self):
        def broken():
            raise OSError("no console")
        rc, out = self.zm(FakeGitHub([pr()]), clear=broken)
        self.assertEqual((rc, self.asked, self.runner.merges()), (2, [], []), out)
        self.assertIn("cannot clear the keys", out)

    def test_windows_reads_off_every_waiting_key(self):
        keys = list("y\r")
        fake = types.SimpleNamespace(kbhit=lambda: bool(keys), getwch=lambda: keys.pop(0))
        with mock.patch.dict(sys.modules, {"msvcrt": fake}):
            ZM.clear_typed_ahead("nt")
        self.assertEqual(keys, [])

    def test_mac_flushes_the_terminal_input(self):
        calls, stream = [], object()
        fake = types.SimpleNamespace(TCIFLUSH=7, tcflush=lambda s, q: calls.append((s, q)))
        with mock.patch.dict(sys.modules, {"termios": fake}):
            ZM.clear_typed_ahead("posix", stream)
        self.assertEqual(calls, [(stream, 7)])


class Target(Base):
    def test_a_pr_not_aimed_at_main_is_never_ready(self):
        for base, said in (("feature/x", "aimed at feature/x"), ("Main", "aimed at Main"), ("main-old", "aimed at main-old"),
                           ("", "an unknown branch"), (None, "an unknown branch")):
            with self.subTest(base=base):
                self.skipped(FakeGitHub([pr(baseRefName=base)]), said)
        self.assertIn("baseRefName", ZM.PR_FIELDS.split(","))

    def test_control_the_branches_zao_merge_accepts(self):
        for base in GATE.INTEGRATION:
            with self.subTest(base=base):
                self.zm(FakeGitHub([pr(baseRefName=base)]))
                self.assertEqual(len(self.runner.merges()), 1)


class AfterTheYes(Base):
    def change(self, reason, **kw):
        gh = FakeGitHub([pr()])

        def act():
            if "comments" in kw:
                gh.notes[1] = kw["comments"]
            if "hold" in kw:
                self.write(self.batch.HOLD_FILE, kw["hold"])
            gh.prs[("o/r", 1)] = pr(**kw.get("pr", {}))
        rc, out = self.zm(gh, on_ask=act)
        self.assertEqual((rc, self.runner.merges()), (1, []), out)
        self.assertIn(reason, out)

    def test_moved_head_even_one_already_graded(self):
        self.change("the head moved", pr={"headRefOid": H2}, comments=[verdict(), verdict(head=H2)])

    def test_new_needs_work(self):
        self.change("NEEDS_WORK", comments=[verdict(), verdict("NEEDS_WORK")])

    def test_new_hold(self):
        self.change("on the hold list", hold="o/r#1\n")

    def test_new_target_branch(self):
        self.change("aimed at stack/a", pr={"baseRefName": "stack/a"})

    def test_check_turned_red(self):
        self.change("checks not green", pr={"statusCheckRollup": [check(conclusion="FAILURE")]})


class Holds(Base):
    def test_drafts_titles_labels_and_waits(self):
        for kw, reason in (({"isDraft": True}, "draft"), ({"isDraft": None}, "draft"),
                           ({"title": "HOLD: x"}, "held by its title"), ({"title": "[HOLD] x"}, "held by its title"),
                           ({"title": "WIP x"}, "held by its title"), ({"title": "x (do not merge)"}, "held by its title"),
                           ({"labels": [{"name": "Hold"}]}, "held by a label"),
                           ({"labels": [{"name": "do-not-merge"}]}, "held by a label"),
                           ({"body": "Author lane: desktop\nWaits on: #12\n"}, "waits on #12"),
                           ({"latestReviews": [{"state": "CHANGES_REQUESTED"}]}, "review asks for changes"),
                           ({"state": "CLOSED"}, "not open")):
            with self.subTest(**kw):
                self.skipped(FakeGitHub([pr(**kw)]), reason)

    def test_holds_written_other_ways(self):
        for title in ("feat: x [HOLD]", "fix: thing (WIP)", "feat: x - on hold", "[do-not-merge] x", "DO-NOT-MERGE x",
                      "feat: HOLD until Monday", "x (hold for art)", "x - hold", "Don't merge: x", "dont merge yet",
                      "Don\u2019t merge x", "DNM: x", "Draft: x", "[Draft] x", "[blocked] x", "Not ready: x", "PAUSED: x",
                      "x, holding for review", "x - waiting on art", "Do not merge without Zaal's go on pricing", "Needs Zaal go before merge",
                      "hold this one", "x [draft] y", "feat HOLD now", "Work in progress: x", "Draft PR: x", "Holding: x",
                      "Awaiting Zaal: x", "x, awaiting art", "Postponed: x", "Don't land this", "Not for merge", "x (not to be merged)"):
            with self.subTest(title=title):
                self.skipped(FakeGitHub([pr(title=title)]), "held by its title")
        for label in ("status: hold", "needs-hold", "do_not_merge", "on_hold", "status/blocked", "DNM", "paused", "needs-zaal", "waiting",
                      "draft", "waiting-on-art", "awaiting-zaal", "postponed", "work-in-progress"):
            with self.subTest(label=label):
                self.skipped(FakeGitHub([pr(labels=[{"name": label}])]), "held by a label")
        for line in ("Waits on: None yet, #5 merging", "Waits on: nothing but #5", "Waits on #5", "- Depends on #5",
                     "**Waits on:** Zaal", "Blocked by: o/r#5", "This one depends on #5 first.",
                     "Waits on: none\nDepends on #5", "Wait for PR 5", "Blocked until Zaal decides", "Stacked on #12",
                     "Needs #5 merged first", "Merge after #5", "Merge once #5 lands", "Rebase on #44 first",
                     "Do not merge without Zaal's go, and not until #5 lands"):
            with self.subTest(line=line):
                self.skipped(FakeGitHub([pr(body="Author lane: desktop\n" + line + "\n")]), "waits on ")

        for line in ("Hold: waiting for Zaal", "Don't merge", "Please do not merge this yet.", "Status: blocked", "**HOLD**",
                     "This PR is not ready", "Paused.", "Hold this one please", "Please hold this", "Status - on hold",
                     "Don't land this yet", "Not for merge.", "Work in progress."):
            with self.subTest(line=line):
                self.skipped(FakeGitHub([pr(body="Author lane: desktop\n" + line + "\n")]), "held by its text: ")

    def test_control_words_that_are_not_holds(self):
        for kw in ({"title": "Flag a pane waiting on Zaal after 5 minutes"}, {"title": "x (do not merge before Zaal's OK)"},
                   {"body": "Author lane: desktop\nDocs only. Do not merge without Zaal's go. No env var.\n"},
                   {"title": "Fix draft emails and pending counts"}, {"title": "Blocked users page"},
                   {"body": "Author lane: desktop\nThe page shows drafts and pending items. It needs a rebuild.\n"},
                   {"title": "Household page"}, {"title": "Flag a pane awaiting Zaal"}, {"title": "Fix grid holding limits"},
                   {"body": "Author lane: desktop\nRebased on #44. The landing page shows progress.\n"}, {"title": "Docs: hold music notes"}, {"labels": [{"name": "unblocked"}]},
                   {"latestReviews": [{"state": "APPROVED"}]},
                   {"body": "Author lane: desktop\nWaits on: none\n"}, {"body": "Author lane: desktop\n**Waits on:** Nothing.\n"}):
            with self.subTest(**kw):
                self.zm(FakeGitHub([pr(**kw)]))
                self.assertEqual(len(self.runner.merges()), 1)

    def test_hold_file_and_flag(self):
        self.write(self.batch.HOLD_FILE, "O/R#1\n")
        self.skipped(FakeGitHub([pr()]), "on the hold list")
        self.write(self.batch.HOLD_FILE, "")
        rc, out = self.zm(FakeGitHub([pr()]), "--hold", "o/r#1")
        self.assertIn("on the hold list", out)
        self.assertEqual(self.runner.merges(), [])

    def test_hold_file_saved_by_windows_tools(self):
        for enc in ("utf-8-sig", "utf-16"):
            with self.subTest(enc=enc):
                with open(self.batch.HOLD_FILE, "wb") as f:
                    f.write("  # held\r\no/r#1\r\n".encode(enc))
                _, out = self.zm(FakeGitHub([pr(), pr(number=2)]))
                self.assertIn("SKIP   o/r#1  on the hold list", out)
                self.assertEqual([c[2] for c in self.runner.merges()], ["2"])

    def test_missing_or_malformed_hold_list_stops_everything(self):
        for entry in ("o/r#9 waiting on art\n", "o/r#01\n", "#12\n", "# none\n  #12 waits on art\n", "# 12\n"):
            self.write(self.batch.HOLD_FILE, entry)
            rc, out = self.zm(FakeGitHub([pr()]))
            self.assertEqual((rc, self.runner.calls), (2, []))
            self.assertIn("is not OWNER/REPO#N", out)
        os.remove(self.batch.HOLD_FILE)
        rc, out = self.zm(FakeGitHub([pr()]))
        self.assertEqual((rc, self.runner.calls), (2, []))
        self.assertIn("no hold list", out)


class Verdicts(Base):
    def verdicts(self, comments, reason, **kw):
        self.skipped(FakeGitHub([pr(**kw)], {1: comments}), reason)

    def test_missing_stale_short_and_off_form(self):
        for comments, reason in (
                ([], "UNGRADED"), ([verdict(head=H2)], "HEAD-MOVED"), ([verdict(head=H[:8])], "MALFORMED"),
                ([verdict(head=H[:39])], "MALFORMED"), ([(ME, "VERDICT: CLEAN at " + H)], "OFF-FORM"),
                ([(ME, verdict()[1].replace("**CLEAN**", "CLEAN"))], "OFF-FORM"),
                ([("stranger", verdict()[1])], "UNGRADED"), ([verdict("NEEDS_WORK")], "NEEDS_WORK")):
            with self.subTest(reason=reason, first=(comments or [("", "")])[0][1][:60]):
                self.verdicts(comments, reason)

    def test_needs_work_beats_a_clean_in_any_order_and_form(self):
        for bad in (verdict("NEEDS_WORK"), (ME, "VERDICT: NEEDS_WORK at " + H[:8]),
                    ("ZAODEVZ", "BUS/1 REVIEW verdict=changes_needed ref=github:o/r#1@" + H)):
            for comments in ([bad, verdict()], [verdict(), bad]):
                with self.subTest(bad=bad[1][:40], first=comments[0] is bad):
                    self.verdicts(comments, NO)

    def test_needs_work_that_names_no_head_blocks_until_a_newer_clean(self):
        for bad in (("ZAODEVZ", "Neon review: **NEEDS_WORK** - two blockers"), ("x", "Reviewer: changes needed"),
                    (ME, "Neon looked at this\n\n**NEEDS_WORK**\n- one"), (ME, "NEEDS_WORK\n\nhead " + H)):
            with self.subTest(bad=bad[1][:40]):
                self.verdicts([verdict(), bad], NO)
        self.verdicts([(ME, "NEEDS_WORK\n\nhead " + H), verdict()], NO)
        self.zm(FakeGitHub([pr()], {1: [("x", "Reviewer: changes needed"), verdict(), CLAUDE]}))
        self.assertEqual(len(self.runner.merges()), 1)

    def test_control_old_head_needs_work_and_a_clean_that_mentions_it_do_not_block(self):
        old = [verdict("NEEDS_WORK", head=H2), verdict(who="Codex, re-check after NEEDS_WORK at %s" % H[:8])]
        self.zm(FakeGitHub([pr()], {1: old}))
        self.assertEqual(self.runner.merges(), [])  # the old no is a no: Codex alone does not clear it
        self.zm(FakeGitHub([pr()], {1: old + [CLAUDE]}))
        self.assertEqual(len(self.runner.merges()), 1)

    def test_a_clean_with_other_words_around_it_is_not_clean(self):
        form = "Seat evaluator verdict (Codex), head %s: %%s\n\nGrading lane: abc\n" % H
        for text in ("NOT **CLEAN** - **NEEDS_WORK**", "NOT **CLEAN**", "**CLEAN** once the blocker is fixed"):
            with self.subTest(text=text):
                self.skipped(FakeGitHub([pr()], {1: [(ME, form % text)]}), "o/r#1  ")
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, form % text)]}), "o/r#1  ")
        self.verdicts([(ME, form % "**CLEAN**" + "\nNEEDS_WORK: two blockers\n")], NO)

    def test_independence(self):
        for nobody in ("UNKNOWN", "none", "TBD"):
            self.verdicts([verdict(lane=nobody)], "no 'Grading lane:' that names a lane")
        self.verdicts([verdict(lane="Desktop")], "graded by its own author lane")
        self.verdicts([verdict()], "no 'Author lane:' line", body="")
        self.verdicts([(ME, verdict()[1].split("\n")[0])], "no 'Grading lane:' that names a lane")

    def test_unreadable_comments_skip_only_that_pr(self):
        gh = FakeGitHub([pr(), pr(number=2)], {1: ZM.ReadError("gh failed"), 2: [verdict()]})
        _, out = self.zm(gh)
        self.assertIn("SKIP   o/r#1  could not be read: gh failed", out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["2"])

    def test_sensitive_changes_need_two_models(self):
        one, two = [verdict()], [verdict(), verdict(who="Claude Opus", lane="w2")]
        same = [verdict(), verdict(who="Codex second run", lane="w2")]
        vague = [verdict(who="Claude Opus"), verdict(who="Codex and Claude", lane="w2")]
        files = {"files": [{"path": "src/lib/WalletButton.tsx"}]}
        own = [verdict(who="Claude Opus", lane="desktop"), verdict()]
        unnamed = [verdict(who="Claude Opus", lane="unknown"), verdict()]
        for comments in (one, same, vague, own, unnamed):
            self.verdicts(comments, "needs CLEAN from two models", **files)
        self.verdicts(one, "needs CLEAN from two models", title="Respect: new rank page")
        self.verdicts(one, "the file list is incomplete", changedFiles=140)
        self.skipped(FakeGitHub([pr(files=[{"path": "index.html"}])], diff="+ await sendTransaction(x)\n"), "code: sendTransaction")
        for code in ('- if (!session.user) return redirect("/login");', "+ requireAuth(req)", "+ authorize(user)"):
            self.skipped(FakeGitHub([pr(title="Update the page")], diff=code + "\n"), "code: ")
        self.skipped(FakeGitHub([pr(files=[{"path": "src/middleware.ts"}])]), "(src/middleware.ts)")
        self.skipped(FakeGitHub([pr()], diff=None), "the diff could not be read")
        self.zm(FakeGitHub([pr(**files)], {1: two}))
        self.assertEqual(len(self.runner.merges()), 1)


class SecurityFindings(Base):
    """One case per wording and form the Dec 21 grade of c8a81bdb merged through."""

    def test_holds_in_text_labels_titles_and_comments(self):
        for line in ("Please wait to merge", "Not safe to merge", "Do not auto-merge", "Merge blocked",
                     "**Merge:** HOLD", "No-merge"):
            with self.subTest(body=line):
                self.skipped(FakeGitHub([pr(body="Author lane: desktop\n" + line + "\n")]), "held by its text: ")
        for label in ("needs-work", "no-merge", "needs-changes", "manual merge"):
            with self.subTest(label=label):
                self.skipped(FakeGitHub([pr(labels=[{"name": label}])]), "held by a label")
        self.skipped(FakeGitHub([pr(title="[no-merge] tidy")]), "held by its title")
        for note in ("HOLD - do not merge", "Please wait to merge this one", "**Merge:** HOLD"):
            with self.subTest(comment=note):
                self.skipped(FakeGitHub([pr()], {1: [verdict(), ("anyone", note)]}), "held by a comment")

    def test_control_not_holds(self):
        old = (ME, "Seat evaluator verdict (Claude), head %s: **NEEDS_WORK**\n\nDo not merge until fixed." % H2)
        # Round 3: Claude's old no is cleared by Claude's CLEAN, not by naming another head.
        for comments, title in (([old, verdict(), CLAUDE], "Docs: x"), ([verdict()], "Fix: no merge conflicts left"),
                                ([verdict(), ("x", "No merge conflicts.")], "Docs: x")):
            with self.subTest(title=title, n=len(comments)):
                self.zm(FakeGitHub([pr(title=title)], {1: comments}))
                self.assertEqual(len(self.runner.merges()), 1)

    def test_a_newer_verdict_with_another_word_blocks(self):
        for bad in ("Seat evaluator verdict (Codex), head %s: **FAIL**" % H, "VERDICT: BLOCK at " + H,
                    "**VERDICT: FAIL at %s**" % H[:8], "Seat evaluator verdict (Codex), head %s: **UNSURE**" % H,
                    "VERDICT: FAIL", "Seat evaluator verdict (Codex): **BLOCK**"):
            with self.subTest(bad=bad[:50]):
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, bad)]}), NO)

    def test_code_needs_codex_and_claude(self):
        files = {"files": [{"path": "src/page.tsx"}]}
        codex = verdict()
        claude = verdict(who="Claude Opus", lane="w2")
        gemini = verdict(who="Gemini", lane="w3")
        for comments in ([claude], [codex], [claude, gemini], [codex, gemini],
                         [codex, verdict(who="Fresh Claude", lane="w2")]):
            with self.subTest(graders=[c[1][:40] for c in comments]):
                self.skipped(FakeGitHub([pr(**files)], {1: comments}), "Codex and Claude")
        money = {"files": [{"path": "src/payment.ts"}]}
        self.skipped(FakeGitHub([pr(**money)], {1: [claude, gemini]}), "Codex and Claude")
        self.zm(FakeGitHub([pr(**files)], {1: [claude, codex]}))
        self.assertEqual(len(self.runner.merges()), 1)
        for path in ("docs/a.txt", "notes/b.md", "bin/zao-merge-test"):
            with self.subTest(path=path):
                self.zm(FakeGitHub([pr(files=[{"path": path}])], {1: [claude]}))
                self.assertEqual(len(self.runner.merges()), 1)

    def test_docs_and_tests_need_a_clean_from_codex_or_claude(self):
        for who in ("Gemini", "a second reader", "fresh-context subagent, Claude"):
            for path in ("README.md", "bin/zao-merge-test"):
                with self.subTest(who=who, path=path):
                    self.skipped(FakeGitHub([pr(files=[{"path": path}])], {1: [verdict(who=who)]}), "Codex or Claude")
        bare = (ME, "Seat evaluator verdict, head %s: **CLEAN**\n\nGrading lane: codex-w1\n" % H)
        self.skipped(FakeGitHub([pr()], {1: [bare]}), "Codex or Claude")

    def test_a_hold_in_the_text_of_a_review(self):
        for state in ("COMMENTED", "APPROVED"):
            for body in ("HOLD - do not merge", "Looks fine.\nPlease wait to merge"):
                with self.subTest(state=state, body=body):
                    review = {"author": {"login": "anyone"}, "state": state, "body": body}
                    self.skipped(FakeGitHub([pr(reviews=[review])]), "held by a review")
        self.zm(FakeGitHub([pr(reviews=[{"author": None, "state": "APPROVED", "body": ""}])]))
        self.assertEqual(len(self.runner.merges()), 1)
        self.assertIn("reviews", ZM.PR_FIELDS.split(","))

    def test_a_later_fail_or_block_in_any_form(self):
        for bad in ("Codex verdict: FAIL", "**FAIL**", "**Fail**", "Re-grade: BLOCKED", "Regrade: **BLOCK**",
                    "Codex re-review: failed", "Result: **FAIL** - two blockers", "Looked again.\n\nThis is a **BLOCK**.",
                    "Claude verdict at %s: BLOCKED" % H[:8], "Grade (Codex): FAILS"):
            with self.subTest(bad=bad):
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, bad)]}), NO)

    def test_a_later_plain_fail_or_block(self):
        for bad in ("FAIL", "BLOCK", "Codex: FAIL", "Verdict: REJECTED", "Fail.", "BLOCKED", "REJECTED",
                    "Claude (fresh context): BLOCK", "Codex - FAIL", "> FAIL", "FAIL - two blockers",
                    "Looked again.\n\nCodex: FAIL", "**REJECTED**",
                    "Looked again, **REJECTED - two blockers**"):
            for login in (ME, "anyone"):
                with self.subTest(bad=bad, login=login):
                    self.skipped(FakeGitHub([pr()], {1: [verdict(), (login, bad)]}), NO)

    def test_control_fail_words_that_are_not_a_verdict(self):
        for note in ("Red control: without the check, three tests fail.", "The build failed once and passed on a rerun.",
                     "The **blocker** from last time is fixed.", "Blocked users page looks right.",
                     "Failed: 0", "FAILED: none.", "Codex: fail closed is what this does.",
                     "Fail-closed behaviour is kept.", "Block-level elements render fine.", "FAIL-closed is kept.",
                     "Codex: fail-closed is kept.", "Verdict: fail-closed is kept.", "Blockers: none", "block.ts reads well.",
                     "The tree was not clean, so I cloned again.", "Cleaned up.", "FAILURE modes are listed."):
            with self.subTest(note=note):
                self.zm(FakeGitHub([pr()], {1: [("x", note), verdict()]} if "verdict" in note else {1: [verdict(), ("x", note)]}))
                self.assertEqual(len(self.runner.merges()), 1)
        # Round 5 turned this one round: it was a control that merged on Codex's CLEAN alone, because the line
        # names Codex. A name in the words no longer says whose no it is, so Claude must clear it too.
        old = ("x", "Codex verdict: FAIL at %s" % H2)
        self.asked = []
        self.skipped(FakeGitHub([pr()], {1: [old, verdict()]}), STANDS + "Claude")
        self.zm(FakeGitHub([pr()], {1: [old, verdict(), CLAUDE]}))
        self.assertEqual(len(self.runner.merges()), 1)


class SaysNo(Base):
    """A plain no after two CLEANs, in every form of the Dec 23 grade of 42885398, and who may clear it."""
    WORDS = ("FAIL", "BLOCK", "BLOCKED", "REJECTED", "NEEDS_WORK", "NOT CLEAN")

    def left_out(self, *comments):
        """True when the PR is skipped for the no."""
        _, out = self.zm(FakeGitHub([pr()], {1: list(comments)}), "--dry-run")
        self.assertEqual(self.runner.merges(), [])
        return AT_HEAD in out or STANDS in out

    def test_every_word_with_every_ending(self):
        for word in self.WORDS:
            for end in ("", " two blockers", " tests are red", ": reason", ":reason", ", two blockers", " - see below", " \u2013 see below", "\u2014see below",
                        " (two blockers)", ". Do not ship.", ".", "!", "; see below"):
                for lead in ("", "Codex: ", "**Claude:** ", "- ", "1. ", "Looked again.\n\nCodex: ", "Verdict: ", "Review: "):
                    self.assertTrue(self.left_out(verdict(), CLAUDE, (ME, lead + word + end)), repr(lead + word + end))

    def test_other_ways_to_say_no(self):
        for text in ("Codex: NOT **CLEAN**", "**NOT CLEAN**", "This is NOT CLEAN.", "Not clean, see below", "_FAIL_ two blockers", "`FAIL`: x",
                     "Codex says FAIL", "Codex FAIL", "Failed on two tests", "Rejected because the tests are red", "Blocked: two gaps",
                     "Codex: failed, two blockers", "Result: NOT CLEAN", "FAIL: 0 of 5 tests pass", "Looked again.\n\nNOT CLEAN"):
            with self.subTest(text=text):
                self.assertTrue(self.left_out(verdict(), CLAUDE, (ME, text)))

    def test_a_no_never_merges_in_a_real_run(self):
        for text in ("NOT CLEAN", "FAIL: reason", "Codex: FAIL. Do not ship."):
            self.skipped(FakeGitHub([pr()], {1: [verdict(), CLAUDE, (ME, text)]}), NO)

    def test_a_number_on_the_line_is_not_another_head(self):
        """The Dec 24 review of d4e15244: a no whose line holds a run number, a date or another commit still blocks."""
        for text in ("NEEDS_WORK: regression since a6cd551, the parser drops rows", "NEEDS_WORK, see CI run 12345678",
                     "Claude: FAIL. The fix in 42885398 did not land here.", "This is NOT CLEAN, found on 20261224",
                     "NEEDS_WORK since a6cd551", "NEEDS_WORK at line 4288539", "NEEDS_WORK at 20261224",
                     "FAIL: what 1234abc changed is still wrong", "NEEDS_WORK, ahead 1234abcd of main",
                     "Claude: FAIL. The fix at 4288539a did not land here.", "FAIL: the bug from head abc1234 is still here",
                     "NEEDS_WORK, look at a6cd551", "NEEDS_WORK at 1234567", "BLOCKED at defaced"):
            with self.subTest(text=text):
                self.assertTrue(self.left_out(verdict(), CLAUDE, (ME, text)))
                self.skipped(FakeGitHub([pr()], {1: [verdict(), CLAUDE, (ME, text)]}), NO)

    def test_a_no_that_names_another_head_in_words_still_needs_its_own_graders_clean(self):
        """Round 3 turned this control round: it used to pass these as history on Claude's CLEAN alone. Naming
        another head no longer clears a no (the words can be read wrong); the same grader's later CLEAN does."""
        for text in ("Codex: NEEDS_WORK at head %s" % H2, "Codex: NEEDS_WORK at %s" % H2[:8], "Codex: FAIL, head `%s`" % H2[:12],
                     "Codex re-grade, head %s: **NEEDS_WORK**" % H2):
            with self.subTest(text=text):
                self.assertTrue(self.left_out((ME, text), CLAUDE))
                self.assertFalse(self.left_out((ME, text), CLAUDE, verdict()))
                self.assertTrue(self.left_out((ME, text.replace(H2, H).replace(H2[:12], H[:12]).replace(H2[:8], H[:8])), CLAUDE))
        self.assertTrue(self.left_out((ME, "Codex: NEEDS_WORK, see run 12345678"), CLAUDE))

    def test_a_no_signed_only_by_a_name_in_its_words_needs_both_graders(self):
        """Round 5 turned these 12 cases round. They used to pass "<name>: <no>" on that one grader's CLEAN.
        The name in the words is a guess (Claude can write "Codex: FAIL"), so Codex and Claude must both clear it."""
        for word in self.WORDS:
            for name, own, other in (("Codex", verdict(), CLAUDE), ("Claude", CLAUDE, verdict())):
                with self.subTest(word=word, name=name):
                    no = (ME, "%s: %s" % (name, word))
                    self.assertTrue(self.left_out(no, other))
                    self.assertTrue(self.left_out(own, no, other))
                    self.assertTrue(self.left_out(no, own))  # was False: the named grader alone no longer clears it
                    self.assertFalse(self.left_out(no, other, own))
                    self.assertTrue(self.left_out(no, own, other, no))

    def test_a_no_signed_by_a_grading_lane_still_needs_both_graders(self):
        for word in self.WORDS:
            for name, own, other in (("codex-w1", verdict(), CLAUDE), ("claude-w2", CLAUDE, verdict())):
                with self.subTest(word=word, name=name):
                    no = (ME, "%s\n\nGrading lane: %s" % (word, name))
                    self.assertTrue(self.left_out(no, other))
                    self.assertTrue(self.left_out(no, own))  # its own grader alone does not clear it
                    self.assertTrue(self.left_out(own, no, other))
                    self.assertFalse(self.left_out(no, other, own))
                    self.assertTrue(self.left_out(no, own, other, no))

    def test_who_said_it_does_not_matter(self):
        for no in ([(ME, "NEEDS_WORK\n\nGrading lane: codex-w1")], [(ME, "NEEDS_WORK: Codex missed this\n\nGrading lane: claude-w2")],
                   [(ME, "NEEDS_WORK")], [(ME, "Codex: FAIL"), (ME, "Claude: FAIL")], [(ME, "NEEDS_WORK\n\nGrading lane: gemini-w3")],
                   [("ZAODEVZ", "Neon review: **NEEDS_WORK** - two blockers")]):
            with self.subTest(no=no[0][1][:40]):
                self.assertTrue(self.left_out(*no, verdict()))
                self.assertTrue(self.left_out(*no, CLAUDE))
                self.assertTrue(self.left_out(*no, verdict(who="Gemini", lane="w3"), verdict()))  # Gemini clears nothing
                self.assertFalse(self.left_out(*no, verdict(), CLAUDE))

    def test_a_clean_that_does_not_count_clears_nothing(self):
        no = (ME, "Codex: NEEDS_WORK")
        for weak in (verdict(lane="desktop"), verdict(lane="none"), verdict(who="Codex and Claude"), verdict(head=H2),
                     ("stranger", verdict()[1])):
            with self.subTest(weak=weak[1][:60], login=weak[0]):
                self.assertTrue(self.left_out(no, weak, CLAUDE))


class Round3(Base):
    """The Dec 24 review of 8d1c4452. One rule: the capital token on any line that is not a quote is a no, nothing
    on its line makes it history, and only a later exact CLEAN from the same grader clears it."""
    CODE = {"files": [{"path": "scripts/tool.py"}]}
    OLD7 = H2[:7]
    # Every wording the review tried after CLEAN from Codex and from Claude at the live head. All must skip.
    AFTER_BOTH_CLEAN = (
        "NEEDS_WORK", "NEEDS_WORK: regression since a6cd551, the parser drops rows", "NEEDS_WORK, see CI run 12345678",
        "Claude: FAIL. The fix in 42885398 did not land here.", "This is NOT CLEAN, found on 20261224",
        "NEEDS_WORK: the tests fail at a6cd551 and later", "NEEDS_WORK: worked at head a6cd551, fails at this one",
        "NEEDS_WORK: unlike head d4e1524, fails on Windows", "NEEDS_WORK. CI blocked at 1a2b3c4 on the merge base",
        "NEEDS_WORK: same bug as #73", "NEEDS_WORK: zm line 306 drops the row", "NEEDS_WORK at %s" % H[:7],
        "Claude: NEEDS_WORK, head %s still drops rows" % H, "NEEDS_WORK\n\nChecked at %s." % H[:8],
        "NEEDS_WORK, see run 12345678\n\nhead %s still broken" % H, "`NEEDS_WORK`", "Verdict: `NEEDS_WORK` (see `a6cd551`)",
        "```\nNEEDS_WORK\n```", "**NEEDS_WORK**", "## NEEDS_WORK", "needs work: the parser drops rows",
        "Needs-work, two tests missing", "Not clean. Two tests fail.", "CHANGES REQUESTED: add the timeout test", "FAIL",
        "Fail. The parser drops rows.", "BLOCKED", "REJECTED", "Re-grade: BLOCKED", "Verdict: FAIL",
        "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**\n\nGrading lane: w2\n" % H,
        "Seat evaluator verdict (Claude Opus), head %s: NEEDS_WORK" % H,
        "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**" % H[:10],
        "Seat evaluator verdict (Claude Opus), head %s: **FAIL**" % H,
        "Seat evaluator verdict (Claude Opus), head %s: NOT **CLEAN**" % H,
        "Seat evaluator verdict (Codex), head %s: **CLEAN**\n\nGrading lane: codex-w1\n\n"
        "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**" % (H, H),
        "Seat evaluator verdict (Codex), head %s: **CLEAN** and Claude: **NEEDS_WORK**" % H,
        "Seat evaluator verdict (Codex), head %s: **CLEAN**\n\nGrading lane: codex-w1\n\nNEEDS_WORK on second thought." % H,
        "Seat evaluator verdict (Codex), head %s: **CLEAN**\n\nGrading lane: codex-w1\n\nSorry, this is NOT CLEAN after all." % H,
        "> NEEDS_WORK: the parser drops rows", "> NEEDS_WORK: the parser drops rows\n\nAgreed, still true.",
        "| Claude | NEEDS_WORK | parser |", "| Grader | Verdict |\n|---|---|\n| Codex | CLEAN |\n| Claude | NEEDS_WORK |",
        "| Check | Result |\n|---|---|\n| Verdict | NEEDS_WORK |",
        "Second look after the fix.\nNEEDS_WORK: the timeout test is missing.",
        "Second look after the fix.\nStill NEEDS_WORK: the timeout test is missing.",
        "Second look after the fix.\nVerdict: still NEEDS_WORK.", "I read it again.\nThis is NEEDS_WORK, the parser drops rows.",
        "I read it again.\nMy call stays **NEEDS_WORK**.", "Read at the live head.\nResult for this head is NEEDS_WORK.",
        "Findings:\n- NEEDS_WORK: parser drops rows", "Findings:\n1. NEEDS_WORK: parser drops rows", "Claude says NEEDS_WORK.",
        "Codex - FAIL", "_NEEDS_WORK_", "NEEDS WORK",
        "\n\nSeat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**" % H, "Do not merge this yet.",
        # the same class, not in the review: another head in words, in front of or behind the token
        "It worked at head a6cd551, NEEDS_WORK here", "Old head a6cd551: NEEDS_WORK", "NEEDS_WORK at head %s" % H2,
        "Codex re-grade, head %s: **NEEDS_WORK**" % H2, "The earlier NEEDS_WORK is fixed.", "Fixed, was NEEDS_WORK at a6cd551",
        "Table:\n| a6cd551 | CLEAN |\n| this head | NOT CLEAN |")
    # The stated limit: a no in small-letter prose is not read.
    PROSE = ("This is not clean yet, the hold test fails.", "Fails the hold test.", "Blocker: the parser drops rows")
    # An old no, then Codex and Claude CLEAN at the live head. All must be READY.
    OLD_NO = (
        "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**\n\nGrading lane: w2\n" % H2,
        "NEEDS_WORK: the parser drops rows", "Claude: NEEDS_WORK at head %s" % OLD7, "NEEDS_WORK at %s" % OLD7,
        "head %s: FAIL" % OLD7, "Re-grade of %s: FAIL" % OLD7, "NEEDS_WORK (%s): parser drops rows" % OLD7,
        "VERDICT: NEEDS_WORK at %s" % H2, "Claude: NEEDS_WORK, the neon migration is missing",
        "NEEDS_WORK\n\nThe Gemini adapter test is missing.", "> NEEDS_WORK: the parser drops rows\n\nFixed in %s." % H[:7],
        "> NEEDS_WORK: the parser drops rows\n\nFixed, please look again.",
        "NEEDS_WORK from Claude is addressed at head %s." % H[:7], "NEEDS_WORK at 4288539",
        # the blocker wordings are cleared the same way: by the later CLEANs, not by their words
        "NEEDS_WORK: the tests fail at a6cd551 and later", "Still NEEDS_WORK: the timeout test is missing.",
        "| Grader | Verdict |\n|---|---|\n| Codex | CLEAN |\n| Claude | NEEDS_WORK |")

    def ready(self, comments, **kw):
        _, out = self.zm(FakeGitHub([pr(**(kw or self.CODE))], {1: list(comments)}), "--dry-run")
        self.assertEqual(self.runner.merges(), [])
        return "READY  o/r#1" in out

    def test_control_two_cleans_are_ready(self):
        self.assertTrue(self.ready([verdict(), CLAUDE]))

    def test_every_wording_of_the_review_blocks_after_both_cleans(self):
        for login in (ME, "someone-else"):
            for text in self.AFTER_BOTH_CLEAN:
                with self.subTest(login=login, text=text):
                    self.assertFalse(self.ready([verdict(), CLAUDE, (login, text)]))

    def test_the_stated_limit_small_letter_prose_is_not_read(self):
        for text in self.PROSE:
            with self.subTest(text=text):
                self.assertTrue(self.ready([verdict(), CLAUDE, (ME, text)]))

    def test_an_old_no_is_cleared_by_the_later_cleans(self):
        for login in (ME, "someone-else"):
            for text in self.OLD_NO:
                with self.subTest(login=login, text=text):
                    self.assertTrue(self.ready([(login, text), verdict(), CLAUDE]))

    def test_an_old_no_is_cleared_only_by_both_graders_whatever_head_or_grader_it_names(self):
        old = [(ME, "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**\n\nGrading lane: w2\n" % H2),
               (ME, "NEEDS_WORK at head %s\n\nGrading lane: claude-w2" % H2),
               (ME, "VERDICT: NEEDS_WORK at %s (Claude read-only, standing grader)" % H2[:8]),
               (ME, "Claude: NEEDS_WORK at head %s" % H2), (ME, "Claude: NEEDS_WORK, the neon migration is missing")]
        docs = {"files": [{"path": "README.md"}]}
        for no in old:
            with self.subTest(no=no[1][:50]):
                self.assertFalse(self.ready([no, verdict()], **docs))
                self.assertFalse(self.ready([no, CLAUDE], **docs))  # signed by Claude or not, Claude alone does not clear it
                self.assertTrue(self.ready([no, verdict(), CLAUDE], **docs))
                self.assertFalse(self.ready([no, verdict(), CLAUDE, no], **docs))  # said again after the CLEANs
                self.assertTrue(self.ready([no, verdict(), CLAUDE], **docs))

    def test_a_grader_named_only_in_the_reason_is_not_the_grader(self):
        for text in ("NEEDS_WORK: the neon migration is missing", "NEEDS_WORK\n\nThe Gemini adapter test is missing.",
                     "FAIL: antigravity config is wrong"):
            with self.subTest(text=text):
                self.assertFalse(self.ready([(ME, text), verdict()]))  # nobody named: both must clear
                self.assertTrue(self.ready([(ME, text), verdict(), CLAUDE]))
        # Round 5 turned this round: a name in front of the word is not a signature either, and neon is a database.
        self.assertTrue(self.ready([(ME, "Neon review: NEEDS_WORK, Claude missed this"), verdict(), CLAUDE]))

    def test_a_clean_that_names_the_old_no_as_past_clears_it(self):
        form = "Seat evaluator re-verdict (Claude Opus), head %s: **CLEAN**\n\nGrading lane: w2\n%%s\n" % H
        no = (ME, "Claude: NEEDS_WORK, parser drops rows")
        for line in ("The earlier NEEDS_WORK is fixed.", "Previous verdict: NEEDS_WORK at %s, now fixed." % self.OLD7,
                     "Earlier grade: NEEDS_WORK (fixed now).", "Failed: 0\nBlocked users page looks right.",
                     "Last round: **NEEDS_WORK**. Both points are closed.", "The old FAIL is gone."):
            with self.subTest(line=line):
                self.assertTrue(self.ready([no, verdict(), (ME, form % line)]))
        named = "Seat evaluator verdict (Claude, re-check after NEEDS_WORK at %s), head %s: **CLEAN**\n\nGrading lane: w2\n"
        self.assertTrue(self.ready([no, verdict(), (ME, named % (H2[:8], H))]))

    def test_a_clean_whose_text_still_says_no_clears_nothing(self):
        form = "Seat evaluator re-verdict (Claude Opus), head %s: **CLEAN**\n\nGrading lane: w2\n%%s\n" % H
        for line in ("NEEDS_WORK on second thought.", "Sorry, this is NOT CLEAN after all.", "This was CLEAN, now NEEDS_WORK.",
                     "Previous verdict: NEEDS_WORK. This one: NEEDS_WORK too.", "After review: NEEDS_WORK",
                     "The last check says NEEDS_WORK", "Verdict: FAIL"):
            with self.subTest(line=line):
                self.assertFalse(self.ready([verdict(), (ME, form % line)]))

    def test_a_quoted_no_blocks_only_until_the_next_cleans(self):
        quote = (ME, "> NEEDS_WORK: the parser drops rows\n\nFixed in %s." % H[:7])
        self.assertTrue(self.ready([quote, verdict(), CLAUDE]))
        self.assertFalse(self.ready([verdict(), CLAUDE, quote]))  # the safer read: see the PR text
        self.assertTrue(self.ready([verdict(), CLAUDE, (ME, "Thanks.\n> Still NEEDS_WORK said the last review\n\nAll fixed.")]))


class Round5(Base):
    """The Dec 24 review of a4f824fc and the three decisions on it."""
    CODE, ready = Round3.CODE, Round3.ready
    DOCS = {"files": [{"path": "README.md"}]}
    MAC_NO = (ME, "Mac second-opinion verdict (Mac Codex grader, not a gate, ORD-1135), head %s: **NEEDS_WORK**\n\n"
                  "Grading lane: mac-codex-grader\n" % H2)
    MAC_CLEANS = ((ME, "VERDICT: CLEAN at %s (Codex read-only, Mac orchestrator, standing grader ORD-1135)" % H[:8]),
                  (ME, "VERDICT: CLEAN at %s\n\nGrading lane: mac-codex-grader" % H),
                  (ME, "Mac second-opinion verdict (Mac Codex grader, not a gate, ORD-1135), head %s: **CLEAN**\n\n"
                       "Grading lane: mac-codex-grader\n" % H))

    def out(self, comments, **kw):
        return self.zm(FakeGitHub([pr(**(kw or self.CODE))], {1: list(comments)}), "--dry-run")[1]

    def test_blocker_1_a_no_is_not_handed_to_the_model_its_words_name(self):
        gpt = (ME, "Compared with the GPT pass from yesterday.\nNEEDS_WORK: the parser drops rows.")
        for comments in ([CLAUDE, (ME, "Second look. Codex has not graded this yet. NEEDS_WORK: the timeout test is missing."), verdict()],
                         [verdict(), CLAUDE, (ME, "Codex was too kind here: NEEDS_WORK, the parser drops rows."), verdict()],
                         [CLAUDE, gpt, verdict()]):
            with self.subTest(no=comments[-2][1][:50]):
                self.assertFalse(self.ready(comments))
                self.assertIn(STANDS + "Claude: ", self.out(comments))  # Codex has cleared it, Claude has not
                self.assertTrue(self.ready(comments + [CLAUDE]))

    def test_blocker_2_the_token_typed_with_a_backslash(self):
        for text in (r"NEEDS\_WORK: the parser drops rows", "I read it again.\n" + r"This is NEEDS\_WORK, the parser drops rows.",
                     r"My call: **NEEDS\_WORK**", r"NOT\_CLEAN", r"Codex: NEEDS\_WORK"):
            for login in (ME, "someone-else"):
                with self.subTest(text=text, login=login):
                    self.assertFalse(self.ready([verdict(), CLAUDE, (login, text)]))
                    self.assertTrue(self.ready([(login, text), verdict(), CLAUDE]))

    def test_the_reason_says_who_still_has_to_post_a_clean(self):
        no = (ME, "NEEDS_WORK: the parser drops rows")
        for comments, owed in (([verdict(), CLAUDE, no], "Claude and Codex: "), ([no, verdict()], "Claude: "), ([no, CLAUDE], "Codex: "),
                               ([(ME, "NEEDS_WORK\n\nGrading lane: gemini-w3"), CLAUDE], "Codex: "),
                               ([no, (ME, "FAIL\n\nGrading lane: claude-w2"), verdict()], "Claude: ")):
            with self.subTest(owed=owed):
                self.assertIn(STANDS + owed, self.out(comments, **self.DOCS))

    def test_the_reason_does_not_say_at_this_head_for_a_no_that_names_another_head(self):
        out = self.out([verdict(), CLAUDE, self.MAC_NO])
        self.assertNotIn("at this head", out)
        self.assertIn(STANDS + "Claude and Codex: Mac second-opinion verdict", out)
        out = self.out([verdict(), CLAUDE, verdict("NEEDS_WORK", who="Claude Opus", lane="w2")])
        self.assertIn(AT_HEAD + "Seat evaluator verdict (Claude Opus), head %s" % H, out)  # this one does name this head

    def test_an_alert_box_is_read_not_skipped_as_a_quote(self):
        for kind in ("CAUTION", "WARNING", "IMPORTANT", "NOTE", "TIP", "caution"):
            for text in ("> [!%s]\n> This head is NEEDS_WORK.", "Looked again.\n\n> [!%s]\n> Still broken.\n> My call stays NOT CLEAN.",
                         ">[!%s]\n>This head is NEEDS_WORK."):
                with self.subTest(kind=kind, text=text):
                    self.assertFalse(self.ready([verdict(), CLAUDE, (ME, text % kind)]))
        self.assertIn(": This head is NEEDS_WORK.", self.out([verdict(), CLAUDE, (ME, "> [!CAUTION]\n> This head is NEEDS_WORK.")]))
        # controls: an ordinary quote is still a quote, and a box ends where its quote ends
        for text in ("Thanks.\n> the last review said this is NEEDS_WORK\n\nAll fixed.",
                     "> [!NOTE]\n> Heads up.\n\nThanks.\n> the last review said this is NEEDS_WORK\n\nAll fixed.",
                     "> a quote\n> [!CAUTION]\n> the last review said this is NEEDS_WORK"):
            with self.subTest(control=text):
                self.assertTrue(self.ready([verdict(), CLAUDE, (ME, text)]))

    def test_a_comment_edited_after_the_grades_counts_at_its_edit_time(self):
        def note(pair, at):
            return ZM.Note(pair[0], pair[1], "2026-12-24T%s:00Z" % at)
        codex, claude = note(verdict(), "11:00"), note(CLAUDE, "12:00")
        self.assertFalse(self.ready([note((ME, "Status: NEEDS_WORK"), "13:00"), codex, claude]))  # made first, edited last
        self.assertTrue(self.ready([note((ME, "Status: NEEDS_WORK"), "10:00"), codex, claude]))  # control: never edited
        self.assertTrue(self.ready([codex, note((ME, "NEEDS_WORK"), "11:30"), note(CLAUDE, "12:00"), note(verdict(), "12:30")]))
        self.assertEqual(ZM.by_edit_time([codex, ("x", "no time"), note(CLAUDE, "09:00")])[2][1], CLAUDE[1])  # no time: order kept
        late = ZM.Note("x", "NEEDS_WORK", "", review=True)  # a review with no time goes last, where it blocks
        self.assertEqual(ZM.by_edit_time([late, claude, codex]), [codex, claude, late])

    def test_the_comment_read_keeps_the_edit_time_and_fails_closed(self):
        import json

        def gh(pages, rc=0):
            return ZM.GitHub(GATE, runner=lambda cmd, timeout=0: (rc, pages if isinstance(pages, str) else json.dumps(pages), ""))
        row = {"user": {"login": "a"}, "body": "one", "created_at": "2026-12-24T10:00:00Z", "updated_at": "2026-12-24T13:00:00Z"}
        new = {"user": None, "body": None, "created_at": "2026-12-24T11:00:00Z"}
        got = gh([[row], [new]]).comments("o/r", 1)
        self.assertEqual([(tuple(n), n.at, n.review) for n in got],
                         [(("a", "one"), "2026-12-24T13:00:00Z", False), (("?", ""), "2026-12-24T11:00:00Z", False)])
        self.assertEqual([n[1] for n in ZM.by_edit_time(got)], ["", "one"])
        self.assertEqual(gh([[]]).comments("o/r", 1), [])
        for bad in ({}, [{}], [[1]], [["x"]], [[dict(row, updated_at=None, created_at=None)]], [[dict(row, updated_at="soon")]], "not json"):
            with self.subTest(bad=bad), self.assertRaises(ZM.ReadError):
                gh(bad).comments("o/r", 1)
        with self.assertRaises(ZM.ReadError):
            gh([[row]], rc=1).comments("o/r", 1)

    def test_a_no_in_the_text_of_a_review_is_read_like_a_comment(self):
        def review(body, state="COMMENTED", at="2026-12-24T12:00:00Z"):
            return {"author": {"login": "anyone"}, "state": state, "body": body, "submittedAt": at}
        seat = "Seat evaluator verdict (Claude Opus), head %s: **NEEDS_WORK**\n\nGrading lane: w2\n" % H
        for body in ("NEEDS_WORK: parser drops rows", seat, "Looks close.\n" + r"This is NEEDS\_WORK."):
            for state in ("COMMENTED", "APPROVED", "DISMISSED"):
                with self.subTest(body=body[:40], state=state):
                    _, out = self.zm(FakeGitHub([pr(reviews=[review(body, state)])], {1: [verdict(), CLAUDE]}), "--dry-run")
                    self.assertNotIn("READY  o/r#1", out)
                    self.assertTrue(STANDS + "Claude and Codex: review: " in out or AT_HEAD in out, out)
        # with times, a review's no before the CLEANs is cleared by them; one after them is not
        timed = [ZM.Note(*verdict(), "2026-12-24T12:00:00Z"), ZM.Note(*CLAUDE, "2026-12-24T12:30:00Z")]
        for at, ready in (("2026-12-24T11:00:00Z", True), ("2026-12-24T13:00:00Z", False)):
            _, out = self.zm(FakeGitHub([pr(reviews=[review("NEEDS_WORK", at=at)])], {1: timed}), "--dry-run")
            self.assertEqual("READY  o/r#1" in out, ready, out)
        # a CLEAN in a review clears nothing and is no grade; an empty review is not read
        no = ZM.Note(ME, "NEEDS_WORK", "2026-12-24T10:00:00Z")
        cleans = [review(v[1], at="2026-12-24T14:00:00Z") for v in (verdict(), CLAUDE)]
        for r in cleans:
            r["author"] = {"login": ME}
        _, out = self.zm(FakeGitHub([pr(reviews=cleans)], {1: [no] + timed[:1]}), "--dry-run")
        self.assertIn(STANDS + "Claude: NEEDS_WORK", out)
        _, out = self.zm(FakeGitHub([pr(reviews=[review(""), review("Looks good.")])], {1: timed}), "--dry-run")
        self.assertIn("READY  o/r#1", out)

    def test_the_mac_second_opinion_blocks_and_its_own_clean_does_not_clear_its_no(self):
        self.assertFalse(self.ready([verdict(), CLAUDE, self.MAC_NO]))
        self.assertFalse(self.ready([self.MAC_NO, CLAUDE], **self.DOCS))
        self.assertFalse(self.ready([self.MAC_NO, verdict()], **self.DOCS))  # signed mac-codex-grader, and Codex alone is not enough
        for mac in self.MAC_CLEANS:
            with self.subTest(mac=mac[1][:40]):
                self.assertIsNotNone(ZM.needs_work_at(GATE, H, [verdict(), CLAUDE, self.MAC_NO, mac]))
                self.assertFalse(self.ready([self.MAC_NO, mac, CLAUDE], **self.DOCS))
                self.assertTrue(self.ready([self.MAC_NO, mac, verdict(), CLAUDE]))
                self.assertFalse(self.ready([mac, CLAUDE]))  # it is not a grade: the code PR still needs Codex on the seat form
                self.assertFalse(self.ready([mac, self.MAC_NO, CLAUDE], **self.DOCS))  # a no after it stands
        self.assertTrue(self.ready([self.MAC_NO, verdict(), CLAUDE]))  # the two seat CLEANs clear it

    def test_a_mac_clean_clears_nothing_else(self):
        mac = self.MAC_CLEANS[0]
        weak = ((ME, mac[1].replace(H[:8], H2[:8])), (ME, mac[1].replace(H[:8], H[:7])), ("stranger", mac[1]),
                (ME, "VERDICT: CLEAN at %s" % H[:8]), (ME, "VERDICT: CLEAN at %s (Codex and Claude)" % H[:8]),
                (ME, "VERDICT: CLEAN at %s once the test is added (Codex)" % H[:8]), (ME, "> " + mac[1]),
                (ME, "VERDICT: NOT CLEAN at %s (Codex)" % H[:8]), (ME, mac[1] + "\n\nOn second thought NEEDS_WORK."))
        for w in weak:
            with self.subTest(weak=w[1][:60], login=w[0]):
                self.assertIsNotNone(ZM.needs_work_at(GATE, H, [self.MAC_NO, w]))
        for no in ((ME, "NEEDS_WORK\n\nGrading lane: codex-w1"), (ME, "NEEDS_WORK"), (ME, "Codex: FAIL"),
                   verdict("NEEDS_WORK", head=H2)):  # a no that is not in a Mac form is not the Mac's to clear
            with self.subTest(no=no[1][:40]):
                self.assertIsNotNone(ZM.needs_work_at(GATE, H, [no, mac]))
        claude_mac = (ME, "VERDICT: NEEDS_WORK at %s (Claude read-only)" % H2[:8])
        self.assertIsNotNone(ZM.needs_work_at(GATE, H, [claude_mac, mac]))  # another model's
        at_head = (ME, "VERDICT: NEEDS_WORK at %s (Codex read-only)" % H[:8])
        self.assertEqual(ZM.needs_work_at(GATE, H, [at_head, mac])[1], None)  # a verdict form at this head stands with the head

    def test_neon_is_a_database_not_a_grader(self):
        for text in ("Ran it on the Neon database: NEEDS_WORK, two rows lost", "Neon review: NEEDS_WORK", "I ran the gemini tests.\nNEEDS_WORK"):
            with self.subTest(text=text):
                self.assertFalse(self.ready([verdict(), CLAUDE, (ME, text)]))
                self.assertTrue(self.ready([(ME, text), verdict(), CLAUDE]))  # never stuck: the two standing graders clear it
                self.assertIn(STANDS + "Claude and Codex: ", self.out([verdict(), CLAUDE, (ME, text)]))
        self.assertEqual(ZM.models_in("Neon, Gemini and Antigravity"), {"gemini"})
        self.assertEqual(ZM.models_in("the neon migration"), set())

    def test_a_clean_that_names_an_old_no_in_plain_words_stays_blocked_and_shows_the_line(self):
        """A stated limit, kept: fail closed, and the line is on screen so the cause can be found."""
        form = "Seat evaluator re-verdict (Claude Opus), head %s: **CLEAN**\n\nGrading lane: w2\n%%s\n" % H
        for line in ("Both NEEDS_WORK findings of round 3 are gone.", "No longer NEEDS_WORK."):
            with self.subTest(line=line):
                self.assertIn(": " + line, self.out([verdict(), (ME, form % line)]))

    def test_total_names_a_pr_merged_at_another_head_and_an_unreadable_one(self):
        class Other(Runner):
            answer = '{"state": "MERGED", "mergedAt": "x", "mergeCommit": {"oid": "%s"}, "headRefOid": "%s"}' % (H2, H2)

            def __call__(self, cmd, timeout=360):
                if cmd[0] == "zao-merge" and cmd[2] == "2" and "--dry-run" not in cmd and "--verify-main-only" not in cmd:
                    self.calls.append(list(cmd))
                    return 1, "error connecting to api.github.com", ""
                if cmd[:3] == ["gh", "pr", "view"] and "2" in cmd and "state," in cmd[-1]:
                    return (0, self.answer, "") if self.answer else (1, "", "error connecting")
                return super().__call__(cmd, timeout)

        three = [pr(), pr(number=2), pr(number=3)]
        rc, out = self.zm(FakeGitHub(three), runner=Other())
        self.assertEqual(rc, 1, out)
        self.assertIn("TOTAL: 2 merged, 1 not merged, 0 unknown, 0 not tried, 0 skipped. NOT MERGED BY THIS RUN, BUT MERGED ON GITHUB: "
                      "o/r#2, GitHub shows MERGED at head %s, not the pinned %s." % (H2[:8], H[:8]), out)
        Other.answer = None  # no read of GitHub works
        rc, out = self.zm(FakeGitHub(three), runner=Other())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1", "2"], out)  # 3 is never tried
        self.assertIn("TOTAL: 1 merged, 0 not merged, 1 unknown, 1 not tried, 0 skipped. UNKNOWN: o/r#2, zao-merge exited 1 and "
                      "GitHub could not be read", out)
        self.assertNotIn("MERGE-FAILED", out)

    def test_the_help_names_the_limits(self):
        for words in ("Limits.", "small-letter prose", "review", "NEEDS\\_WORK", "Mac second opinion", "traceback"):
            self.assertIn(words, ZM.__doc__)


class Round6(Base):
    """The Dec 24 read of 6b4150ac: whose no it is, a timeout after a merge, and what the lines say."""
    CODE, ready, out = Round3.CODE, Round3.ready, Round5.out
    QUOTED = ("Second look at this head.\n\n> Seat evaluator verdict (Codex, fresh context), head %s: **CLEAN**\n>\n"
              "> Grading lane: codex-w1\n\nI do not agree. NEEDS_WORK: the parser drops rows." % H)
    SENTENCE = "NEEDS_WORK: the parser drops rows.\n\nThe Codex grading lane has not looked yet."
    OTHER_MODEL = "NEEDS_WORK: the parser drops rows.\n\nGrading lane: review-2 (second look after Codex)"
    QUOTED_FIRST = ("> Seat evaluator verdict (Codex, fresh context), head %s: **CLEAN**\n\n"
                    "I do not agree. NEEDS_WORK: the parser drops rows." % H)

    def owed_by_both(self, text):
        """Claude's no, with a Codex name near it, is not cleared by Codex posting its CLEAN again."""
        no = (ME, text)
        comments = [CLAUDE, verdict(), no, verdict()]
        self.assertFalse(self.ready(comments))
        self.assertIn(STANDS + "Claude: ", self.out(comments))
        self.assertFalse(self.ready([no, verdict()], files=[{"path": "README.md"}]))  # the docs PR: one Codex CLEAN
        self.assertTrue(self.ready(comments + [CLAUDE]))

    def test_a_quoted_grading_lane_line_does_not_hand_the_no_to_that_grader(self):
        self.owed_by_both(self.QUOTED)

    def test_a_sentence_about_a_grading_lane_does_not_hand_the_no_to_that_grader(self):
        self.owed_by_both(self.SENTENCE)

    def test_a_lane_line_that_only_names_the_other_model_after_the_lane_name_does_not_hand_the_no_over(self):
        self.owed_by_both(self.OTHER_MODEL)

    def test_a_quoted_verdict_as_the_first_line_does_not_hand_the_no_to_that_grader(self):
        self.owed_by_both(self.QUOTED_FIRST)

    def test_a_mac_clean_clears_no_mac_no_however_it_is_signed(self):
        bare = "VERDICT: CLEAN at %s" % H[:8]
        for tail in ("> Grading lane: mac-codex-grader", "The Codex grading lane agrees.",
                     "Grading lane: review-2 (second look after Codex)", "Grading lane: mac-codex-grader"):
            with self.subTest(tail=tail):
                self.assertIsNotNone(ZM.needs_work_at(GATE, H, [Round5.MAC_NO, (ME, bare + "\n\n" + tail)]))

    def test_a_timeout_after_a_merge_ends_in_a_total_line_not_a_traceback(self):
        class Hangs(Runner):  # the read after PR 2's merge never answers
            def __call__(self, cmd, timeout=360):
                if cmd[:4] == ["gh", "pr", "view", "2"] and "mergeCommit,body" in cmd:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                return super().__call__(cmd, timeout)

        rc, out = self.zm(FakeGitHub([pr(), pr(number=2), pr(number=3)]), runner=Hangs())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1", "2"], out)
        total = [ln for ln in out.splitlines() if ln.startswith("TOTAL:")]
        self.assertEqual(len(total), 1, out)
        self.assertIn("TIMED OUT", total[0])
        self.assertIn("Merged: o/r#1, o/r#2. Not tried: o/r#3.", total[0])
        self.assertIn("Main was not checked to the end, so main is not known to be green", total[0])
        self.assertNotIn("MAIN-GREEN", out)

    def test_a_pr_merged_by_another_hand_after_the_y_is_named_in_the_total_line(self):
        class Gone(Runner):  # PR 2 passes the check before the question and is already merged at the one after it
            def __call__(self, cmd, timeout=360):
                if cmd[0] == "zao-merge" and cmd[2] == "2" and "--dry-run" in cmd:
                    self.calls.append(list(cmd))
                    if sum(1 for c in self.calls if c[0] == "zao-merge" and c[2] == "2") > 1:
                        return 0, "ALREADY MERGED: o/r#2", ""
                return super().__call__(cmd, timeout)

        rc, out = self.zm(FakeGitHub([pr(), pr(number=2)]), runner=Gone())
        self.assertEqual(rc, 1, out)
        self.assertEqual([c[2] for c in self.runner.merges()], ["1"], out)
        self.assertIn("TOTAL: 1 merged, 1 not merged, 0 unknown, 0 not tried, 0 skipped. ALREADY_MERGED, by another hand "
                      "after your y, not by this run (counted under not merged): o/r#2.", out)

    def test_the_skip_line_for_a_no_shows_which_login_wrote_it(self):
        for login in (ME, "a-stranger"):
            with self.subTest(login=login):
                out = self.out([verdict(), CLAUDE, (login, "NEEDS_WORK: the parser drops rows")])
                self.assertIn(STANDS + "Claude and Codex: NEEDS_WORK: the parser drops rows (written by %s)" % login, out)
                out = self.out([verdict(), CLAUDE, (login, verdict("NEEDS_WORK")[1])])
                self.assertRegex(out, r"NEEDS_WORK at this head: Seat evaluator verdict [^\n]* \(written by %s\)" % login)
        out = self.zm(FakeGitHub([pr(reviews=[{"author": {"login": "a-stranger"}, "body": "NEEDS_WORK here",
                                               "submittedAt": "2026-12-24T10:00:00Z"}])]), "--dry-run")[1]
        self.assertIn("review: NEEDS_WORK here (written by a-stranger)", out)

    def test_the_off_form_line_after_a_mac_clean_says_what_frees_the_pr(self):
        for mac in Round5.MAC_CLEANS:
            with self.subTest(mac=mac[1][:40]):
                out = self.out([verdict(), CLAUDE, mac])
                self.assertIn("OFF-FORM", out)
                self.assertIn("a seat grader posting its CLEAN again at this head", out)
                self.assertTrue(self.ready([verdict(), CLAUDE, mac, verdict()]))
                self.assertFalse(self.ready([verdict(), CLAUDE, Round5.MAC_NO, mac, verdict()]))  # the Mac no needs both again
                self.assertTrue(self.ready([verdict(), CLAUDE, Round5.MAC_NO, mac, verdict(), CLAUDE]))
        out = self.out([verdict(), CLAUDE, (ME, "Seat verdict at %s: CLEAN" % H)])  # another off-form comment
        self.assertNotIn("a seat grader posting", out)

    def test_help_states_the_two_limits(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            ZM.main(["--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("An inline code comment (a comment on a line of the diff) is not read", text)
        self.assertIn("A Fable CLEAN counts as Claude's when a no is cleared and is not a grade", text)


class Round7(Base):
    """The Dec 24 read of 8cd6d0b9 and the decision on it: zm no longer works out whose no it is. Any no is cleared
    only by a later exact CLEAN at the live head from both Codex and Claude."""
    CODE, ready, out = Round3.CODE, Round3.ready, Round5.out
    DOCS = Round5.DOCS
    PASTED = "Seat evaluator verdict (Codex, fresh context), head %s: **CLEAN**\n\nGrading lane: codex-w1\n" % H
    NO = "NEEDS_WORK: two rows are dropped on a short file."

    def needs_both(self, text, login=ME):
        """A no after both CLEANs is not cleared by Codex posting again, nor by one Codex CLEAN on a docs PR."""
        no = (login, text)
        comments = [CLAUDE, verdict(), no, verdict()]
        self.assertFalse(self.ready(comments))
        self.assertIn(STANDS + "Claude: ", self.out(comments))
        self.assertFalse(self.ready([no, verdict()], **self.DOCS))
        self.assertFalse(self.ready([no, CLAUDE], **self.DOCS))
        self.assertTrue(self.ready(comments + [CLAUDE]))
        self.assertTrue(self.ready([no, CLAUDE, verdict()], **self.DOCS))

    def test_a_pasted_verdict_with_its_grading_lane_line_does_not_hand_the_no_to_that_grader(self):
        for name, text in (("fence", "I do not agree with this one:\n\n```\n%s```\n\n%s" % (self.PASTED, self.NO)),
                           ("no quote mark", "I do not agree with this one:\n\n%s\n%s" % (self.PASTED, self.NO)),
                           ("details", "I do not agree.\n\n<details>\n\n%s\n</details>\n\n%s" % (self.PASTED, self.NO))):
            with self.subTest(shape=name):
                self.needs_both(text)

    def test_a_verdict_first_line_that_names_a_model_does_not_hand_the_no_to_that_model(self):
        for text in ("VERDICT: NEEDS_WORK. Codex missed the short file, two rows are dropped.",
                     "VERDICT: NOT CLEAN - the Codex pass did not open the short file.",
                     "Mac second-opinion verdict: NEEDS_WORK, Codex missed the short file."):
            with self.subTest(text=text):
                self.needs_both(text)

    def test_any_no_is_cleared_only_by_a_later_clean_from_both_codex_and_claude(self):
        for login, text in ((ME, "NEEDS_WORK\n\nGrading lane: codex-w1"), (ME, "FAIL\n\nGrading lane: claude-w2"),
                            (ME, "NEEDS_WORK"), ("a-stranger", "NEEDS_WORK: the parser drops rows"),
                            (ME, verdict("NEEDS_WORK", head=H2)[1]), Round5.MAC_NO):
            for kind in (self.CODE, self.DOCS):
                with self.subTest(no=text[:40], login=login, files=kind["files"][0]["path"]):
                    no = (login, text)
                    self.assertFalse(self.ready([verdict(), CLAUDE, no], **kind))  # CLEANs before the no do not count
                    self.assertFalse(self.ready([verdict(), CLAUDE, no, verdict()], **kind))
                    self.assertFalse(self.ready([verdict(), CLAUDE, no, CLAUDE], **kind))
                    self.assertTrue(self.ready([no, verdict(), CLAUDE], **kind))
                    self.assertTrue(self.ready([no, CLAUDE, verdict()], **kind))
        for gone in ("who_said_no", "lane_models", "mac_clean_from"):
            self.assertFalse(hasattr(ZM, gone), gone)


class Checks(Base):
    def test_anything_not_passed(self):
        for rows, reason in (([check(), check("lint", "FAILURE")], "lint failure"),
                             ([check("build", "", "IN_PROGRESS")], "build in_progress"),
                             ([check("x", "CANCELLED")], "x cancelled"), ([check("x", None)], "x unknown"),
                             ([{"context": "Vercel", "state": "PENDING"}], "Vercel pending"),
                             ([check("x", "SKIPPED")], "all were skipped"), ([], "no check has reported yet"),
                             (None, "checks could not be read")):
            with self.subTest(reason=reason):
                self.skipped(FakeGitHub([pr(statusCheckRollup=rows)]), reason)

    def test_repo_without_ci_is_allowed_and_said_plainly(self):
        _, out = self.zm(FakeGitHub([pr(statusCheckRollup=[])], workflows=False))
        self.assertIn("NO CI", out)
        self.assertEqual(len(self.runner.merges()), 1)

    def test_github_state(self):
        for kw in ({"mergeable": "CONFLICTING"}, {"mergeable": "UNKNOWN"}, {"mergeStateStatus": "BLOCKED"},
                   {"mergeStateStatus": "BEHIND"}, {"mergeStateStatus": "UNSTABLE"}, {"mergeStateStatus": None}):
            with self.subTest(**kw):
                self.skipped(FakeGitHub([pr(**kw)]), "GitHub says")


class Checker(Base):
    BODY = "Author lane: desktop\nChecker: Orca orchestrator\n"

    def accept(self, word="ACCEPTED", head=H, who="Orca orchestrator", login=ME):
        return (login, "Checker acceptance (%s), head %s: **%s**" % (who, head, word))

    def test_missing_stale_wrong_rejected_and_malformed(self):
        for extra, reason in (([], "no acceptance from checker"), ([self.accept(head=H2)], "no acceptance"),
                              ([self.accept(who="Muse ZAO")], "no acceptance"), ([self.accept(login="x")], "no acceptance"),
                              ([self.accept(), self.accept("REJECTED")], "rejected this head"),
                              ([self.accept(), (ME, "Checker acceptance: no, please wait")], "malformed"),
                              ([(ME, self.accept()[1] + " is incorrect, **REJECTED**")], "malformed")):
            with self.subTest(reason=reason):
                self.skipped(FakeGitHub([pr(body=self.BODY)], {1: [verdict()] + extra}), reason)

    def test_order_without_a_named_checker(self):
        self.skipped(FakeGitHub([pr(title="Tidy (ORD-12)")]), "no 'Checker:' line")
        self.skipped(FakeGitHub([pr(headRefName="desktop/ord12-tidy")]), "no 'Checker:' line")
        self.skipped(FakeGitHub([pr(title="Tidy (ORD-12)", body="Author lane: desktop\nChecker: none\n")]), "names nobody")
        self.skipped(FakeGitHub([pr(body=self.BODY + "Checker: Zaal\n")]), "more than one 'Checker:' line")

    def test_accepted_and_zaal(self):
        self.zm(FakeGitHub([pr(body=self.BODY)], {1: [verdict(), self.accept()]}))
        self.assertEqual(len(self.runner.merges()), 1)
        _, out = self.zm(FakeGitHub([pr(title="x (ORD-12)", body="Author lane: desktop\nChecker: Zaal\n")]))
        self.assertIn("checker Zaal (your y)", out)
        self.assertEqual(len(self.runner.merges()), 1)


class Reads(unittest.TestCase):
    def test_an_agent_check_that_breaks_counts_as_an_agent(self):
        self.assertTrue(ZM.agent_session(object()))

    def gh(self, *answers):
        left = list(answers)
        return ZM.GitHub(GATE, runner=lambda cmd, timeout=0: left.pop(0), sleep=lambda s: None)

    def test_failed_broken_and_cut_short_reads_raise(self):
        import json
        full = json.dumps([{"repository": {"nameWithOwner": "o/r"}, "number": n} for n in range(ZM.SEARCH_LIMIT)])
        for answer in ((1, "", "rate limit"), (0, "not json", ""), (0, full, ""), (0, "null", ""), (0, "{}", ""),
                       (0, '[{"number": 1}]', ""), (0, '[{"repository": null, "number": 1}]', ""),
                       (0, '[{"repository": {"nameWithOwner": null}, "number": 1}]', ""), (0, '["o/r#1"]', ""),
                       (0, '[{"repository": {"nameWithOwner": "o/r"}}]', "")):
            with self.assertRaises(ZM.ReadError):
                self.gh(answer).open_prs(["o/r"])

    def test_control_an_empty_list_is_no_open_prs(self):
        self.assertEqual(self.gh((0, "[]", "")).open_prs(["o/r"]), [])
        row = '[{"repository": {"nameWithOwner": "o/r"}, "number": 7}]'
        self.assertEqual(self.gh((0, row, "")).open_prs(["o/r"]), [("o/r", 7)])

    def test_unknown_mergeable_is_read_once_more(self):
        a = '{"state": "OPEN", "isDraft": false, "mergeable": "%s"}'
        self.assertEqual(self.gh((0, a % "UNKNOWN", ""), (0, a % "MERGEABLE", "")).pr("o/r", 1)["mergeable"], "MERGEABLE")


if __name__ == "__main__":
    unittest.main()
