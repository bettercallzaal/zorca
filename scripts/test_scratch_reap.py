#!/usr/bin/env python3
"""Tests for scripts/scratch-reap (ORD-2571). Standard library plus git. No network.

Every folder here is made up, under a temp folder. Set SCRATCH_REAP_TEST_DIR
to choose where (default: the system temp folder). The "remotes" are bare repos
in that same temp folder, so --online here asks a local folder, not the network.

Run from the repo root:  python3 scripts/test_scratch_reap.py -v

The suite starts git a few thousand times, which is slow on Windows. To run it
in parts at the same time (3 at most; each test makes its own temp folder, so
the parts share nothing):
  python3 scripts/test_scratch_reap.py --parts 3
One part alone, here the second of three:
  python3 scripts/test_scratch_reap.py --part 2/3
One class or one test, the plain unittest way:
  python3 scripts/test_scratch_reap.py Remotes
  python3 scripts/test_scratch_reap.py Remotes.test_remote_that_is_the_repo_itself

The remotes here are folders on this disk, which the script does not count as
pushed. So every test switches on SCRATCH_REAP_TEST_LOCAL_REMOTES=1, the
script's test switch, except the tests about that rule.

Two modes. The script's default removes only folders that can be made again;
--whole-folder removes the whole job folder. Here `run`, `self.end` and
`self.delete` add --whole-folder, because most tests are about that mode.
`run_default` and `self.end_default` do not. And every `self.end(..., "--delete")`
first runs the default mode with --delete on the same made-up folders and checks
that the job folder is still there and that nothing went except folders with a
name that can be made again, none of them holding a .git. So each case that the
whole-folder mode must keep is also shown kept in the default mode.

Red control: set SCRATCH_REAP_SCRIPT to another copy of the script, for example
the one from an older commit, and the same tests run against that copy. A test
written for a fix must fail there.
  git show OLDER:scripts/scratch-reap > /some/temp/scratch-reap
  SCRATCH_REAP_SCRIPT=/some/temp/scratch-reap python3 scripts/test_scratch_reap.py
A copy from before the two modes (641cc1a or older) has no --whole-folder and
removes whole folders always. For such a copy also set SCRATCH_REAP_OLD_CLI=1:
the switch is then left out and the default-mode steps are skipped.
"""
import atexit
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.environ.get("SCRATCH_REAP_SCRIPT") or os.path.join(HERE, "scratch-reap")
_loader = importlib.machinery.SourceFileLoader("scratch_reap", SCRIPT)
_spec = importlib.util.spec_from_loader("scratch_reap", _loader)
sr = importlib.util.module_from_spec(_spec)
_loader.exec_module(sr)

SWITCH = "SCRATCH_REAP_TEST_LOCAL_REMOTES"
OLD = os.environ.get("SCRATCH_REAP_OLD_CLI") == "1"
REMAKE_NAMES = {"node_modules", ".next", ".pnpm-store", "pnpm-store", "npm-cache"}
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)


def g(cwd, *args):
    subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
                   + list(args), cwd=cwd, check=True, capture_output=True, env=GIT_ENV)


def write(path, text="x\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def link_dir(link, target):
    """Make a junction on Windows, a symlink elsewhere. Neither needs admin."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True, capture_output=True)
    else:
        os.symlink(target, link)


def run_default(*argv):
    """Run the script as given: `end` and `sweep` in the default mode."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sr.main(list(argv))
    return code, out.getvalue() + err.getvalue()


def run(*argv):
    """Run the script; `end` and `sweep` in the --whole-folder mode."""
    argv = list(argv)
    if argv[:1] in (["end"], ["sweep"]) and not OLD:
        argv.insert(1, "--whole-folder")
    return run_default(*argv)


def names_under(folder):
    """Every path under folder, as a tuple of its parts. Never follows a link."""
    found, todo = set(), [(sr.lp(folder), ())]
    while todo:
        d, parts = todo.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            found.add(parts + (e.name,))
            if sr.what_is(e.path) == "dir":
                todo.append((e.path, parts + (e.name,)))
    return found


PAIRS = {}  # ignore text -> a folder with a repo and its remote, made once


def pushed_pair(ignore):
    """A repo with one commit, pushed to a bare repo next to it. Real git makes it
    once for each run of this file; each test gets its own full copy."""
    if ignore not in PAIRS:
        top = tempfile.mkdtemp(dir=os.environ.get("SCRATCH_REAP_TEST_DIR"))
        atexit.register(sr.remove_tree, top)
        bare, repo = os.path.join(top, "bare.git"), os.path.join(top, "repo")
        g(top, "init", "--bare", bare)
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        write(os.path.join(repo, ".gitignore"), ignore)
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "one")
        g(repo, "remote", "add", "origin", bare)
        g(repo, "push", "-u", "origin", "main")
        PAIRS[ignore] = top
    return PAIRS[ignore]


class Base(unittest.TestCase):
    def setUp(self):
        switch = mock.patch.dict(os.environ, {SWITCH: "1"})
        switch.start()
        self.addCleanup(switch.stop)
        self.top = tempfile.mkdtemp(dir=os.environ.get("SCRATCH_REAP_TEST_DIR"))
        self.addCleanup(sr.remove_tree, self.top)  # the tested remover: never follows a link
        self.root = os.path.join(self.top, "scratch")
        self.outside = os.path.join(self.top, "real-work")
        os.mkdir(self.root)
        write(os.path.join(self.outside, "precious.txt"), "do not lose\n")
        self.bare = None

    def make(self, job="job1", *extra):
        code, out = run("make", "--root", self.root, "--job", job, *extra)
        self.assertEqual(code, 0, out)
        return os.path.join(self.root, job)

    def clean_repo(self, folder, name="repo", ignore="node_modules/\n"):
        """A repo inside the job folder with one commit, pushed to its own made-up remote."""
        made = pushed_pair(ignore)
        self.bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        shutil.copytree(os.path.join(made, "bare.git"), self.bare, dirs_exist_ok=True)
        repo = os.path.join(folder, name)
        shutil.copytree(os.path.join(made, "repo"), repo)
        g(repo, "remote", "set-url", "origin", self.bare)
        g(repo, "update-index", "--refresh")
        return repo

    def receipt(self, job="job1"):
        write(sr.receipt_path(self.root, job), "what the job did\n")

    both = True  # False in a test whose mocks must only see the whole-folder run

    def end_default(self, job="job1", *extra):
        return run_default("end", "--root", self.root, "--job", job, *extra)

    def default_first(self, job):
        """The default mode, with --delete, on the same folders: it may only take
        folders that can be made again, never the job folder, never a .git."""
        folder = os.path.join(self.root, job)
        there = sr.what_is(folder) == "dir"
        before = names_under(folder) if there else set()
        code, out = self.end_default(job, "--delete")
        self.assertNotIn("all clean", out.lower(), out)
        if not there:
            return
        self.assertTrue(os.path.isdir(folder), "default mode removed the job folder\n" + out)
        for parts in sorted(before - names_under(folder)):
            self.assertTrue(REMAKE_NAMES & set(parts),
                            "default mode removed %s\n%s" % ("/".join(parts), out))
            self.assertNotIn(".git", parts, "default mode removed a .git\n" + out)

    def end(self, job="job1", *extra):
        if "--delete" in extra and self.both and not OLD:
            self.default_first(job)
        return run("end", "--root", self.root, "--job", job, *extra)

    def delete(self, job="job1", *extra):
        return self.end(job, "--delete", "--online", *extra)

    def ready(self):
        """A job folder with one clean, pushed repo and a receipt."""
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder)
        self.receipt()

    def commit(self, repo, name="b.txt", msg="two"):
        write(os.path.join(repo, name))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", msg)

    def snapshot(self):
        """Every path under the temp folder, with the bytes of each state file."""
        snap = {}
        for d, dirs, files in os.walk(self.top):
            if ".git" in dirs:
                dirs.remove(".git")
            for n in dirs:
                snap[os.path.join(d, n)] = None
            for n in files:
                p = os.path.join(d, n)
                snap[p] = None
                if sr.STATE_DIR in p:
                    with open(p, "rb") as f:
                        snap[p] = f.read()
        return snap

    def ledger_add(self, obj):
        with open(sr.ledger_path(self.root), "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")

    def assertKept(self, folder, code, out, needle):
        self.assertEqual(code, 1, out)
        self.assertIn("KEPT", out)
        self.assertIn(needle, out)
        self.assertTrue(os.path.isdir(folder), "folder must still be there")


class HappyPath(Base):
    def test_dry_run_is_default_and_removes_nothing(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        code, out = self.end()
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE", out)
        self.assertTrue(os.path.isfile(os.path.join(folder, "repo", "a.txt")))

    def test_delete_removes_a_saved_pushed_folder(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        write(os.path.join(repo, "node_modules", "pkg", "index.js"))  # ignored by git
        write(os.path.join(folder, "node_modules", "x.js"))  # throwaway by name
        self.receipt()
        code, out = self.end("job1", "--delete", "--online")
        self.assertEqual(code, 0, out)
        self.assertIn("REMOVED", out)
        self.assertFalse(os.path.lexists(folder))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tremoved\tnot on disk", out)


class Unsaved(Base):
    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder)
        self.receipt()

    def test_changed_file(self):
        write(os.path.join(self.repo, "a.txt"), "edited\n")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "unsaved file")

    def test_untracked_file(self):
        write(os.path.join(self.repo, "new.txt"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "unsaved file")

    def test_staged_file(self):
        write(os.path.join(self.repo, "new.txt"))
        g(self.repo, "add", "new.txt")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "unsaved file")

    def test_stash(self):
        write(os.path.join(self.repo, "a.txt"), "edited\n")
        g(self.repo, "stash")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "stashed work")

    def test_loose_file_outside_any_repo(self):
        write(os.path.join(self.folder, "notes.txt"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "loose file")

    def test_named_scratch_folder_is_not_loose(self):
        write(os.path.join(self.folder, "logs", "run.log"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "loose file")
        code, out = self.end("job1", "--delete", "--online", "--scratch", "logs")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.folder))

    def test_keep_file(self):
        write(os.path.join(self.folder, "KEEP"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "marked to keep")

    def test_no_receipt(self):
        os.remove(sr.receipt_path(self.root, "job1"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "no receipt")

    def test_empty_receipt(self):
        write(sr.receipt_path(self.root, "job1"), "")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "receipt is empty")

    def test_reason_is_written_to_kept_file(self):
        write(os.path.join(self.repo, "new.txt"))
        self.end("job1", "--delete", "--online")
        with open(os.path.join(self.root, sr.STATE_DIR, "kept.jsonl"), encoding="utf-8") as f:
            line = json.loads(f.readlines()[-1])
        self.assertEqual(line["job"], "job1")
        self.assertIn("unsaved file", " ".join(line["why"]))


class Unpushed(Base):
    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.receipt()

    def test_commit_not_pushed(self):
        repo = self.clean_repo(self.folder)
        write(os.path.join(repo, "b.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "two")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "not pushed")

    def test_side_branch_not_pushed(self):
        repo = self.clean_repo(self.folder)
        g(repo, "checkout", "-b", "side")
        write(os.path.join(repo, "b.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "two")
        g(repo, "checkout", "main")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "refs/heads/side has 1 commit")

    def test_no_remote(self):
        repo = os.path.join(self.folder, "repo")
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "one")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "no remote")

    def test_online_catches_a_push_the_remote_no_longer_has(self):
        repo = self.clean_repo(self.folder)
        g(self.bare, "update-ref", "-d", "refs/heads/main")  # remote lost the branch
        code, out = self.end("job1")  # offline: local record still says pushed
        self.assertEqual(code, 0, out)
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"),
                        "not found among the remote's tips")
        self.assertTrue(os.path.isdir(repo))

    def test_online_remote_unreachable(self):
        repo = self.clean_repo(self.folder)
        g(repo, "remote", "set-url", "origin", os.path.join(self.top, "nowhere.git"))
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"),
                        "could not reach remote")

    def test_worktree_of_an_outside_repo(self):
        main = os.path.join(self.top, "main-repo")
        os.mkdir(main)
        g(main, "init")
        write(os.path.join(main, "a.txt"))
        g(main, "add", "-A")
        g(main, "commit", "-m", "one")
        g(main, "worktree", "add", os.path.join(self.folder, "wt"), "-b", "wt")
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "git worktree remove")

    def test_broken_git_read_is_not_taken_for_clean(self):
        repo = self.clean_repo(self.folder)
        with mock.patch.object(sr, "git", return_value=(False, "")):
            self.assertKept(self.folder, *self.end("job1", "--delete", "--online"), "git could not read it")
        self.assertTrue(os.path.isdir(repo))


