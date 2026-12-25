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
        self.assertIn(reason, out)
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
        self.assertIn("TOTAL: 1 merged, 2 not merged, 0 skipped. UNKNOWN: the merge of o/r#2 timed out", out)
        self.assertIn("MAIN-GREEN", out)  # the merge before it is still checked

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
                    self.verdicts(comments, "NEEDS_WORK at this head")

    def test_needs_work_that_names_no_head_blocks_until_a_newer_clean(self):
        for bad in (("ZAODEVZ", "Neon review: **NEEDS_WORK** - two blockers"), ("x", "Reviewer: changes needed"),
                    (ME, "Neon looked at this\n\n**NEEDS_WORK**\n- one"), (ME, "NEEDS_WORK\n\nhead " + H)):
            with self.subTest(bad=bad[1][:40]):
                self.verdicts([verdict(), bad], "NEEDS_WORK at this head")
        self.verdicts([(ME, "NEEDS_WORK\n\nhead " + H), verdict()], "NEEDS_WORK at this head")
        self.zm(FakeGitHub([pr()], {1: [("x", "Reviewer: changes needed"), verdict(), CLAUDE]}))
        self.assertEqual(len(self.runner.merges()), 1)

    def test_control_old_head_needs_work_and_a_clean_that_mentions_it_do_not_block(self):
        self.zm(FakeGitHub([pr()], {1: [verdict("NEEDS_WORK", head=H2),
                                        verdict(who="Codex, re-check after NEEDS_WORK at %s" % H[:8])]}))
        self.assertEqual(len(self.runner.merges()), 1)

    def test_a_clean_with_other_words_around_it_is_not_clean(self):
        form = "Seat evaluator verdict (Codex), head %s: %%s\n\nGrading lane: abc\n" % H
        for text in ("NOT **CLEAN** - **NEEDS_WORK**", "NOT **CLEAN**", "**CLEAN** once the blocker is fixed"):
            with self.subTest(text=text):
                self.skipped(FakeGitHub([pr()], {1: [(ME, form % text)]}), "o/r#1  ")
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, form % text)]}), "o/r#1  ")
        self.verdicts([(ME, form % "**CLEAN**" + "\nNEEDS_WORK: two blockers\n")], "NEEDS_WORK at this head")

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
        for comments, title in (([old, verdict()], "Docs: x"), ([verdict()], "Fix: no merge conflicts left"),
                                ([verdict(), ("x", "No merge conflicts.")], "Docs: x")):
            with self.subTest(title=title, n=len(comments)):
                self.zm(FakeGitHub([pr(title=title)], {1: comments}))
                self.assertEqual(len(self.runner.merges()), 1)

    def test_a_newer_verdict_with_another_word_blocks(self):
        for bad in ("Seat evaluator verdict (Codex), head %s: **FAIL**" % H, "VERDICT: BLOCK at " + H,
                    "**VERDICT: FAIL at %s**" % H[:8], "Seat evaluator verdict (Codex), head %s: **UNSURE**" % H,
                    "VERDICT: FAIL", "Seat evaluator verdict (Codex): **BLOCK**"):
            with self.subTest(bad=bad[:50]):
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, bad)]}), "NEEDS_WORK at this head")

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
                self.skipped(FakeGitHub([pr()], {1: [verdict(), (ME, bad)]}), "NEEDS_WORK at this head")

    def test_a_later_plain_fail_or_block(self):
        for bad in ("FAIL", "BLOCK", "Codex: FAIL", "Verdict: REJECTED", "Fail.", "BLOCKED", "REJECTED",
                    "Claude (fresh context): BLOCK", "Codex - FAIL", "> FAIL", "FAIL - two blockers",
                    "Looked again.\n\nCodex: FAIL", "**REJECTED**",
                    "Looked again, **REJECTED - two blockers**"):
            for login in (ME, "anyone"):
                with self.subTest(bad=bad, login=login):
                    self.skipped(FakeGitHub([pr()], {1: [verdict(), (login, bad)]}), "NEEDS_WORK at this head")

    def test_control_fail_words_that_are_not_a_verdict(self):
        for note in ("Red control: without the check, three tests fail.", "The build failed once and passed on a rerun.",
                     "Codex verdict: FAIL at %s" % H2, "The **blocker** from last time is fixed.", "Blocked users page looks right.",
                     "Failed: 0", "FAILED: none.", "Codex: fail closed is what this does.",
                     "Fail-closed behaviour is kept.", "Block-level elements render fine.", "FAIL-closed is kept.",
                     "Codex: fail-closed is kept.", "Verdict: fail-closed is kept.", "Blockers: none", "block.ts reads well.",
                     "The tree was not clean, so I cloned again.", "Cleaned up.", "FAILURE modes are listed."):
            with self.subTest(note=note):
                self.zm(FakeGitHub([pr()], {1: [("x", note), verdict()]} if "verdict" in note else {1: [verdict(), ("x", note)]}))
                self.assertEqual(len(self.runner.merges()), 1)


class SaysNo(Base):
    """A plain no after two CLEANs, in every form of the Dec 23 grade of 42885398, and who may clear it."""
    WORDS = ("FAIL", "BLOCK", "BLOCKED", "REJECTED", "NEEDS_WORK", "NOT CLEAN")

    def left_out(self, *comments):
        """True when the PR is skipped for the no."""
        _, out = self.zm(FakeGitHub([pr()], {1: list(comments)}), "--dry-run")
        self.assertEqual(self.runner.merges(), [])
        return "NEEDS_WORK at this head: " in out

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
            self.skipped(FakeGitHub([pr()], {1: [verdict(), CLAUDE, (ME, text)]}), "NEEDS_WORK at this head")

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
                self.skipped(FakeGitHub([pr()], {1: [verdict(), CLAUDE, (ME, text)]}), "NEEDS_WORK at this head")

    def test_control_a_no_that_names_another_head_in_words_is_history(self):
        for text in ("Codex: NEEDS_WORK at head %s" % H2, "Codex: NEEDS_WORK at %s" % H2[:8], "Codex: FAIL, head `%s`" % H2[:12],
                     "Codex re-grade, head %s: **NEEDS_WORK**" % H2):
            with self.subTest(text=text):
                self.assertFalse(self.left_out((ME, text), CLAUDE))
                self.assertTrue(self.left_out((ME, text.replace(H2, H).replace(H2[:12], H[:12]).replace(H2[:8], H[:8])), CLAUDE))
        self.assertTrue(self.left_out((ME, "Codex: NEEDS_WORK, see run 12345678"), CLAUDE))

    def test_only_the_same_grader_clears_a_no_that_names_no_head(self):
        for word in self.WORDS:
            for name, own, other in (("Codex", verdict(), CLAUDE), ("Claude", CLAUDE, verdict())):
                with self.subTest(word=word, name=name):
                    no = (ME, "%s: %s" % (name, word))
                    self.assertTrue(self.left_out(no, other))
                    self.assertTrue(self.left_out(own, no, other))
                    self.assertFalse(self.left_out(no, own))
                    self.assertFalse(self.left_out(no, other, own))
                    self.assertTrue(self.left_out(no, own, no))

    def test_who_said_it(self):
        lane_only = (ME, "NEEDS_WORK\n\nGrading lane: codex-w1")
        self.assertTrue(self.left_out(lane_only, CLAUDE))
        self.assertFalse(self.left_out(lane_only, verdict()))
        about_codex = (ME, "NEEDS_WORK: Codex missed this\n\nGrading lane: claude-w2")
        self.assertTrue(self.left_out(about_codex, verdict()))
        self.assertFalse(self.left_out(about_codex, verdict(), CLAUDE))
        nobody = (ME, "NEEDS_WORK")
        self.assertTrue(self.left_out(nobody, verdict()))
        self.assertTrue(self.left_out(nobody, CLAUDE))
        self.assertFalse(self.left_out(nobody, CLAUDE, verdict()))
        both = [(ME, "Codex: FAIL"), (ME, "Claude: FAIL")]
        self.assertTrue(self.left_out(*both, verdict()))
        self.assertTrue(self.left_out(*both, CLAUDE))
        self.assertFalse(self.left_out(*both, verdict(), CLAUDE))
        neon = ("ZAODEVZ", "Neon review: **NEEDS_WORK** - two blockers")
        self.assertTrue(self.left_out(neon, verdict(), CLAUDE))
        self.assertFalse(self.left_out(neon, verdict(who="Gemini", lane="w3"), verdict()))

    def test_a_clean_that_does_not_count_clears_nothing(self):
        no = (ME, "Codex: NEEDS_WORK")
        for weak in (verdict(lane="desktop"), verdict(lane="none"), verdict(who="Codex and Claude"), verdict(head=H2),
                     ("stranger", verdict()[1])):
            with self.subTest(weak=weak[1][:60], login=weak[0]):
                self.assertTrue(self.left_out(no, weak, CLAUDE))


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