class NotMine(Base):
    def test_folder_that_was_there_before(self):
        self.make("some-job")  # so the root has my list
        old = os.path.join(self.root, "old-work")
        write(os.path.join(old, "file.txt"))
        code, out = run("make", "--root", self.root, "--job", "old-work")
        self.assertEqual(code, 2, out)
        self.assertIn("already there", out)
        self.assertKept(old, *self.end("old-work", "--delete", "--online"), "not in my list")
        self.assertTrue(os.path.isfile(os.path.join(old, "file.txt")))

    def test_forged_marker_without_a_list_line(self):
        self.make("some-job")
        fake = os.path.join(self.root, "fake")
        write(os.path.join(fake, sr.MARKER), json.dumps({"job": "fake", "token": "abc"}))
        self.assertKept(fake, *self.end("fake", "--delete", "--online"), "not in my list")

    def test_marker_token_changed(self):
        folder = self.make()
        self.receipt()
        write(os.path.join(folder, sr.MARKER), json.dumps({"job": "job1", "token": "wrong"}))
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "token does not match")

    def test_marker_missing(self):
        folder = self.make()
        self.receipt()
        os.remove(os.path.join(folder, sr.MARKER))
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "marker file is missing")

    def test_folder_swapped_for_another(self):
        folder = self.make()
        self.receipt()
        with open(os.path.join(folder, sr.MARKER), encoding="utf-8") as f:
            marker = f.read()
        os.rename(folder, folder + "-moved")
        write(os.path.join(folder, sr.MARKER), marker)  # same token, new folder
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "file id differs")

    def test_job_folder_swapped_for_a_link_to_real_work(self):
        folder = self.make()
        self.receipt()
        os.rename(folder, folder + "-moved")
        link_dir(folder, self.outside)
        code, out = self.end("job1", "--delete", "--online")
        self.assertEqual(code, 1, out)
        self.assertIn("link or junction", out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_bad_job_names(self):
        self.make("some-job")
        for name in ("../real-work", "a/b", "DELETE-ME-old", "delete-me", ".zao-jobs", ""):
            code, out = run("make", "--root", self.root, "--job", name)
            self.assertEqual(code, 2, (name, out))
        code, out = self.end("../real-work", "--delete", "--online")
        self.assertEqual(code, 1, out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_root_may_not_be_a_drive_or_missing(self):
        drive = os.path.splitdrive(os.path.abspath(self.top))[0] + os.sep
        for root in (drive, os.path.join(self.top, "nope")):
            code, out = run("sweep", "--root", root, "--delete", "--online")
            self.assertEqual(code, 2, out)


class Links(Base):
    def test_link_out_of_the_folder_refuses(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        link_dir(os.path.join(folder, "node_modules"), self.outside)
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "points outside the folder")
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_link_inside_the_folder_is_fine_and_removed_as_a_link(self):
        folder = self.make("job1", "--scratch", "store")
        self.clean_repo(folder)
        self.receipt()
        write(os.path.join(folder, "store", "pkg", "index.js"))
        link_dir(os.path.join(folder, "node_modules"), os.path.join(folder, "store", "pkg"))
        code, out = self.end("job1", "--delete", "--online")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(folder))

    def test_remover_never_goes_through_a_link(self):
        victim = os.path.join(self.top, "victim")
        write(os.path.join(victim, "sub", "f.txt"))
        link_dir(os.path.join(victim, "sub", "out"), self.outside)
        sr.remove_tree(victim)
        self.assertFalse(os.path.lexists(victim))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_refused_delete_is_blocked_and_stops(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        calls = []

        def refuse(p, *a, **k):
            calls.append(p)
            raise PermissionError(13, "refused by hook", p)

        with mock.patch.object(sr.os, "unlink", refuse), \
                mock.patch.object(sr, "win_delete_readonly", return_value=False, create=True), \
                mock.patch.object(sr.os, "chmod", lambda *a, **k: None):
            code, out = self.end("job1", "--delete", "--online")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("refused by hook", out)
        self.assertLessEqual(len(calls), 2, "must stop at the first refusal")
        self.assertTrue(os.path.isfile(os.path.join(folder, sr.MARKER)), "marker goes last")
        self.assertTrue(os.path.isdir(repo))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)

    def test_stopped_removal_of_a_repo_is_kept_for_a_person(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        real_rmdir, seen = os.rmdir, []

        def refuse_git_dir(p, *a, **k):  # let files go, then refuse one folder
            if os.path.basename(p) == ".git":
                seen.append(p)
                raise PermissionError(13, "refused", p)
            return real_rmdir(p, *a, **k)

        with mock.patch.object(sr.os, "rmdir", refuse_git_dir):
            code, out = self.delete()
        self.assertEqual(code, 2, out)
        self.assertEqual(len(seen), 1)
        self.assertTrue(os.path.isfile(os.path.join(folder, sr.MARKER)), "marker goes last")
        self.assertTrue(os.path.isdir(repo))  # half removed: git can no longer read it
        code, out = run("sweep", "--root", self.root, "--delete", "--online",
                        "--stale-hours", "0")
        self.assertKept(folder, code, out, "a removal was started before and stopped")
        self.assertIn("git could not read it", out)

    def test_stopped_removal_still_refuses_a_swapped_folder(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        with mock.patch.object(sr, "remove_tree", side_effect=sr.Blocked("refused")):
            self.assertEqual(self.end("job1", "--delete", "--online")[0], 2)
        os.rename(folder, folder + "-moved")
        write(os.path.join(folder, "real.txt"))
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "file id differs")

    def test_paths_longer_than_260_characters(self):
        folder = self.make("job1", "--scratch", "store")
        self.clean_repo(folder)
        self.receipt()
        deep = sr.lp(os.path.join(folder, "store", *["d" * 50] * 6))
        os.makedirs(deep)
        with open(os.path.join(deep, "f.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assertGreater(len(deep), 300)
        code, out = self.end("job1", "--delete", "--online")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(folder))


class CrashSweep(Base):
    def old(self, folder, hours=48):
        t = time.time() - hours * 3600
        for d, dirs, files in os.walk(folder):
            for n in dirs + files:
                os.utime(os.path.join(d, n), (t, t))
        os.utime(folder, (t, t))

    def test_sweep_after_a_crash(self):
        stranger = os.path.join(self.root, "someone-elses")
        write(os.path.join(stranger, "file.txt"))
        clean = self.make("crashed-clean")
        self.clean_repo(clean)
        self.receipt("crashed-clean")
        dirty = self.make("crashed-dirty")
        write(os.path.join(self.clean_repo(dirty), "unsaved.txt"))
        self.receipt("crashed-dirty")
        live = self.make("still-running")
        self.clean_repo(live)
        self.receipt("still-running")
        self.old(clean)
        self.old(dirty)

        code, out = run("sweep", "--root", self.root)  # dry run first
        self.assertEqual(code, 1, out)
        self.assertIn("WOULD-REMOVE", out)
        self.assertTrue(os.path.isdir(clean))

        code, out = run("sweep", "--root", self.root, "--delete", "--online")
        self.assertEqual(code, 1, out)  # one folder was kept
        self.assertFalse(os.path.lexists(clean), out)
        self.assertTrue(os.path.isfile(os.path.join(dirty, "repo", "unsaved.txt")))
        self.assertIn("unsaved file", out)
        self.assertTrue(os.path.isdir(live))
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isfile(os.path.join(stranger, "file.txt")))
        self.assertIn("1 other item(s)", out)

    def test_sweep_picks_up_a_job_that_ended_but_was_kept(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "no receipt")
        self.receipt()
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
        self.assertEqual(code, 0, out)  # ended, but changed just now: still in use
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isdir(repo))
        code, out = run("sweep", "--root", self.root, "--delete", "--online",
                        "--stale-hours", "0")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(repo))

    def test_sweep_where_there_is_no_list_refuses_and_writes_nothing(self):
        write(os.path.join(self.root, "someone-elses", "file.txt"))
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
        self.assertEqual(code, 2, out)
        self.assertIn("not a scratch root", out)
        self.assertFalse(os.path.lexists(os.path.join(self.root, sr.STATE_DIR)))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "someone-elses", "file.txt")))


class IgnoredFiles(Base):
    """B1: a file git ignores is not on GitHub. Only plain build output may go."""

    def test_ignored_env_recording_and_notes_keep_the_folder(self):
        folder = self.make()
        repo = self.clean_repo(folder, ignore=".env\nrecordings/\nnotes/\n")
        self.receipt()
        write(os.path.join(repo, ".env"), "TOKEN=SECRET-VALUE-1\n")
        write(os.path.join(repo, "recordings", "call.wav"), "SECRET-VALUE-2\n")
        write(os.path.join(repo, "notes", "private.md"), "SECRET-VALUE-3\n")
        code, out = self.end()  # dry run says the same
        self.assertEqual(code, 1, out)
        code, out = self.delete()
        self.assertKept(folder, code, out, "ignored file")
        for path in (".env", "recordings/call.wav", "notes/private.md"):
            self.assertIn(path, out)
            self.assertTrue(os.path.isfile(os.path.join(repo, *path.split("/"))))
        with open(os.path.join(self.root, sr.STATE_DIR, "kept.jsonl"), encoding="utf-8") as f:
            kept = f.read()
        self.assertNotIn("SECRET-VALUE", out + kept, "paths only, never content")

    def test_ignored_build_output_is_removed(self):
        folder = self.make()
        repo = self.clean_repo(folder, ignore="node_modules/\n.next/\ndist/\n__pycache__/\n")
        self.receipt()
        for name in ("node_modules", ".next", "dist", "__pycache__"):
            write(os.path.join(repo, name, "sub", "built.js"))
        write(os.path.join(repo, "packages", "a", "dist", "out.js"))
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(folder))

    def test_other_ignored_folder_needs_to_be_named(self):
        folder = self.make()
        repo = self.clean_repo(folder, ignore="out/\n")
        self.receipt()
        write(os.path.join(repo, "out", "bundle.js"))
        self.assertKept(folder, *self.delete(), "out/bundle.js")
        code, out = self.delete("job1", "--scratch", "out")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(folder))


class NestedRepos(Base):
    """B2: every repo or worktree, at any depth, gets the full check."""

    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder, ignore=".worktrees/\ntmp/\nnode_modules/\n")
        self.receipt()

    def worktree(self):
        wt = os.path.join(self.repo, ".worktrees", "w")
        g(self.repo, "worktree", "add", "--detach", wt)
        return wt

    def inner_clone(self):
        inner = os.path.join(self.repo, "tmp", "inner")
        os.makedirs(os.path.dirname(inner))
        g(self.repo, "clone", self.bare, inner)
        return inner

    def test_untracked_file_in_a_worktree_in_an_ignored_folder(self):
        write(os.path.join(self.worktree(), "new.txt"))
        self.assertKept(self.folder, *self.delete(), "unsaved file")

    def test_unpushed_commit_on_a_worktree_in_an_ignored_folder(self):
        self.commit(self.worktree())
        self.assertKept(self.folder, *self.delete(), "not pushed")

    def test_unpushed_commit_in_a_clone_in_an_ignored_folder(self):
        self.commit(self.inner_clone())
        self.assertKept(self.folder, *self.delete(), "not pushed")

    def test_loose_file_next_to_a_worktree_in_an_ignored_folder(self):
        self.worktree()
        write(os.path.join(self.repo, ".worktrees", "stray.txt"))
        self.assertKept(self.folder, *self.delete(), ".worktrees/stray.txt")

    def test_clean_pushed_worktree_and_clone_in_ignored_folders_are_removed(self):
        self.worktree()
        self.inner_clone()
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.folder))

    def test_repo_inside_a_throwaway_folder_is_checked(self):
        dep = os.path.join(self.folder, "node_modules", "dep")
        os.makedirs(dep)
        g(dep, "init")
        self.commit(dep, "work.txt", "never pushed")
        self.assertKept(self.folder, *self.delete(), "no remote")
        self.assertTrue(os.path.isfile(os.path.join(dep, "work.txt")))


class StoppedRemoval(Base):
    """B3: after a removal stopped half way, the next run checks everything again."""

    def setUp(self):
        super().setUp()
        self.folder = self.make()
        write(os.path.join(self.folder, "node_modules", "pkg", "index.js"))
        self.receipt()
        real_rmdir = os.rmdir

        def refuse(p, *a, **k):
            if os.path.basename(p) == "node_modules":
                raise PermissionError(13, "refused", p)
            return real_rmdir(p, *a, **k)

        with mock.patch.object(sr.os, "rmdir", refuse):
            code, out = self.delete()
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertTrue(os.path.isdir(self.folder))

    def test_keep_file_added_after_the_stop(self):
        write(os.path.join(self.folder, "KEEP"))
        self.assertKept(self.folder, *self.delete(), "marked to keep")

    def test_loose_file_added_after_the_stop(self):
        write(os.path.join(self.folder, "rescued-notes.md"))
        self.assertKept(self.folder, *self.delete(), "loose file")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "rescued-notes.md")))

    def test_unpushed_repo_added_after_the_stop(self):
        repo = self.clean_repo(self.folder)
        self.commit(repo)
        self.assertKept(self.folder, *self.delete(), "not pushed")

    def test_receipt_gone_after_the_stop(self):
        os.remove(sr.receipt_path(self.root, "job1"))
        self.assertKept(self.folder, *self.delete(), "no receipt")

    def test_sweep_checks_again_too(self):
        write(os.path.join(self.folder, "rescued-notes.md"))
        code, out = run("sweep", "--root", self.root, "--delete", "--online",
                        "--stale-hours", "0")
        self.assertKept(self.folder, code, out, "loose file")

    def test_nothing_new_since_the_stop_is_finished(self):
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertIn("REMOVED", out)
        self.assertFalse(os.path.lexists(self.folder))


class LastLook(Base):
    """S1: ownership is asked again right before the first delete."""

    def after_checks(self, change):
        real = sr.reasons_to_keep

        def slow(*a, **k):
            why = real(*a, **k)
            change()
            return why

        return mock.patch.object(sr, "reasons_to_keep", slow)

    def test_folder_swapped_while_it_was_being_checked(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()

        def swap():
            os.rename(folder, folder + "-moved")
            write(os.path.join(folder, "by-hand", "notes.md"))

        with self.after_checks(swap):
            code, out = self.delete()
        self.assertEqual(code, 1, out)
        self.assertIn("KEPT", out)
        self.assertTrue(os.path.isfile(os.path.join(folder, "by-hand", "notes.md")))
        self.assertTrue(os.path.isdir(folder + "-moved"))

    def test_keep_file_added_while_it_was_being_checked(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        with self.after_checks(lambda: write(os.path.join(folder, "KEEP"))):
            self.assertKept(folder, *self.delete(), "marked to keep")


class OnlineOnly(Base):
    """S2: --delete always needs a fresh answer from the remote."""

    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder)
        self.receipt()

    def test_end_delete_without_online_is_refused_and_writes_nothing(self):
        self.both = False  # this test is about what the refused run alone writes
        before = self.snapshot()
        code, out = self.end("job1", "--delete")
        self.assertEqual(code, 2, out)
        self.assertIn("--delete needs --online", out)
        self.assertEqual(before, self.snapshot())

    def test_sweep_delete_without_online_is_refused_and_writes_nothing(self):
        before = self.snapshot()
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 2, out)
        self.assertEqual(before, self.snapshot())

    def test_local_note_about_the_remote_moved_by_hand(self):
        self.commit(self.repo)
        g(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")  # says pushed; is not
        self.assertEqual(self.end("job1", "--delete")[0], 2)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "b.txt")))
        self.assertKept(self.folder, *self.delete(), "not found among the remote's tips")

    def test_remote_unreachable_never_deletes(self):
        g(self.repo, "remote", "set-url", "origin", os.path.join(self.top, "nowhere.git"))
        self.assertEqual(self.end("job1", "--delete")[0], 2)
        self.assertKept(self.folder, *self.delete(), "could not reach remote")


class WritesNothing(Base):
    """S3: a dry run or a refused run writes nothing anywhere."""

    def test_dry_run_that_would_remove_writes_nothing(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        before = self.snapshot()
        code, out = self.end("job1", "--online")
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE", out)
        self.assertEqual(before, self.snapshot())

    def test_dry_run_that_keeps_writes_nothing(self):
        folder = self.make()
        write(os.path.join(self.clean_repo(folder), "new.txt"))
        before = self.snapshot()
        self.assertKept(folder, *self.end(), "unsaved file")
        code, out = run("sweep", "--root", self.root, "--stale-hours", "0")
        self.assertEqual(code, 1, out)
        self.assertEqual(before, self.snapshot())

    def test_dry_run_end_does_not_cut_the_quiet_hours_short(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        self.end()
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isdir(folder))

    def test_wrong_root_is_refused_and_nothing_is_made_there(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        before = self.snapshot()
        for root in (self.top, folder, self.outside):  # parent, the job folder, real work
            for argv in (("end", "--root", root, "--job", "job1", "--delete", "--online"),
                         ("end", "--root", root, "--job", "repo"),
                         ("sweep", "--root", root, "--delete", "--online"),
                         ("list", "--root", root)):
                code, out = run(*argv)
                self.assertEqual(code, 2, (argv, out))
                self.assertIn("not a scratch root", out)
        self.assertEqual(before, self.snapshot())


class Lower(Base):
    """L1 to L8, and the receipt that is a folder."""

    def test_list_line_and_marker_with_no_token_are_not_mine(self):  # L1
        self.make("some-job")
        forged = os.path.join(self.root, "forged")
        write(os.path.join(forged, "by-hand.txt"))
        write(os.path.join(forged, sr.MARKER), json.dumps({"job": "forged"}))
        self.ledger_add({"ev": "made", "job": "forged"})
        self.receipt("forged")
        self.assertKept(forged, *self.end("forged"), "no token")
        self.assertKept(forged, *self.delete("forged"), "no token")

    def test_list_line_with_a_token_but_no_file_id_is_not_mine(self):  # L1
        self.make("some-job")
        forged = os.path.join(self.root, "forged")
        write(os.path.join(forged, sr.MARKER), json.dumps({"job": "forged", "token": "abc"}))
        self.ledger_add({"ev": "made", "job": "forged", "token": "abc"})
        self.receipt("forged")
        self.assertKept(forged, *self.delete("forged"), "no file id")

    def test_commit_only_on_a_local_tag(self):  # L2
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        self.commit(repo)
        g(repo, "tag", "keep-this")
        g(repo, "reset", "--hard", "HEAD~1")
        self.assertKept(folder, *self.delete(), "refs/tags/keep-this has 1 commit")

    def test_edit_hidden_with_skip_worktree(self):  # L2
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        g(repo, "update-index", "--skip-worktree", "a.txt")
        write(os.path.join(repo, "a.txt"), "edited, and hidden from git status\n")
        self.assertKept(folder, *self.delete(), "hidden from git status")

    def test_read_only_hard_link_keeps_the_flag_on_the_outside_file(self):  # L3
        folder = self.make()
        self.receipt()
        store = os.path.join(self.outside, "store.bin")
        write(store, "shared\n")
        os.makedirs(os.path.join(folder, "node_modules"))
        os.link(store, os.path.join(folder, "node_modules", "store.bin"))
        os.chmod(store, stat.S_IREAD)
        self.addCleanup(os.chmod, store, stat.S_IWRITE | stat.S_IREAD)
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(folder))
        with open(store, encoding="utf-8") as f:
            self.assertEqual(f.read(), "shared\n")
        self.assertFalse(os.stat(store).st_mode & stat.S_IWRITE, "still read-only")

    def test_failed_read_of_the_git_folder_is_a_failed_check(self):  # L4
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        real = sr.git

        def no_git_dir(repo, *args, **kw):
            return (False, "") if "--git-dir" in args else real(repo, *args, **kw)

        with mock.patch.object(sr, "git", no_git_dir):
            self.assertKept(folder, *self.delete(), "can not be ruled out")

    def test_end_on_a_job_already_removed_is_nothing_to_do(self):  # L5
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        self.assertEqual(self.delete()[0], 0)
        before = self.snapshot()
        for argv in (("job1",), ("job1", "--delete", "--online")):
            code, out = self.end(*argv)
            self.assertEqual(code, 0, out)
            self.assertIn("GONE", out)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(os.path.lexists(os.path.join(self.root, sr.STATE_DIR, "kept.jsonl")))

    def test_folder_put_back_under_a_removed_job_name_is_not_mine(self):  # L5
        folder = self.make()
        self.receipt()
        self.assertEqual(self.delete()[0], 0)
        write(os.path.join(folder, "new-work.txt"))
        self.assertKept(folder, *self.delete(), "already removed")

    def test_list_line_whose_job_is_not_text_does_not_crash(self):  # L6
        self.make()
        self.ledger_add({"ev": "made", "job": ["a", "list"]})
        self.ledger_add({"ev": "ended", "job": {"a": 1}})
        for argv in (("list",), ("sweep",)):
            code, out = run(argv[0], "--root", self.root)
            if OLD:
                self.assertEqual(code, 0, out)
                continue
            self.assertEqual(code, 1, out)  # it did not crash, and it says what it did not read
            self.assertIn("NOT-READ", out)
            self.assertIn("2 line(s) of my list could not be read", out)

    def test_online_check_does_not_start_git_twice_per_remote_tag(self):  # L7
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        for i in range(40):
            g(repo, "tag", "-a", "v%d" % i, "-m", "tag %d" % i)  # each its own id
        g(repo, "push", "origin", "--tags")
        self.commit(repo)  # not on the remote, so nothing there matches it
        g(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        real, calls = sr.git, []

        def counted(*a, **k):
            calls.append(a)
            return real(*a, **k)

        with mock.patch.object(sr, "git", counted):
            self.assertKept(folder, *self.end("job1", "--online"), "not found among the remote's tips")
        self.assertLess(len(calls), 80, "one git start per ref at most, to name what failed")

    def test_receipt_that_is_a_folder(self):  # the receipt must be a real file
        folder = self.make()
        self.clean_repo(folder)
        write(os.path.join(sr.receipt_path(self.root, "job1"), "inner.txt"), "not a receipt\n")
        self.assertKept(folder, *self.delete(), "receipt is not a plain file")

    def test_receipt_with_only_blank_space(self):  # L8, as far as code can go
        folder = self.make()
        self.clean_repo(folder)
        write(sr.receipt_path(self.root, "job1"), " \n\t\n")
        self.assertKept(folder, *self.delete(), "receipt is empty")


class Ready(Base):
    """A job folder with one clean, pushed repo and a receipt."""

    def setUp(self):
        super().setUp()
        self.ready()

    def assertWouldGo(self):
        code, out = self.end()
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE", out)


class LongPath(Ready):
    """Fix 1: git status must see a file in a folder over 260 characters deep."""

    def test_untracked_file_in_a_folder_over_260_characters(self):
        deep = sr.lp(os.path.join(self.repo, *["d" * 50] * 6))
        os.makedirs(deep)
        with open(os.path.join(deep, "untracked-notes.md"), "w", encoding="utf-8") as f:
            f.write("only here\n")
        self.assertGreater(len(deep), 300)
        self.assertKept(self.folder, *self.end(), "unsaved file")
        self.assertKept(self.folder, *self.delete(), "unsaved file")
        self.assertTrue(os.path.isfile(os.path.join(deep, "untracked-notes.md")))

    def test_a_git_warning_on_status_is_not_taken_for_clean(self):
        real = subprocess.run

        def warn(cmd, *a, **k):
            r = real(cmd, *a, **k)
            if "status" in cmd:  # what Git for Windows does on a folder it can not open
                r.stderr = "warning: could not open directory 'deep/': Filename too long\n"
            return r

        with mock.patch.object(sr.subprocess, "run", warn):
            self.assertKept(self.folder, *self.delete(), "git status failed or gave a warning")
        self.assertTrue(os.path.isdir(self.repo))


class LeftBehind(Ready):
    """Fix 2: a commit that no branch points at any more is still work."""

    NEEDLE = "no branch or tag points at any more"

    def test_commit_left_on_a_detached_head(self):
        g(self.repo, "checkout", "--detach")
        self.commit(self.repo)
        g(self.repo, "checkout", "main")
        self.assertKept(self.folder, *self.end(), self.NEEDLE)
        self.assertKept(self.folder, *self.delete(), self.NEEDLE)

    def test_commit_on_a_branch_that_was_deleted(self):
        g(self.repo, "checkout", "-b", "side")
        self.commit(self.repo)
        g(self.repo, "checkout", "main")
        g(self.repo, "branch", "-D", "side")
        self.assertKept(self.folder, *self.delete(), self.NEEDLE)

    def test_commit_undone_with_reset(self):
        self.commit(self.repo)
        g(self.repo, "reset", "--hard", "origin/main")
        self.assertKept(self.folder, *self.delete(), self.NEEDLE)

    def test_stash_that_was_dropped(self):
        write(os.path.join(self.repo, "a.txt"), "edited\n")
        g(self.repo, "stash")
        g(self.repo, "stash", "drop")
        self.assertKept(self.folder, *self.end(), self.NEEDLE)
        self.assertKept(self.folder, *self.delete(), self.NEEDLE)

    def test_failed_fsck_is_a_failed_check(self):
        real = sr.git

        def no_fsck(repo, *args, **kw):
            return (False, "") if "fsck" in args else real(repo, *args, **kw)

        with mock.patch.object(sr, "git", no_fsck):
            self.assertKept(self.folder, *self.delete(), "could not list the commits")


class CallerGitVariables(Base):
    """Fix 3: GIT_ variables of the caller must not reach git."""

    def test_git_dir_pointing_at_a_clean_repo_in_the_folder(self):
        folder = self.make()
        clean = self.clean_repo(folder, "clean")
        work = os.path.join(folder, "work")
        g(folder, "clone", self.bare, work)
        g(work, "checkout", "-b", "feat")
        self.commit(work)
        g(work, "checkout", "main")
        self.receipt()
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(clean, ".git")}):
            self.assertKept(folder, *self.end(), "refs/heads/feat has 1 commit")
            self.assertKept(folder, *self.delete(), "refs/heads/feat has 1 commit")
        self.assertTrue(os.path.isfile(os.path.join(work, ".git", "HEAD")))

    def test_no_git_variable_of_the_caller_is_passed_on(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        real, envs = subprocess.run, []

        def spy(cmd, *a, **k):
            envs.append(k.get("env"))
            return real(cmd, *a, **k)

        mine = {"GIT_DIR": "x", "GIT_WORK_TREE": "x", "GIT_INDEX_FILE": "x", "git_config": "x"}
        with mock.patch.object(sr.subprocess, "run", spy):
            sr.git(os.path.join(folder, "repo"), "rev-parse", "HEAD")
            with mock.patch.dict(os.environ, mine):
                sr.git(os.path.join(folder, "repo"), "rev-parse", "HEAD")
        self.assertEqual(len(envs), 2)
        for env in envs:
            self.assertIsNotNone(env)
            for name in env:
                if name.upper().startswith("GIT_"):
                    self.assertIn(name, ("GIT_OPTIONAL_LOCKS", "GIT_TERMINAL_PROMPT",
                                         "GIT_DISCOVERY_ACROSS_FILESYSTEM"))
            # round 5: git must look for a repo above across a disk boundary
            self.assertEqual(env.get("GIT_DISCOVERY_ACROSS_FILESYSTEM"), "1")


class Remotes(Base):
    """Fix 4: which remotes count as pushed."""

    def lonely(self, folder):
        """A repo with one commit that is on no remote at all."""
        repo = os.path.join(folder, "repo")
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "only here")
        return repo

    def test_remote_that_is_the_repo_itself(self):
        folder = self.make()
        repo = self.lonely(folder)
        self.receipt()
        g(repo, "remote", "add", "origin", repo)
        g(repo, "fetch", "origin")
        self.assertKept(folder, *self.end(), "never counts as pushed")
        self.assertKept(folder, *self.delete(), "never counts as pushed")
        self.assertTrue(os.path.isfile(os.path.join(repo, "a.txt")))

    def test_remote_that_is_a_dot(self):
        folder = self.make()
        repo = self.lonely(folder)
        self.receipt()
        g(repo, "remote", "add", "origin", ".")
        g(repo, "fetch", "origin")
        self.assertKept(folder, *self.delete(), "never counts as pushed")

    def test_two_repos_in_the_folder_that_point_at_each_other(self):
        folder = self.make()
        one = self.lonely(folder)
        two = os.path.join(folder, "two")
        g(folder, "clone", one, two)
        g(one, "remote", "add", "origin", "file:///" + two.replace(os.sep, "/").lstrip("/"))
        g(one, "fetch", "origin")
        self.receipt()
        code, out = self.delete()
        self.assertKept(folder, code, out, "never counts as pushed")
        self.assertEqual(out.count("never counts as pushed"), 2, out)

    def test_folder_on_this_disk_does_not_count_without_the_test_switch(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        code, out = self.end()
        self.assertEqual(code, 0, out)  # with the switch, as in every other test
        self.assertIn("TEST-SWITCH", out)
        with mock.patch.dict(os.environ):
            del os.environ[SWITCH]
            self.assertKept(folder, *self.end(), "is a folder on this disk")
            code, out = self.delete()
            self.assertKept(folder, code, out, "is a folder on this disk")
            self.assertNotIn("TEST-SWITCH", out)
        self.assertTrue(os.path.isfile(os.path.join(repo, "a.txt")))

    def test_how_an_address_is_placed(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        top = sr.norm(sr.lp(folder))
        for url, kind in (("https://github.com/o/r.git", "net"),
                          ("https://user@example.invalid/o/r.git", "net"),
                          ("ssh://git@github.com:22/o/r.git", "net"),
                          ("git@github.com:o/r.git", "net"),
                          ("gh-alias:o/r.git", "net"),
                          ("https://localhost/o/r.git", "odd"),
                          ("git@localhost:o/r.git", "odd"),
                          ("ext::sh -c x", "odd"),
                          ("ftp://host/r.git", "odd"),
                          (".", "inside"),
                          ("../other", "inside"),
                          (repo, "inside"),
                          (os.path.join(folder, "elsewhere"), "inside"),
                          ("file:///" + repo.replace(os.sep, "/").lstrip("/"), "inside"),
                          (self.bare, "disk"),
                          ("file:///" + self.bare.replace(os.sep, "/").lstrip("/"), "disk")):
            self.assertEqual(sr.remote_kind(repo, url, top), kind, url)

    def test_remote_moved_ahead_gets_a_true_reason(self):  # S2: words only, no fetch
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        other = os.path.join(self.top, "other-clone")
        g(self.top, "clone", self.bare, other)
        self.commit(other)
        g(other, "push", "origin", "main")
        code, out = self.end("job1", "--online")
        self.assertKept(folder, code, out, "if the remote moved ahead, fetch and run again")
        self.assertNotIn("is not on the remote right now", out)

    def test_remote_name_is_passed_to_git_after_two_dashes(self):  # L4
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        real, calls = sr.git, []

        def spy(repo, *args, **kw):
            calls.append(args)
            return real(repo, *args, **kw)

        with mock.patch.object(sr, "git", spy):
            self.assertEqual(self.end("job1", "--online")[0], 0)
        asked = [a for a in calls if "ls-remote" in a]
        self.assertTrue(asked)
        for a in asked:
            self.assertEqual(a[-2:], ("--", "origin"))

    def test_remote_with_a_name_that_is_not_plain_is_not_counted(self):  # L4
        folder = self.make()
        repo = self.clean_repo(folder)
        self.receipt()
        cfg = os.path.join(repo, ".git", "config")
        with open(cfg, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('[remote "origin"]', text)
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(text.replace('[remote "origin"]', '[remote "--upload-pack=x"]'))
        self.assertKept(folder, *self.delete(), "name that is not plain")


class Submodule(Base):
    """Fix 5 (S3): commits of a submodule that was switched off."""

    def test_unpushed_commit_of_a_submodule_that_was_switched_off(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        lib = os.path.join(self.top, "lib-src")
        os.mkdir(lib)
        g(lib, "init")
        self.commit(lib, "lib.txt", "lib one")
        lib_bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        g(self.top, "clone", "--bare", lib, lib_bare)
        g(repo, "-c", "protocol.file.allow=always", "submodule", "add", lib_bare, "sub")
        g(repo, "commit", "-m", "add sub")
        g(repo, "push", "origin", "main")
        self.receipt()
        code, out = self.end()
        self.assertEqual(code, 0, out)  # all pushed, submodule on

        self.commit(os.path.join(repo, "sub"), "work.txt", "never pushed")
        self.assertKept(folder, *self.end(), "not pushed")  # submodule on: seen before too
        g(repo, "submodule", "deinit", "-f", "sub")
        self.assertEqual(os.listdir(os.path.join(repo, "sub")), [])
        code, out = self.end()
        self.assertKept(folder, code, out, "git folder of a submodule")
        self.assertIn("not pushed", out)
        self.assertKept(folder, *self.delete(), "git folder of a submodule")
        self.assertTrue(os.path.isfile(os.path.join(repo, ".git", "modules", "sub", "HEAD")))


class Receipt(Ready):
    """Fix 6 (S4): the receipt must be this job's and say something."""

    def rec(self):
        return sr.receipt_path(self.root, "job1")

    def test_receipt_older_than_the_job(self):
        with open(sr.ledger_path(self.root), encoding="utf-8") as f:
            made = json.loads(f.readline())["at"]
        os.utime(self.rec(), (made - 3600, made - 3600))
        self.assertKept(self.folder, *self.end(), "receipt is older than the job")
        self.assertKept(self.folder, *self.delete(), "receipt is older than the job")

    def test_make_refuses_a_job_whose_receipt_is_already_there(self):
        self.receipt("job2")
        code, out = run("make", "--root", self.root, "--job", "job2")
        self.assertEqual(code, 2, out)
        self.assertIn("receipt for this job name is already there", out)
        self.assertFalse(os.path.lexists(os.path.join(self.root, "job2")))

    def test_receipt_with_no_real_text(self):
        for junk in (b"\x00", b"\x00\x00\n", b"...\n", b"\xff\xfe\n"):
            with open(self.rec(), "wb") as f:
                f.write(junk)
            self.assertKept(self.folder, *self.delete(), "no real text")

    def test_receipt_under_another_letter_case(self):
        os.rename(self.rec(), os.path.join(os.path.dirname(self.rec()), "JOB1.md"))
        code, out = self.delete()
        self.assertEqual(code, 1, out)  # "no receipt" where the file system tells case apart
        self.assertTrue("letter case" in out or "no receipt" in out, out)
        self.assertTrue(os.path.isdir(self.folder))

    def test_good_receipt_still_passes(self):
        self.assertWouldGo()


class InsideGit(Ready):
    """L1: a file a person put inside the git folder is nowhere else."""

    def test_notes_file_in_the_git_folder(self):
        write(os.path.join(self.repo, ".git", "my-notes.md"), "only here\n")
        self.assertKept(self.folder, *self.delete(), "my-notes.md")

    def test_hook_in_the_git_folder(self):
        write(os.path.join(self.repo, ".git", "hooks", "pre-push"), "#!/bin/sh\n")
        self.assertKept(self.folder, *self.delete(), "hooks/pre-push")


class DefaultMode(Ready):
    """Mode 1: only folders that can be made again go. The job folder never goes."""

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has no default mode")
        super().setUp()

    def gone(self, code, out, *paths):
        self.assertEqual(code, 0, out)
        for p in paths:
            self.assertFalse(os.path.lexists(p), "should be removed: %s\n%s" % (p, out))
            self.assertIn("REMOVED %s" % p, out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".git", "HEAD")))
        self.assertIn("KEPT %s (the job folder" % self.folder, out)

    def stays(self, code, out, needle, *paths):
        self.assertEqual(code, 1, out)
        self.assertIn("KEPT", out)
        self.assertIn(needle, out)
        self.assertNotIn("REMOVED", out)
        for p in paths:
            self.assertTrue(os.path.lexists(p), "must still be there: %s\n%s" % (p, out))

    def test_a_clean_pushed_job_folder_with_a_receipt_is_never_removed(self):
        for extra in ((), ("--delete",), ("--delete", "--online")):
            code, out = self.end_default("job1", *extra)
            self.assertEqual(code, 0, out)
            self.assertNotIn("WOULD-REMOVE", out)
            self.assertNotIn("REMOVED", out)
            self.assertIn("KEPT %s (the job folder" % self.folder, out)
            self.assertIn("MODE default", out)
            self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_ignored_node_modules_goes_and_the_repo_stays(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        before = self.snapshot()
        code, out = self.end_default()
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE %s" % nm, out)
        self.assertEqual(before, self.snapshot())  # a dry run writes nothing
        code, out = self.end_default("job1", "--delete")  # no --online needed
        self.gone(code, out, nm)
        self.assertIn("removed 1, would remove 0, kept 0 of 1", out)
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)

    def test_node_modules_that_git_does_not_ignore_is_kept(self):
        repo = self.clean_repo(self.folder, "plain", ignore="*.log\n")
        nm = os.path.join(repo, "node_modules")
        write(os.path.join(nm, "notes-only-here.md"))
        self.stays(*self.end_default("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(nm, "notes-only-here.md"))

    def test_node_modules_with_a_tracked_file_is_kept(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "vendored.js"))
        write(os.path.join(nm, "other.js"))
        g(self.repo, "add", "-f", "node_modules/vendored.js")
        g(self.repo, "commit", "-m", "vendored")
        g(self.repo, "push", "origin", "main")
        self.stays(*self.end_default("job1", "--delete"), "1 tracked file(s) sit inside it",
                   os.path.join(nm, "vendored.js"), os.path.join(nm, "other.js"))

    def test_node_modules_outside_any_repo_goes_by_its_name(self):
        nm = os.path.join(self.folder, "tools", "node_modules")
        write(os.path.join(nm, "x.js"))
        store = os.path.join(self.folder, ".pnpm-store")
        write(os.path.join(store, "v3", "files", "00", "abc"))
        self.gone(*self.end_default("job1", "--delete"), nm, store)

    def test_dist_and_build_are_never_looked_at(self):  # decision 1
        app = self.clean_repo(self.folder, "app", ignore="dist/\nbuild/\n")
        files = [os.path.join(d, name, "bundle.js") for d in (app, os.path.join(self.folder, "out"))
                 for name in ("dist", "build")]
        for f in files:
            write(f)
        code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 0, out)
        self.assertNotIn("REMOVED", out)
        self.assertIn("kept 0 of 0", out)
        for f in files:
            self.assertTrue(os.path.isfile(f), out)

    def test_node_modules_with_one_file_git_shows_as_new_is_kept(self):
        repo = self.clean_repo(self.folder, "app",
                               ignore="node_modules/*\n!node_modules/notes.md\n")
        write(os.path.join(repo, "node_modules", "bundle.js"))
        write(os.path.join(repo, "node_modules", "notes.md"))
        self.stays(*self.end_default("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(repo, "node_modules", "notes.md"),
                   os.path.join(repo, "node_modules", "bundle.js"))

    def test_folder_ignored_through_a_folder_above_it_goes(self):
        repo = self.clean_repo(self.folder, "app", ignore="out/\n")
        nm = os.path.join(repo, "out", "node_modules")
        write(os.path.join(nm, "x.js"))
        self.gone(*self.end_default("job1", "--delete"), nm)

    def test_a_clone_inside_node_modules_keeps_it(self):  # round 1, B2c
        nm = os.path.join(self.repo, "node_modules")
        clone = os.path.join(nm, "deep", "clone")
        os.makedirs(os.path.dirname(clone))
        g(nm, "clone", self.bare, clone)
        self.commit(clone, "work.txt", "never pushed")
        self.stays(*self.end_default("job1", "--delete"), "entry(ies) named .git",
                   os.path.join(clone, "work.txt"), os.path.join(clone, ".git", "HEAD"))

    def test_a_worktree_inside_node_modules_keeps_it(self):  # round 1, B2a
        repo = self.clean_repo(self.folder, "app")
        wt = os.path.join(repo, "node_modules", "wt")
        g(repo, "worktree", "add", "--detach", wt)
        write(os.path.join(wt, "untracked-notes.md"))
        self.stays(*self.end_default("job1", "--delete"), "entry(ies) named .git",
                   os.path.join(wt, "untracked-notes.md"))

    def test_node_modules_that_is_a_link_out_is_kept(self):
        nm = os.path.join(self.repo, "node_modules")
        link_dir(nm, self.outside)
        self.stays(*self.end_default("job1", "--delete"), "not a real folder",
                   os.path.join(self.outside, "precious.txt"), nm)

    def test_a_link_out_of_node_modules_keeps_it(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        link_dir(os.path.join(nm, "linked"), self.outside)
        self.stays(*self.end_default("job1", "--delete"), "point outside it",
                   os.path.join(self.outside, "precious.txt"),
                   os.path.join(nm, "pkg", "index.js"))

    def test_a_link_that_stays_inside_node_modules_goes_with_it(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, ".pnpm", "pkg", "index.js"))
        link_dir(os.path.join(nm, "pkg"), os.path.join(nm, ".pnpm", "pkg"))
        self.gone(*self.end_default("job1", "--delete"), nm)

    def test_keep_file_means_nothing_is_removed(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        write(os.path.join(self.folder, "KEEP"))
        self.stays(*self.end_default("job1", "--delete"), "marked to keep", nm)

    def test_a_folder_that_is_not_mine_is_not_looked_at(self):
        old = os.path.join(self.root, "old-work")
        nm = os.path.join(old, "node_modules")
        write(os.path.join(nm, "x.js"))
        self.stays(*self.end_default("old-work", "--delete"), "not in my list", nm)
        os.remove(os.path.join(self.folder, sr.MARKER))
        write(os.path.join(self.repo, "node_modules", "x.js"))
        self.stays(*self.end_default("job1", "--delete"), "marker file is missing",
                   os.path.join(self.repo, "node_modules", "x.js"))

    def test_a_folder_that_can_not_be_read_is_reported_and_not_called_done(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "locked", "x.js"))
        hidden = os.path.join(self.folder, "hidden")
        write(os.path.join(hidden, "node_modules", "y.js"))
        real = os.scandir

        def refuse(d):
            if os.path.basename(d) in ("locked", "hidden"):
                raise PermissionError(13, "refused", d)
            return real(d)

        with mock.patch.object(sr.os, "scandir", refuse):
            code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 1, out)
        self.assertNotIn("REMOVED", out)
        self.assertIn("NOT-READ", out)
        self.assertIn("NOT EVERYTHING WAS READ", out)
        self.assertNotIn("all clean", out.lower())
        self.assertTrue(os.path.isfile(os.path.join(nm, "locked", "x.js")))
        self.assertTrue(os.path.isfile(os.path.join(hidden, "node_modules", "y.js")))

    def test_a_git_warning_keeps_the_folder(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        real = subprocess.run

        def warn(cmd, *a, **k):
            r = real(cmd, *a, **k)
            if "status" in cmd:
                r.stderr = "warning: could not open directory 'node_modules/': Filename too long\n"
            return r

        with mock.patch.object(sr.subprocess, "run", warn):
            self.stays(*self.end_default("job1", "--delete"), "git status failed or gave a "
                       "warning", os.path.join(nm, "x.js"))

    def test_a_refused_delete_is_blocked_and_said(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        real_rmdir = os.rmdir

        def refuse(p, *a, **k):
            if os.path.basename(p) == "pkg":
                raise PermissionError(13, "refused", p)
            return real_rmdir(p, *a, **k)

        with mock.patch.object(sr.os, "rmdir", refuse):
            code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("refused", out)
        self.assertIn("stopped at the first delete", out)
        self.assertTrue(os.path.isdir(nm))

    def test_swap_of_the_folder_after_the_checks_is_seen(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        real = sr.remake_problems

        def slow(*a):
            res = real(*a)
            os.rename(nm, nm + "-moved")
            write(os.path.join(nm, "notes-only-here.md"))
            return res

        with mock.patch.object(sr, "remake_problems", slow):
            self.stays(*self.end_default("job1", "--delete"), "not the same real folder",
                       os.path.join(nm, "notes-only-here.md"))

    def test_scratch_root_inside_a_git_repo_keeps_everything(self):
        g(self.top, "init")
        nm = os.path.join(self.folder, "tools", "node_modules")
        write(os.path.join(nm, "x.js"))
        self.stays(*self.end_default("job1", "--delete"), "a git repo above the job folder",
                   os.path.join(nm, "x.js"))

    def test_long_path_node_modules_with_a_new_file_is_kept(self):  # round 2, B1
        plain = self.clean_repo(self.folder, "plain", ignore="*.log\n")
        deep = sr.lp(os.path.join(plain, *["d" * 50] * 6))
        os.makedirs(os.path.join(deep, "node_modules"))
        with open(os.path.join(deep, "node_modules", "notes.md"), "w", encoding="utf-8") as f:
            f.write("only here\n")
        self.assertGreater(len(deep), 300)
        self.stays(*self.end_default("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(deep, "node_modules", "notes.md"))

    def test_git_dir_of_the_caller_does_not_decide_what_is_ignored(self):  # round 2, B3
        work = self.clean_repo(self.folder, "work", ignore="*.log\n")
        nm = os.path.join(work, "node_modules")
        write(os.path.join(nm, "notes-only-here.md"))
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(self.repo, ".git"),
                                          "GIT_WORK_TREE": self.repo}):
            self.stays(*self.end_default("job1", "--delete"), "does not say that the whole "
                       "folder is ignored", os.path.join(nm, "notes-only-here.md"))

    def test_sweep_in_the_default_mode_takes_only_what_can_be_made_again(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        code, out = run_default("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm), out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))
        self.assertIn("MODE default", out)
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\topen\ton disk", out)


class ReportWords(Ready):
    """Point 3: say what was removed, what was kept and why, and what was not read."""

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has other report words")
        super().setUp()

    def test_every_line_of_a_whole_folder_run_says_so(self):
        write(os.path.join(self.folder, "notes.txt"))
        for extra in ((), ("--delete", "--online")):
            code, out = run("end", "--root", self.root, "--job", "job1", *extra)
            self.assertEqual(code, 1, out)
            lines = [l for l in out.splitlines() if l]
            self.assertGreater(len(lines), 2)
            for l in lines:
                self.assertIn("[whole-folder]", l)
            self.assertIn("off by default", lines[0])
        os.remove(os.path.join(self.folder, "notes.txt"))
        code, out = run("end", "--root", self.root, "--job", "job1")
        self.assertIn("WOULD-REMOVE [whole-folder]", out)
        self.assertIn("the WHOLE job folder", out)
        code, out = run("end", "--root", self.root, "--job", "job1", "--delete", "--online")
        self.assertIn("REMOVED [whole-folder]", out)
        code, out = run("sweep", "--root", self.root)
        for l in out.splitlines():
            if l:
                self.assertIn("[whole-folder]", l)

    def test_the_help_says_whole_folder_is_off_by_default(self):
        for cmd in ("end", "sweep"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sr.main([cmd, "--help"])
            text = " ".join(out.getvalue().split())
            self.assertIn("--whole-folder", text)
            self.assertIn("OFF BY DEFAULT", text)
            self.assertIn("WHOLE job folder", text)

    def test_a_default_run_does_not_carry_the_whole_folder_words(self):
        code, out = self.end_default()
        self.assertNotIn("[whole-folder]", out)
        self.assertIn("this mode never removes it", out)

    def test_a_cut_off_line_in_the_list_is_said(self):
        with open(sr.ledger_path(self.root), "a", encoding="utf-8") as f:
            f.write('{"ev": "made", "job": "half')
        for argv in (("end", "--root", self.root, "--job", "job1"),
                     ("sweep", "--root", self.root), ("list", "--root", self.root)):
            for runner in (run, run_default):
                code, out = runner(*argv)
                self.assertEqual(code, 1, out)
                self.assertIn("1 line(s) of my list could not be read", out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_sweep_says_a_folder_under_a_removed_job_name(self):
        self.assertEqual(self.delete()[0], 0)
        write(os.path.join(self.folder, "new-work.txt"))
        for runner in (run, run_default):
            code, out = runner("sweep", "--root", self.root, "--stale-hours", "0")
            self.assertEqual(code, 1, out)
            self.assertIn("my list says I removed this job", out)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "new-work.txt")))

    def test_whole_folder_delete_without_online_is_refused_and_default_is_not(self):
        code, out = run("end", "--root", self.root, "--job", "job1", "--delete")
        self.assertEqual(code, 2, out)
        self.assertIn("--delete needs --online", out)
        self.assertEqual(self.end_default("job1", "--delete")[0], 0)
        self.assertTrue(os.path.isdir(self.folder))


class GitDoesNotLook(Base):
    """Round 3 (found at 641cc1a): places git status does not look, and folders
    that only seem to be a repo. Each case is run in both modes; `precious` are
    files that exist nowhere else and must still be there after both."""

    def setUp(self):
        super().setUp()
        self.folder = self.make()

    def lib(self):
        src = os.path.join(self.top, "lib-src")
        os.mkdir(src)
        g(src, "init")
        self.commit(src, "lib.txt", "lib one")
        lib_bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        g(self.top, "clone", "--bare", src, lib_bare)
        return lib_bare

    def hub_with_submodule(self):
        """A made-up remote whose repo has a submodule `sub`. Returns the remote."""
        src = os.path.join(self.top, "app-src")
        os.mkdir(src)
        self.bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        g(self.top, "init", "--bare", self.bare)
        g(src, "init")
        write(os.path.join(src, "a.txt"))
        write(os.path.join(src, ".gitignore"), "node_modules/\n")
        g(src, "-c", "protocol.file.allow=always", "submodule", "add", self.lib(), "sub")
        g(src, "add", "-A")
        g(src, "commit", "-m", "one")
        g(src, "remote", "add", "origin", self.bare)
        g(src, "push", "-u", "origin", "main")
        return self.bare

    def would_go(self):
        """The rig can tell a pass from a keep: before the case is set up, the
        whole-folder dry run says it would remove the folder."""
        self.receipt()
        code, out = run("end", "--root", self.root, "--job", "job1")
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE", out)

    def kept_in_both_modes(self, needle, *precious):
        if not OLD:
            code, out = self.end_default("job1", "--delete")
            self.assertNotIn("REMOVED", out, out)
            self.assertTrue(os.path.isdir(self.folder))
            for p in precious:
                self.assertTrue(os.path.lexists(p), "default mode lost %s\n%s" % (p, out))
        for extra in ((), ("--delete", "--online")):
            code, out = run("end", "--root", self.root, "--job", "job1", *extra)
            self.assertKept(self.folder, code, out, needle)
            for p in precious:
                self.assertTrue(os.path.lexists(p), "whole-folder mode lost %s\n%s" % (p, out))

    # N1: a file in the folder of a submodule that is not set up

    def test_file_in_a_submodule_folder_after_a_plain_clone(self):  # b-gitlink, sub_uninit_notes
        clone = os.path.join(self.folder, "w")
        g(self.folder, "clone", self.hub_with_submodule(), clone)
        self.assertEqual(os.listdir(os.path.join(clone, "sub")), [])
        self.would_go()
        notes = os.path.join(clone, "sub", "notes-only-here.md")
        write(notes)
        write(os.path.join(clone, "sub", "deep", "rec.wav"))
        inner = os.path.join(clone, "sub", "node_modules", "notes-only-here.md")
        write(inner)
        self.kept_in_both_modes("submodule sub, which is not set up", notes, inner,
                                os.path.join(clone, "sub", "deep", "rec.wav"))

    def test_file_in_a_submodule_folder_that_was_switched_off(self):  # h-deinit
        clone = os.path.join(self.folder, "w")
        g(self.folder, "-c", "protocol.file.allow=always", "clone", "--recurse-submodules",
          self.hub_with_submodule(), clone)
        g(clone, "submodule", "deinit", "-f", "sub")
        self.assertEqual(os.listdir(os.path.join(clone, "sub")), [])
        self.would_go()
        rec = os.path.join(clone, "sub", "deep", "recording.wav")
        write(rec)
        self.kept_in_both_modes("submodule sub, which is not set up", rec)

    def test_nested_repo_added_as_a_link_entry_that_lost_its_git_folder(self):
        # i-gitlink-plain, gitlink_embedded
        repo = self.clean_repo(self.folder, "w")
        inner = os.path.join(repo, "inner")
        os.mkdir(inner)
        g(inner, "init")
        self.commit(inner, "inner.txt", "inner one")
        g(repo, "add", "inner")
        g(repo, "commit", "-m", "inner as a link entry")
        g(repo, "push", "origin", "main")
        sr.remove_tree(os.path.join(inner, ".git"))
        notes = os.path.join(inner, "notes-only-here.md")
        write(notes)
        self.receipt()
        self.kept_in_both_modes("submodule inner, which is not set up", notes,
                                os.path.join(inner, "inner.txt"))

    # N2: a .git entry that git does not take as that folder's own repo

    def test_hand_made_git_folder_with_a_file_in_it(self):  # d-fakedotgit
        repo = self.clean_repo(self.folder, "w")
        self.would_go()
        notes = os.path.join(repo, "x", ".git", "notes-only-here.md")
        write(notes)
        inner = os.path.join(repo, "x", "node_modules", "notes-only-here.md")
        write(inner)
        self.kept_in_both_modes("does not take this folder as the top of a repo", notes, inner)

    def mirrored(self):
        """w ignores x/; w/x/x is a clean clone. What is put at w/x/.git decides the case."""
        repo = self.clean_repo(self.folder, "w", ignore="node_modules/\nx/\n")
        os.mkdir(os.path.join(repo, "x"))
        g(repo, "clone", self.bare, os.path.join(repo, "x", "x"))
        self.would_go()
        notes = os.path.join(repo, "x", "notes.txt")
        write(notes, "only here\n")
        return repo, notes

    def test_empty_git_folder_with_mirrored_names(self):  # f-bogusgit, bogus_mirror
        repo, notes = self.mirrored()
        os.mkdir(os.path.join(repo, "x", ".git"))
        self.kept_in_both_modes("does not take this folder as the top of a repo", notes)

    def test_broken_git_folder_left_by_a_stopped_removal(self):  # half_mirror
        repo, notes = self.mirrored()
        half = os.path.join(self.top, "half")
        g(self.top, "clone", self.bare, half)
        os.rename(os.path.join(half, ".git"), os.path.join(repo, "x", ".git"))
        os.remove(os.path.join(repo, "x", ".git", "HEAD"))
        self.kept_in_both_modes("the top of", notes)

    def test_dangling_git_link_with_mirrored_names(self):  # bogus_mirror_symlink
        repo, notes = self.mirrored()
        try:
            os.symlink(os.path.join(self.top, "nowhere"), os.path.join(repo, "x", ".git"))
        except (OSError, NotImplementedError) as e:
            self.skipTest("this system does not let me make a symlink: %s" % e)
        self.kept_in_both_modes("KEPT", notes)

    def core_worktree(self, other):
        repo = self.clean_repo(self.folder, "w")
        self.would_go()
        write(os.path.join(other, "a.txt"))
        write(os.path.join(other, ".gitignore"), "node_modules/\n")
        g(repo, "config", "core.worktree", other)
        notes = os.path.join(repo, "notes-only-here.md")
        write(notes)
        inner = os.path.join(repo, "node_modules", "notes-only-here.md")
        write(inner)
        return notes, inner

    def test_core_worktree_pointing_at_a_clean_copy_inside(self):  # c2-coreworktree
        notes, inner = self.core_worktree(os.path.join(self.folder, "w", "co"))
        self.kept_in_both_modes("does not take this folder as the top of a repo", notes, inner)

    def test_core_worktree_pointing_at_a_clean_copy_outside(self):  # core_worktree_out
        notes, inner = self.core_worktree(os.path.join(self.top, "co-outside"))
        self.kept_in_both_modes("KEPT", notes, inner)

    # The Linux failure: rev-list run in a git folder with --git-dir=.

    def test_rev_list_arguments_end_with_two_dashes(self):
        repo = self.clean_repo(self.folder, "w")
        self.receipt()
        real, calls = sr.git, []

        def seen(*a, **k):
            calls.append(a)
            return real(*a, **k)

        with mock.patch.object(sr, "git", seen):
            run("end", "--root", self.root, "--job", "job1")
        lists = [a for a in calls if "rev-list" in a]
        self.assertTrue(lists)
        for a in lists:
            self.assertEqual(a[-1], "--", a)


class Round3(Ready):
    """The wrong deletes of the two round 3 reviews (found at 4cbeaa1), default
    mode with --delete. Each test fails on that head."""

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has no default mode")
        super().setUp()

    def kept(self, needle, *precious, code=1):
        got, out = self.end_default("job1", "--delete")
        self.assertNotIn("REMOVED", out, out)
        for p in precious:
            self.assertTrue(os.path.lexists(p), "lost %s\n%s" % (p, out))
        self.assertEqual(got, code, out)
        self.assertIn(needle, out)
        return out

    # Windows D1: a repo further up tracks a file in the folder

    def outer_tracks(self, outer):
        """`outer` tracks pkg/node_modules/report.md; then pkg gets its own repo
        that ignores node_modules; then the file is changed."""
        report = os.path.join(outer, "pkg", "node_modules", "report.md")
        write(report, "first\n")
        g(outer, "add", "-f", "pkg/node_modules/report.md")
        g(outer, "commit", "-m", "report")
        g(os.path.join(outer, "pkg"), "init")
        write(os.path.join(outer, "pkg", ".gitignore"), "node_modules/\n")
        write(report, "changed, and only here\n")
        return report

    def test_changed_file_tracked_by_a_repo_further_up(self):  # h-outer-tracks, h2
        report = self.outer_tracks(self.repo)
        self.kept("1 tracked file(s) sit inside it", report)
        with open(report, encoding="utf-8") as f:
            self.assertEqual(f.read(), "changed, and only here\n")

    def test_changed_file_tracked_by_a_repo_that_is_the_job_folder(self):
        g(self.folder, "init")
        report = self.outer_tracks(self.folder)
        self.kept("1 tracked file(s) sit inside it", report)

    def test_repo_whose_work_folder_is_set_to_a_folder_without_git(self):  # c-worktree-out
        co = os.path.join(self.folder, "co")
        tracked = os.path.join(co, "node_modules", "tracked.md")
        write(tracked, "first\n")
        cw = os.path.join(self.folder, "cw")
        os.mkdir(cw)
        g(cw, "init")
        g(cw, "config", "core.worktree", co)
        g(co, "--git-dir", os.path.join(cw, ".git"), "add", "-f", "node_modules/tracked.md")
        g(co, "--git-dir", os.path.join(cw, ".git"), "commit", "-m", "tracked")
        write(tracked, "changed, and only here\n")
        self.kept("does not take that folder as the top of a repo", tracked)

    # Linux 2: dist and build that hold only files ignored by a file pattern

    def test_dist_and_build_with_only_pattern_ignored_files(self):  # c05
        app = self.clean_repo(self.folder, "app", ignore="*.wav\n.env\n")
        take, env = os.path.join(app, "dist", "take1.wav"), os.path.join(app, "build", ".env")
        write(take)
        write(env)
        self.kept("kept 0 of 0", take, env, code=0)

    # Linux 3 and Windows L1: a repo that is not under the name `.git`

    def test_refs_of_a_bare_repo_in_an_ignored_folder(self):  # c13b
        app = self.clean_repo(self.folder, "app", ignore="store/\n")
        bare = os.path.join(app, "store", "r.git")
        g(app, "init", "--bare", bare)
        g(app, "push", bare, "main:refs/heads/build/only-here",
          "main:refs/heads/node_modules/only-here")
        self.kept("kept 0 of 0", os.path.join(bare, "refs", "heads", "build", "only-here"),
                  os.path.join(bare, "refs", "heads", "node_modules", "only-here"), code=0)

    def test_a_bare_repo_inside_node_modules_keeps_it(self):
        bare = os.path.join(self.repo, "node_modules", "cache", "r.git")
        os.makedirs(os.path.dirname(bare))
        g(self.repo, "init", "--bare", bare)
        g(self.repo, "push", bare, "main:refs/heads/only-here")
        self.kept("bare repo", os.path.join(bare, "refs", "heads", "only-here"))

    def test_a_clone_whose_git_folder_is_named_in_upper_case(self):  # f2-upper-git
        clone = os.path.join(self.repo, "node_modules", "clone")
        os.makedirs(os.path.dirname(clone))
        g(self.repo, "clone", self.bare, clone)
        self.commit(clone, "work.txt", "never pushed")
        os.rename(os.path.join(clone, ".git"), os.path.join(clone, ".GIT"))
        self.kept("entry(ies) named .git", os.path.join(clone, ".GIT", "HEAD"),
                  os.path.join(clone, "work.txt"))

    # Linux 1: a mount at the folder or inside it

    def mount_list(self, *points):
        """A made-up list of mounts in the form of /proc/self/mountinfo."""
        path = os.path.join(self.top, "mountinfo")
        with open(path, "wb") as f:
            for i, p in enumerate(points):
                real = os.fsencode(os.path.realpath(sr.lp(p))).replace(b" ", b"\\040")
                f.write(b"%d 1 8:1 / %s rw - ext4 /dev/x rw\n" % (30 + i, real))
        return path

    def node_modules(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        write(os.path.join(nm, "s ub", "precious"))
        return nm, os.path.join(nm, "s ub", "precious")

    def test_mount_inside_or_at_the_folder_by_the_list_of_mounts(self):  # m3, m5, m4, m1
        nm, precious = self.node_modules()
        for point in (os.path.join(nm, "s ub"), nm):
            with mock.patch.object(sr, "MOUNT_LIST", self.mount_list(point), create=True):
                self.kept("it is a mount point, or one is inside it", precious)

    def test_list_of_mounts_that_can_not_be_read_keeps_the_folder(self):
        nm, precious = self.node_modules()
        gone = os.path.join(self.top, "no-such-list")
        with mock.patch.object(sr, "MOUNT_LIST", gone, create=True):
            self.kept("list of mounts", precious)
        with open(gone, "wb") as f:
            f.write(b"36 35 98:0\n")  # a line cut off
        with mock.patch.object(sr, "MOUNT_LIST", gone, create=True):
            self.kept("list of mounts", precious)

    def other_disk(self, under):
        """os.lstat that gives every path at or under `under` another disk id."""
        real = os.lstat

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if not sr.inside(os.path.normcase(sr.show(os.fspath(p))), os.path.normcase(under)):
                return st
            fake = mock.Mock(wraps=st)
            for n in dir(st):
                if n.startswith("st_"):
                    setattr(fake, n, getattr(st, n))
            fake.st_dev = st.st_dev + 1
            return fake

        return mock.patch.object(sr.os, "lstat", lstat)

    def test_folder_that_is_on_another_disk_than_its_parent(self):  # m4, m1
        nm, precious = self.node_modules()
        with self.other_disk(nm):
            self.kept("another disk", precious)

    def test_mount_that_comes_after_the_checks_is_not_crossed(self):  # inside rm()
        nm, precious = self.node_modules()
        real = sr.last_look
        for how in ("list", "disk"):
            patches = []

            def late(*a, **k):  # runs after every check, right before the delete
                res = real(*a, **k)
                p = (mock.patch.object(sr, "MOUNT_LIST", self.mount_list(os.path.dirname(
                    precious)), create=True) if how == "list"
                     else self.other_disk(os.path.dirname(precious)))
                p.start()
                patches.append(p)
                return res

            try:
                with mock.patch.object(sr, "last_look", late):
                    out = self.kept("BLOCKED", precious, code=2)
            finally:
                for p in patches:
                    p.stop()
            self.assertEqual(len(patches), 1, out)
            if how == "list":  # refused before anything in it was removed
                self.assertTrue(os.path.isfile(os.path.join(nm, "pkg", "index.js")), out)

    def test_real_mounts_on_linux(self):  # m3, m4, m1, as the Linux review ran them
        if not sys.platform.startswith("linux"):
            self.skipTest("needs Linux")
        probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("this system does not let me make a mount (unshare -Urm)")
        nm, precious = self.node_modules()
        inner = os.path.dirname(precious)
        outside = os.path.join(self.outside, "precious.txt")
        for mount, point in (("mount --bind", inner), ("mount --bind", nm),
                             ("mount -t tmpfs", nm)):
            sh = ('%s "$1" "$2" && "$3" "$4" end --root "$5" --job job1 --delete; echo "exit $?"'
                  % mount)
            r = subprocess.run(["unshare", "-Urm", "sh", "-c", sh, "sh", self.outside, point,
                                sys.executable, SCRIPT, self.root],
                               capture_output=True, text=True)
            out = r.stdout + r.stderr
            self.assertIn("it is a mount point, or one is inside it", out)
            self.assertIn("exit 1", out)
            self.assertNotIn("REMOVED", out)
            self.assertNotIn("BLOCKED", out)
            self.assertTrue(os.path.isfile(outside), out)
            self.assertTrue(os.path.isfile(precious), out)

    # Both reviews: short forms of a switch; Linux d05: sweep after end --delete

    def test_short_forms_of_a_switch_are_refused(self):
        for argv in (["end", "--root", self.root, "--job", "job1", "--w", "--d", "--o"],
                     ["end", "--root", self.root, "--job", "job1", "--whole", "--delete",
                      "--online"],
                     ["sweep", "--root", self.root, "--whole", "--del", "--onl", "--stale", "0"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                run_default(*argv)
            self.assertEqual(stop.exception.code, 2)
            self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_sweep_leaves_an_ended_job_that_is_in_use_again(self):
        self.assertEqual(self.end_default("job1", "--delete")[0], 0)
        self.assertIn("job1\tended", run("list", "--root", self.root)[1])
        fresh = os.path.join(self.repo, "node_modules", "pkg", "index.js")
        write(fresh)  # installed again, the folder is being written to
        code, out = run_default("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP", out)
        self.assertNotIn("REMOVED", out)
        self.assertTrue(os.path.isfile(fresh), out)


class Round4(Ready):
    """What the two round 4 reviews found at d9a5da4, default mode with --delete
    unless a test says otherwise. Each test fails on that head, except the one
    named as a control."""

    kept = Round3.kept
    mount_list = Round3.mount_list
    other_disk = Round3.other_disk

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has no default mode")
        super().setUp()

    def node_modules(self, under=None):
        nm = os.path.join(under or self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        write(os.path.join(nm, "p", "precious.txt"), "only here\n")
        return nm, os.path.join(nm, "p", "precious.txt")

    # Linux 1: a mount between the job folder and the folder

    def test_mount_between_the_job_folder_and_the_folder_by_the_list(self):  # m1, m2
        nm, precious = self.node_modules()
        for point in (self.repo, self.folder):
            with mock.patch.object(sr, "MOUNT_LIST", self.mount_list(point), create=True):
                self.kept("between the job folder and it", precious)

    def test_mount_two_folders_above_the_folder_by_the_list(self):
        nm, precious = self.node_modules(os.path.join(self.repo, "packages", "web"))
        point = os.path.join(self.repo, "packages")
        with mock.patch.object(sr, "MOUNT_LIST", self.mount_list(point), create=True):
            self.kept("between the job folder and it", precious)

    def test_mount_beside_the_way_to_the_folder_does_not_keep_it(self):  # a control
        nm, precious = self.node_modules()
        beside = os.path.join(self.folder, "other")
        os.mkdir(beside)
        with mock.patch.object(sr, "MOUNT_LIST", self.mount_list(beside, self.top),
                               create=True):
            code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm), out)

    def test_folder_between_is_on_another_disk_than_the_job_folder(self):  # m3
        nm, precious = self.node_modules()
        with self.other_disk(self.repo):
            self.kept("on another disk than the job folder", precious)

    def test_mount_between_that_comes_after_the_checks_is_not_crossed(self):
        nm, precious = self.node_modules()
        real = sr.remove_tree
        for how in ("list", "disk"):
            patches = []

            def late(*a, **k):  # every check is done; only the remover's own look is left
                p = (mock.patch.object(sr, "MOUNT_LIST", self.mount_list(self.repo),
                                       create=True) if how == "list"
                     else self.other_disk(self.repo))
                p.start()
                patches.append(p)
                return real(*a, **k)

            try:
                with mock.patch.object(sr, "remove_tree", late):
                    out = self.kept("BLOCKED", precious, code=2)
            finally:
                for p in patches:
                    p.stop()
            self.assertEqual(len(patches), 1, out)
            # refused before anything in it was removed
            self.assertTrue(os.path.isfile(os.path.join(nm, "pkg", "index.js")), out)

    def test_real_mounts_between_on_linux(self):  # m1, m2, m3, as the Linux review ran them
        if not sys.platform.startswith("linux"):
            self.skipTest("needs Linux")
        probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("this system does not let me make a mount (unshare -Urm)")
        app = os.path.join(self.folder, "app")
        os.mkdir(app)
        proj = os.path.join(self.outside, "proj")  # a repo that ignores node_modules
        os.mkdir(proj)
        g(proj, "init")
        write(os.path.join(proj, ".gitignore"), "node_modules/\n")
        g(proj, "add", "-A")
        g(proj, "commit", "-m", "one")
        plain = os.path.join(self.outside, "plain")  # no repo at all
        lost = [os.path.join(proj, "node_modules", "p", "precious.txt"),
                os.path.join(plain, "node_modules", "precious.txt")]
        for p in lost:
            write(p, "only here\n")
        run_it = '"$3" "$4" end --root "$5" --job job1 --delete; echo "exit $?"'
        cases = (('mount --bind "$1" "$2" && ' + run_it, proj),
                 ('mount --bind "$1" "$2" && ' + run_it, plain),
                 ('mount -t tmpfs tmpfs "$2" && mkdir "$2/node_modules" && '
                  'echo x > "$2/node_modules/f" && ' + run_it +
                  '; test -f "$2/node_modules/f" && echo still-there', plain))
        for sh, source in cases:
            r = subprocess.run(["unshare", "-Urm", "sh", "-c", sh, "sh", source, app,
                                sys.executable, SCRIPT, self.root],
                               capture_output=True, text=True)
            out = r.stdout + r.stderr
            self.assertIn("between the job folder and it", out)
            self.assertIn("exit 1", out)
            self.assertNotIn("REMOVED", out)
            self.assertNotIn("BLOCKED", out)
            for p in lost:
                self.assertTrue(os.path.isfile(p), out)
            if "tmpfs" in sh:
                self.assertIn("still-there", out)

    # Linux 2, Windows N1a and N1b: a git folder that nobody asked

    def tracked_elsewhere(self, gitdir, how):
        """A git folder at `gitdir` tracks co/node_modules/tracked.md, which is then
        changed. how: 'setting' (core.worktree) or 'command' (--work-tree only)."""
        co = os.path.join(self.folder, "co")
        tracked = os.path.join(co, "node_modules", "tracked.md")
        write(tracked, "first\n")
        pre = ["--git-dir", gitdir]
        if how == "setting":
            g(co, "--git-dir", gitdir, "config", "core.bare", "false")
            g(co, "--git-dir", gitdir, "config", "core.worktree", co)
        else:
            pre += ["--work-tree", co]
        g(co, *pre, "add", "-f", "node_modules/tracked.md")
        g(co, *pre, "commit", "-m", "tracked")
        write(tracked, "changed, and only here\n")
        return tracked

    def check_text(self, tracked):
        with open(tracked, encoding="utf-8") as f:
            self.assertEqual(f.read(), "changed, and only here\n")

    def test_git_folder_inside_a_folder_with_one_of_the_names(self):  # c4, b6
        cw = os.path.join(self.folder, "a", "node_modules", "cw")
        os.makedirs(cw)
        g(cw, "init")
        tracked = self.tracked_elsewhere(os.path.join(cw, ".git"), "setting")
        self.kept("does not take that folder as the top of a repo", tracked)
        self.check_text(tracked)

    def test_git_folder_under_a_folder_shaped_like_a_git_folder(self):  # c5
        store = os.path.join(self.folder, "store")
        cw = os.path.join(store, "cw")
        for d in (os.path.join(store, "objects"), os.path.join(store, "refs"), cw):
            os.makedirs(d)
        g(cw, "init")
        tracked = self.tracked_elsewhere(os.path.join(cw, ".git"), "setting")
        self.kept("hold objects and refs", tracked)
        self.check_text(tracked)

    def test_git_folder_under_another_name_with_its_work_folder_set(self):  # b5
        store = os.path.join(self.folder, "store.git")
        g(self.folder, "init", "--bare", store)
        tracked = self.tracked_elsewhere(store, "setting")
        self.kept("hold objects and refs", tracked)
        self.check_text(tracked)

    def test_git_folder_used_only_on_the_command_line(self):  # c6, b5b
        meta = os.path.join(self.folder, "meta")
        g(self.folder, "init", "--bare", meta)
        tracked = self.tracked_elsewhere(meta, "command")
        self.kept("hold objects and refs", tracked)
        self.check_text(tracked)

    def test_plain_bare_repo_in_the_job_folder_keeps_every_folder(self):  # the strict rule
        nm, precious = self.node_modules()
        g(self.folder, "init", "--bare", os.path.join(self.folder, "mirror.git"))
        self.kept("hold objects and refs", precious)

    def test_folder_that_can_not_be_listed_keeps_every_folder(self):
        nm, precious = self.node_modules()
        locked = os.path.join(self.folder, "locked")
        os.mkdir(locked)
        real = os.scandir

        def scandir(p="."):
            if os.path.normcase(sr.show(os.fspath(p))) == os.path.normcase(locked):
                raise PermissionError(13, "made up: access denied", locked)
            return real(p)

        with mock.patch.object(sr.os, "scandir", scandir):
            out = self.kept("a .git entry may sit there unseen", precious)
        self.assertIn("NOT-READ", out)
        self.assertIn("NOT EVERYTHING WAS READ", out)

    def test_whole_clone_in_one_folder_does_not_keep_the_others(self):  # a control
        nm, precious = self.node_modules()
        other = os.path.join(self.folder, "other", "node_modules")
        clone = os.path.join(other, "clone")
        os.makedirs(other)
        g(self.repo, "clone", self.bare, clone)
        code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 1, out)
        self.assertFalse(os.path.lexists(nm), out)  # git says it is ignored: it went
        self.assertTrue(os.path.isfile(os.path.join(clone, "a.txt")), out)
        self.assertTrue(os.path.isdir(os.path.join(clone, ".git")), out)

    # Both reviews: a very deep folder tree

    def deep_tree(self, nm, levels):
        """nm/d/d/d... `levels` folders deep, with one file at the bottom. The
        test removes it itself, bottom up, so that no remover has to go that deep."""
        chain = [sr.lp(nm)]
        for _ in range(levels):
            chain.append(os.path.join(chain[-1], "d"))
            os.mkdir(chain[-1])
        bottom = os.path.join(chain[-1], "bottom.txt")
        with open(bottom, "w", encoding="utf-8") as f:
            f.write("deep\n")

        def undo():
            if os.path.lexists(bottom):
                os.unlink(bottom)
            for d in reversed(chain[1:]):
                if os.path.isdir(d):
                    os.rmdir(d)

        self.addCleanup(undo)
        return bottom

    def test_folder_with_a_tree_deeper_than_the_limit_is_kept_whole(self):
        nm, precious = self.node_modules()
        bottom = self.deep_tree(nm, getattr(sr, "MAX_DEPTH", 200) + 5)
        out = self.kept("levels deep", precious, bottom,
                        os.path.join(nm, "pkg", "index.js"))
        self.assertNotIn("BLOCKED", out)
        self.assertNotIn("Traceback", out)
        self.assertIn("SUMMARY", out)

    def test_whole_folder_mode_keeps_a_tree_deeper_than_the_limit(self):
        nm, precious = self.node_modules()
        bottom = self.deep_tree(nm, getattr(sr, "MAX_DEPTH", 200) + 5)
        code, out = self.delete()
        self.assertEqual(code, 1, out)
        self.assertIn("levels deep", out)
        self.assertNotIn("REMOVED", out)
        for p in (precious, bottom, os.path.join(self.repo, "a.txt")):
            self.assertTrue(os.path.lexists(p), "lost %s\n%s" % (p, out))

    def test_tree_that_got_deeper_after_the_checks_ends_with_blocked(self):
        nm, precious = self.node_modules()
        write(os.path.join(nm, "p", "q", "r", "deep.txt"))
        real = sr.last_look
        patches = []

        def late(*a, **k):  # after every check: the remover's own count is all that is left
            res = real(*a, **k)
            patches.append(mock.patch.object(sr, "MAX_DEPTH", 1, create=True))
            patches[-1].start()
            return res

        try:
            with mock.patch.object(sr, "last_look", late):
                code, out = self.end_default("job1", "--delete")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("may already be gone", out)
        self.assertIn("SUMMARY", out)
        self.assertNotIn("REMOVED", out)
        self.assertTrue(os.path.isfile(os.path.join(nm, "p", "q", "r", "deep.txt")), out)

    def test_pythons_own_limit_ends_with_blocked_and_no_traceback(self):
        """Made up: the remover raises what Python raises at its own limit. A real
        tree of 1,000 levels is not built here."""
        nm, precious = self.node_modules()
        for runner, argv in ((run_default, ["end", "--root", self.root, "--job", "job1",
                                            "--delete"]),
                             (run_default, ["sweep", "--root", self.root, "--delete",
                                            "--stale-hours", "0"])):
            with mock.patch.object(sr, "remove_tree", side_effect=RecursionError("made up")):
                code, out = runner(*argv)  # must not raise
            self.assertEqual(code, 2, out)
            self.assertIn("BLOCKED", out)
            self.assertIn("may be gone", out)
            self.assertNotIn("Traceback", out)
            self.assertNotIn("REMOVED", out)

    def test_sweep_goes_on_with_the_next_job_after_a_tree_too_deep(self):
        self.node_modules()
        folder2 = self.make("job2")
        repo2 = self.clean_repo(folder2)
        nm2, _ = self.node_modules(repo2)
        real, calls = sr.remove_tree, []

        def first_fails(*a, **k):
            calls.append(a)
            if len(calls) == 1:
                raise RecursionError("made up")
            return real(*a, **k)

        with mock.patch.object(sr, "remove_tree", first_fails):
            code, out = run_default("sweep", "--root", self.root, "--delete",
                                    "--stale-hours", "0")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("REMOVED", out)
        self.assertFalse(os.path.lexists(nm2), out)

    # Both reviews: --stale-hours

    def test_stale_hours_nan_or_negative_is_a_usage_error(self):
        nm, precious = self.node_modules()
        for value in (["--stale-hours", "nan"], ["--stale-hours", "NaN"],
                      ["--stale-hours", "-1"], ["--stale-hours=-0.5"],
                      ["--stale-hours=-inf"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                run_default("sweep", "--root", self.root, "--delete", *value)
            self.assertEqual(stop.exception.code, 2, value)
            self.assertTrue(os.path.isfile(precious), value)
        code, out = run_default("sweep", "--root", self.root, "--delete", "--stale-hours", "24")
        self.assertIn("SKIP", out)  # the job is fresh, so a good value leaves it
        self.assertTrue(os.path.isfile(precious), out)


class Round5(Ready):
    """What the round 5 Linux review found at 4fc6619: the scratch root is on
    another disk than a repo above it, git stops looking at the disk boundary,
    and that answer was taken as "no repo". Default mode with --delete. Each
    test fails on that head (the mount test where it can run)."""

    kept = Round3.kept
    BOUNDARY = ("fatal: not a git repository (or any parent up to mount point /made/up)\n"
                "Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set).\n",
                "fatal: not a git repository\n"
                "Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set).\n")

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has no default mode")
        super().setUp()

    def stand_in(self, words):
        """Every "not a git repository" that git gives is swapped for `words`, the
        answer git gives when it stops at a disk boundary. Runs on any system."""
        real, seen = subprocess.run, []

        def answer(cmd, *a, **k):
            r = real(cmd, *a, **k)
            if r.returncode != 0 and "not a git repository" in (r.stderr or ""):
                seen.append(cmd)
                r.stderr = words
            return r

        return mock.patch.object(sr.subprocess, "run", answer), seen

    def test_git_answer_that_stops_at_a_disk_boundary_keeps_the_job(self):
        precious = os.path.join(self.repo, "node_modules", "p", "precious.txt")
        write(precious, "only here\n")
        for words in self.BOUNDARY:
            patch, seen = self.stand_in(words)
            with patch:
                out = self.kept("git could not say whether a repo above the job folder "
                                "covers it", precious)
            self.assertTrue(seen, "the stand-in answer was never given\n" + out)
            self.assertIn("NOT-READ", out)
            self.assertRegex(out, "filesystem boundary|mount point")
        code, out = self.end_default("job1", "--delete")  # a control: git's plain answer
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(os.path.dirname(os.path.dirname(precious))), out)

    def test_boundary_answer_for_a_folder_with_no_repo_in_the_job(self):
        cand = os.path.join(self.folder, "plain", "node_modules")
        write(os.path.join(cand, "f.js"))
        for words in self.BOUNDARY:
            patch, seen = self.stand_in(words)
            with patch:
                why, unread = sr.git_problems(cand, [])
            self.assertTrue(seen)
            self.assertTrue(why, "taken as: no repo covers it")
            self.assertRegex(why[0], "filesystem boundary|mount point")
            self.assertEqual(unread, [sr.show(cand)])
        self.assertEqual(sr.git_problems(cand, []), ([], []))  # a control: the plain answer

    def test_real_scratch_root_on_another_disk_than_a_repo_above_on_linux(self):
        # fsb, as the Linux review ran it: a tmpfs is the scratch root, the repo
        # above it tracks a file in the job's node_modules, the file is changed
        if not sys.platform.startswith("linux"):
            self.skipTest("needs Linux")
        probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("this system does not let me make a mount (unshare -Urm)")
        outer = os.path.join(self.top, "outer")
        root = os.path.join(outer, "scratch")
        os.makedirs(root)
        g(outer, "init")
        write(os.path.join(outer, "a.txt"))
        g(outer, "add", "-A")
        g(outer, "commit", "-m", "one")
        tracked = os.path.join(root, "j", "node_modules", "tracked.md")
        sh = ('mount -t tmpfs tmpfs "$1" && "$2" "$3" make --root "$1" --job j && '
              'mkdir "$1/j/node_modules" && echo first > "$4" && '
              'git -C "$5" add -f scratch/j/node_modules/tracked.md && '
              'git -C "$5" commit -q -m tracked && echo changed > "$4" && { '
              '"$2" "$3" end --root "$1" --job j; echo "dry run gave $?"; '
              '"$2" "$3" end --root "$1" --job j --delete; echo "delete gave $?"; '
              'echo "file says $(cat "$4")"; git -C "$5" status --porcelain; }')
        r = subprocess.run(["unshare", "-Urm", "sh", "-c", sh, "sh", root, sys.executable,
                            SCRIPT, tracked, outer], capture_output=True, text=True,
                           env=GIT_ENV)
        out = r.stdout + r.stderr
        self.assertIn("a git repo above the job folder covers it", out)
        self.assertIn("dry run gave 1", out)
        self.assertIn("delete gave 1", out)
        self.assertNotIn("WOULD-REMOVE", out)
        self.assertNotIn("REMOVED", out)
        self.assertNotIn("BLOCKED", out)
        self.assertIn("file says changed", out)
        self.assertIn(" M scratch/j/node_modules/tracked.md", out)


class Round6(Base):
    """What the round 6 Linux review found at 2c2e770: a repo above the job
    folder that git itself can not read. Git walks past it and says "not a git
    repository", and that was taken as "no repo". Now git's "no repo" counts
    only when the disk agrees. Default mode. Each test fails on that head,
    except the two marked as a control."""

    kept = Round3.kept
    CANT_SAY = "git could not say whether a repo above the job folder covers it"

    def setUp(self):
        if OLD:
            self.skipTest("a copy from before the two modes has no default mode")
        super().setUp()

    def above(self, bare=False, link=None):
        """A made-up repo, with a scratch root of its own inside it. The repo
        tracks a file in the job's node_modules; then the file is changed.
        bare: a bare repo instead, which tracks no file on disk.
        link: the root is reached through a junction (Windows) or a symlink
        (elsewhere) inside the repo. "root": outer/scratch is the link.
        "above": outer/joined is the link and the root is a real folder in
        what it points at. Git does not add a file beyond a symlink, so off
        Windows the file is only there, not tracked."""
        outer = os.path.join(self.top, "outer")
        root = os.path.join(outer, "scratch")
        if bare:
            g(self.top, "init", "--bare", outer)
            os.mkdir(root)
        elif link:
            os.mkdir(outer)
            g(outer, "init")
            far = os.path.join(self.top, "elsewhere")
            if link == "root":
                os.makedirs(os.path.join(far, "real-root"))
                link_dir(root, os.path.join(far, "real-root"))
            else:
                os.makedirs(os.path.join(far, "scratch"))
                link_dir(os.path.join(outer, "joined"), far)
                root = os.path.join(outer, "joined", "scratch")
        else:
            os.makedirs(root)
            g(outer, "init")
        code, out = run_default("make", "--root", root, "--job", "j")
        self.assertEqual(code, 0, out)
        tracked = os.path.join(root, "j", "node_modules", "tracked.md")
        write(tracked, "first\n")
        if link and os.name == "nt":
            g(outer, "add", "-f", os.path.relpath(tracked, outer).replace(os.sep, "/"))
            g(outer, "commit", "-m", "tracked")
            write(tracked, "changed\n")
            return outer, root, tracked
        if link:
            write(tracked, "changed\n")
            return outer, root, tracked
        if not bare:
            g(outer, "add", "-f", "scratch/j/node_modules/tracked.md")
            g(outer, "commit", "-m", "tracked")
        write(tracked, "changed\n")
        code, out = run_default("end", "--root", root, "--job", "j")  # still whole: kept
        self.assertEqual(code, 1, out)
        self.assertIn(self.CANT_SAY if bare else "a git repo above the job folder covers it", out)
        return outer, root, tracked

    def stays(self, root, tracked, *needles, say=None):
        """Dry run, then --delete: kept both times, the file as it was."""
        say = say or self.CANT_SAY
        for extra in ((), ("--delete",)):
            code, out = run_default("end", "--root", root, "--job", "j", *extra)
            self.assertNotIn("REMOVED", out, out)
            self.assertNotIn("WOULD-REMOVE", out, out)
            self.assertTrue(os.path.isfile(tracked), "lost %s\n%s" % (tracked, out))
            with open(tracked, encoding="utf-8") as f:
                self.assertEqual(f.read(), "changed\n", out)
            self.assertEqual(code, 1, out)
            self.assertIn(say, out)
            self.assertIn("NOT-READ", out)
            for needle in needles:
                self.assertIn(needle, out)
        return out

    def test_repo_above_with_an_empty_head(self):
        outer, root, tracked = self.above()
        write(os.path.join(outer, ".git", "HEAD"), "")
        self.stays(root, tracked, "git does not take as a repo", os.path.join(outer, ".git"))
        self.assertEqual(sr.git_marks_above(sr.ways_up(root)[0]), ([os.path.join(outer, ".git")], []))

    def test_repo_above_with_a_garbage_head(self):
        outer, root, tracked = self.above()
        write(os.path.join(outer, ".git", "HEAD"), "garbage, not a ref\n")
        self.stays(root, tracked, "git does not take as a repo", os.path.join(outer, ".git"))

    def test_git_file_above_that_points_nowhere(self):
        outer, root, tracked = self.above()
        os.rename(os.path.join(outer, ".git"), os.path.join(self.top, "moved-away"))
        write(os.path.join(outer, ".git"), "gitdir: %s\n" % os.path.join(self.top, "nowhere"))
        self.stays(root, tracked)  # git 2.56 has words of its own for it: kept before too
        # Older git said "not a git repository: <path>", which was taken as "no
        # repo". And whatever git says, the disk is asked: the plain sentence.
        for words in ("fatal: not a git repository: %s" % os.path.join(self.top, "nowhere"),
                      "fatal: not a git repository (or any of the parent directories): .git"):
            with mock.patch.object(sr, "git", lambda *a, **k: (False, words)):
                self.stays(root, tracked)
        with mock.patch.object(sr, "git", lambda *a, **k: (False, words)):
            self.stays(root, tracked, "git does not take as a repo", os.path.join(outer, ".git"))
        self.assertEqual(sr.git_marks_above(sr.ways_up(root)[0]), ([os.path.join(outer, ".git")], []))

    def test_bare_repo_above_with_a_broken_head(self):
        outer, root, tracked = self.above(bare=True)
        write(os.path.join(outer, "HEAD"), "garbage, not a ref\n")
        self.stays(root, tracked, "holds objects and refs, as a bare repo does")

    def test_bare_repo_above_with_no_head_at_all(self):
        outer, root, tracked = self.above(bare=True)
        os.remove(os.path.join(outer, "HEAD"))
        self.stays(root, tracked, "holds objects and refs, as a bare repo does")

    # Windows round 6: the root is reached through a junction (a symlink on
    # Linux) below a repo. Git works from the real path and never sees that repo.

    COVERS = "a git repo above the job folder covers it"

    def can_link(self):
        try:
            link_dir(os.path.join(self.top, "probe-link"), self.outside)
        except (OSError, subprocess.CalledProcessError) as e:
            self.skipTest("this system does not let me make a link: %s" % e)

    def test_root_that_is_a_link_or_junction_below_a_repo(self):
        self.can_link()
        outer, root, tracked = self.above(link="root")
        out = self.stays(root, tracked, "above the link or junction at", say=self.COVERS)
        self.assertIn(root, out)
        if os.name == "nt":  # the repo above did track it, and still has it as changed
            r = subprocess.run(["git", "status", "--porcelain"], cwd=outer, env=GIT_ENV,
                               capture_output=True, text=True)
            self.assertIn(" M scratch/j/node_modules/tracked.md", r.stdout)

    def test_root_in_a_folder_that_is_a_link_or_junction_below_a_repo(self):
        self.can_link()
        outer, root, tracked = self.above(link="above")
        self.stays(root, tracked, "above the link or junction at",
                   os.path.join(outer, "joined"), say=self.COVERS)

    def test_repo_in_the_middle_of_a_chain_of_links(self):
        # first-link -> outer/scratch, itself a link -> elsewhere/real-root. The repo
        # is above neither the path as given nor the real path.
        self.can_link()
        outer, root, tracked = self.above(link="root")
        first = os.path.join(self.top, "first-link")
        link_dir(first, root)
        self.stays(first, tracked, "above the link or junction at", root, say=self.COVERS)
        write(os.path.join(outer, ".git", "HEAD"), "")  # and the same with a broken repo
        self.stays(first, tracked, "git does not take as a repo", os.path.join(outer, ".git"))

    def test_forms_of_a_path_that_a_link_can_give(self):
        for given, want in (("\\\\?\\D:\\a", "D:\\a"), ("/a/b", "/a/b"), ("../b", "../b"),
                            ("\\\\?\\UNC\\server\\share\\a", "\\\\server\\share\\a"),
                            ("\\\\?\\Volume{1-2}\\", "\\\\?\\Volume{1-2}\\")):
            self.assertEqual(sr.plain(given), want)

    def test_link_that_can_not_be_read_counts_as_not_known(self):
        self.can_link()
        outer, root, tracked = self.above(link="root")
        os.rename(os.path.join(outer, ".git"), os.path.join(self.top, "moved-away"))
        with mock.patch.object(sr.os, "readlink", side_effect=OSError("made up")), \
                mock.patch.object(sr.os.path, "realpath", lambda p, **k: os.path.abspath(p)):
            answer, text = sr.repo_over(root)
        self.assertEqual(answer, "unknown", text)
        self.assertIn("could not be read", text)

    def test_broken_repo_above_a_link_or_junction_to_the_root(self):
        self.can_link()
        outer, root, tracked = self.above(link="root")
        write(os.path.join(outer, ".git", "HEAD"), "")
        self.stays(root, tracked, "git does not take as a repo", os.path.join(outer, ".git"))

    def test_linked_root_with_no_repo_above_can_still_be_cleaned(self):
        # a control for the other side: both shapes of a linked root, no repo
        self.can_link()
        far = os.path.join(self.top, "elsewhere")
        os.makedirs(os.path.join(far, "real-root"))
        os.makedirs(os.path.join(far, "scratch"))
        link_dir(os.path.join(self.top, "linked-root"), os.path.join(far, "real-root"))
        link_dir(os.path.join(self.top, "joined"), far)
        for root in (os.path.join(self.top, "linked-root"),
                     os.path.join(self.top, "joined", "scratch")):
            code, out = run_default("make", "--root", root, "--job", "j")
            self.assertEqual(code, 0, out)
            cand = os.path.join(root, "j", "node_modules")
            write(os.path.join(cand, "f.js"))
            if hasattr(sr, "repo_over"):  # not in a copy from before round 6
                self.assertEqual(sr.repo_over(root), ("no", ""))
            code, out = run_default("end", "--root", root, "--job", "j", "--delete")
            self.assertEqual(code, 0, out)
            self.assertIn("REMOVED", out)
            self.assertNotIn("NOT-READ", out)
            self.assertFalse(os.path.lexists(cand), out)
            self.assertTrue(os.path.isdir(os.path.join(root, "j")), out)

    def not_posix_user(self):
        if os.name != "posix":
            self.skipTest("needs Linux or macOS: file modes that count")
        if os.geteuid() == 0:
            self.skipTest("root reads everything, so a mode stops nothing")

    def test_repo_above_with_a_git_folder_that_can_not_be_read_on_linux(self):
        self.not_posix_user()
        outer, root, tracked = self.above()
        os.chmod(os.path.join(outer, ".git"), 0)
        self.addCleanup(os.chmod, os.path.join(outer, ".git"), 0o700)
        self.stays(root, tracked, os.path.join(outer, ".git"))

    def test_folder_above_that_can_not_be_listed_counts_as_not_known_on_linux(self):
        self.not_posix_user()
        mid = os.path.join(self.top, "mid")
        root = os.path.join(mid, "scratch")
        os.makedirs(root)
        code, out = run_default("make", "--root", root, "--job", "j")
        self.assertEqual(code, 0, out)
        tracked = os.path.join(root, "j", "node_modules", "tracked.md")
        write(tracked, "changed\n")
        os.chmod(mid, 0o311)  # may be passed through, may not be listed
        self.addCleanup(os.chmod, mid, 0o700)
        self.stays(root, tracked, "could not be listed", mid)
        os.chmod(mid, 0o700)  # a control: listed again, and no repo above, so it goes
        code, out = run_default("end", "--root", root, "--job", "j", "--delete")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(os.path.dirname(tracked)), out)

    def test_one_folder_asked_alone_with_a_broken_repo_above(self):
        # the second place that asks git: a folder with no repo of the job above it
        outer, root, tracked = self.above()
        write(os.path.join(outer, ".git", "HEAD"), "")
        cand = os.path.dirname(tracked)
        why, unread = sr.git_problems(cand, [])
        self.assertTrue(why, "taken as: no repo covers it")
        self.assertIn(os.path.join(outer, ".git"), why[0])
        self.assertEqual(unread, [sr.show(cand)])

    def test_only_the_one_sentence_of_git_means_no_repo(self):
        ok, words = sr.git(self.top, "rev-parse", "--show-toplevel")  # what this git says
        self.assertFalse(ok)
        self.assertTrue(sr.says_no_repo(words), words)
        self.assertFalse(sr.says_no_repo("fatal: not a git repository: /made/up/.git"))
        self.assertFalse(sr.says_no_repo("fatal: not a git repository"))
        self.assertFalse(sr.says_no_repo(Round5.BOUNDARY[0]))

    def test_broken_git_entry_between_the_job_folder_and_a_folder(self):
        # a control (kept before this round too): the same breakage inside the job
        self.ready()
        pkg = os.path.join(self.folder, "pkg")
        precious = os.path.join(pkg, "node_modules", "precious.txt")
        write(precious, "only here\n")
        g(pkg, "init")
        write(os.path.join(pkg, ".git", "HEAD"), "")
        self.kept("has a .git entry, but git does not take that folder as the top", precious)

    def test_no_repo_above_is_still_removable_and_the_walk_reaches_the_top(self):
        # a control for the other side: a normal machine. Every folder up to the
        # top of the disk is listed (on Windows that is the drive root), nothing
        # is found there, and the folders go.
        self.ready()
        plain = os.path.join(self.folder, "plain", "node_modules")
        ignored = os.path.join(self.repo, "node_modules")
        write(os.path.join(plain, "f.js"))
        write(os.path.join(ignored, "f.js"))
        listed, real = [], os.scandir

        def spy(path):
            listed.append(os.path.normcase(sr.show(os.fspath(path))))
            return real(path)

        with mock.patch.object(sr.os, "scandir", spy):
            found = sr.git_marks_above(sr.ways_up(self.root)[0])
            answer = sr.repo_over(self.root)
        hint = ("a .git entry, a bare repo or a folder that can not be listed is above the "
                "temp folder of this machine; set SCRATCH_REAP_TEST_DIR to another place")
        self.assertEqual(found, ([], []), hint)
        self.assertEqual(answer, ("no", ""), hint)
        real_root = os.path.realpath(self.root)
        drive = os.path.splitdrive(real_root)[0]
        top = os.path.normcase(drive + os.sep)
        self.assertEqual(os.path.dirname(top), top)  # nothing is above it
        if os.name == "nt" and not drive.startswith("\\"):
            self.assertRegex(top, r"^[a-z]:\\$")  # the drive root itself
        self.assertIn(top, listed)
        d = real_root
        while os.path.dirname(d) != d:  # and every folder on the way to it
            self.assertIn(os.path.normcase(d), listed)
            d = os.path.dirname(d)
        code, out = self.end_default("job1", "--delete")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("REMOVED"), 2, out)
        self.assertNotIn("NOT-READ", out)
        self.assertFalse(os.path.lexists(plain), out)
        self.assertFalse(os.path.lexists(ignored), out)
        self.assertTrue(os.path.isdir(self.repo), out)


def all_ids():
    ids = []

    def walk(suite):
        for t in suite:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                ids.append(t.id().split(".", 1)[1])

    walk(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    return sorted(ids)


def main():
    """--parts N: run N parts at once (3 at most). --part K/N: run one part. Else: unittest."""
    args = sys.argv[1:]
    if args[:1] == ["--parts"]:
        n = max(1, min(3, int(args[1])))
        procs = [subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "--part",
                                   "%d/%d" % (k, n)] + args[2:], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True) for k in range(1, n + 1)]
        worst = 0
        for k, p in enumerate(procs, 1):
            out = p.communicate()[0]
            print("===== part %d/%d: exit %d =====\n%s" % (k, n, p.returncode, out))
            worst = max(worst, abs(p.returncode))
        print("ALL PARTS OK" if worst == 0 else "SOME PART FAILED")
        return worst
    if args[:1] == ["--part"]:
        k, n = (int(x) for x in args[1].split("/"))
        ids = all_ids()[k - 1::n]  # every n-th test, so slow classes are spread out
        prog = unittest.main(argv=[sys.argv[0]] + args[2:] + ids, exit=False)
        return 0 if prog.result.wasSuccessful() else 1
    prog = unittest.main(exit=False)
    return 0 if prog.result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
