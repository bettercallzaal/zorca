#!/usr/bin/env python3
"""Tests for scripts/scratch-reap (ORD-2571). Standard library plus git. No network.

Every folder here is made up, under a temp folder. Set SCRATCH_REAP_TEST_DIR
to choose where (default: the system temp folder).

Run from the repo root:  python3 scripts/test_scratch_reap.py -v
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("scratch_reap", os.path.join(HERE, "scratch-reap"))
_spec = importlib.util.spec_from_loader("scratch_reap", _loader)
sr = importlib.util.module_from_spec(_spec)
_loader.exec_module(sr)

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


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sr.main(list(argv))
    return code, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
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

    def clean_repo(self, folder, name="repo"):
        """A repo inside the job folder with one commit, pushed to its own made-up remote."""
        self.bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        g(self.top, "init", "--bare", self.bare)
        repo = os.path.join(folder, name)
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        write(os.path.join(repo, ".gitignore"), "node_modules/\n")
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "one")
        g(repo, "remote", "add", "origin", self.bare)
        g(repo, "push", "-u", "origin", "main")
        return repo

    def receipt(self, job="job1"):
        write(sr.receipt_path(self.root, job), "what the job did\n")

    def end(self, job="job1", *extra):
        return run("end", "--root", self.root, "--job", job, *extra)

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
        self.assertKept(self.folder, *self.end("job1", "--delete"), "unsaved file")

    def test_untracked_file(self):
        write(os.path.join(self.repo, "new.txt"))
        self.assertKept(self.folder, *self.end("job1", "--delete"), "unsaved file")

    def test_staged_file(self):
        write(os.path.join(self.repo, "new.txt"))
        g(self.repo, "add", "new.txt")
        self.assertKept(self.folder, *self.end("job1", "--delete"), "unsaved file")

    def test_stash(self):
        write(os.path.join(self.repo, "a.txt"), "edited\n")
        g(self.repo, "stash")
        self.assertKept(self.folder, *self.end("job1", "--delete"), "stashed work")

    def test_loose_file_outside_any_repo(self):
        write(os.path.join(self.folder, "notes.txt"))
        self.assertKept(self.folder, *self.end("job1", "--delete"), "loose file")

    def test_named_scratch_folder_is_not_loose(self):
        write(os.path.join(self.folder, "logs", "run.log"))
        self.assertKept(self.folder, *self.end("job1", "--delete"), "loose file")
        code, out = self.end("job1", "--delete", "--scratch", "logs")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.folder))

    def test_keep_file(self):
        write(os.path.join(self.folder, "KEEP"))
        self.assertKept(self.folder, *self.end("job1", "--delete"), "marked to keep")

    def test_no_receipt(self):
        os.remove(sr.receipt_path(self.root, "job1"))
        self.assertKept(self.folder, *self.end("job1", "--delete"), "no receipt")

    def test_empty_receipt(self):
        write(sr.receipt_path(self.root, "job1"), "")
        self.assertKept(self.folder, *self.end("job1", "--delete"), "receipt is empty")

    def test_reason_is_written_to_kept_file(self):
        write(os.path.join(self.repo, "new.txt"))
        self.end("job1", "--delete")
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
        self.assertKept(self.folder, *self.end("job1", "--delete"), "not pushed")

    def test_side_branch_not_pushed(self):
        repo = self.clean_repo(self.folder)
        g(repo, "checkout", "-b", "side")
        write(os.path.join(repo, "b.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "two")
        g(repo, "checkout", "main")
        self.assertKept(self.folder, *self.end("job1", "--delete"), "refs/heads/side has 1 commit")

    def test_no_remote(self):
        repo = os.path.join(self.folder, "repo")
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "one")
        self.assertKept(self.folder, *self.end("job1", "--delete"), "no remote")

    def test_online_catches_a_push_the_remote_no_longer_has(self):
        repo = self.clean_repo(self.folder)
        g(self.bare, "update-ref", "-d", "refs/heads/main")  # remote lost the branch
        code, out = self.end("job1")  # offline: local record still says pushed
        self.assertEqual(code, 0, out)
        self.assertKept(self.folder, *self.end("job1", "--delete", "--online"),
                        "not on the remote right now")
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
        self.assertKept(self.folder, *self.end("job1", "--delete"), "git worktree remove")

    def test_broken_git_read_is_not_taken_for_clean(self):
        repo = self.clean_repo(self.folder)
        with mock.patch.object(sr, "git", return_value=(False, "")):
            self.assertKept(self.folder, *self.end("job1", "--delete"), "git could not read it")
        self.assertTrue(os.path.isdir(repo))


class NotMine(Base):
    def test_folder_that_was_there_before(self):
        old = os.path.join(self.root, "old-work")
        write(os.path.join(old, "file.txt"))
        code, out = run("make", "--root", self.root, "--job", "old-work")
        self.assertEqual(code, 2, out)
        self.assertIn("already there", out)
        self.assertKept(old, *self.end("old-work", "--delete"), "not in my list")
        self.assertTrue(os.path.isfile(os.path.join(old, "file.txt")))

    def test_forged_marker_without_a_list_line(self):
        fake = os.path.join(self.root, "fake")
        write(os.path.join(fake, sr.MARKER), json.dumps({"job": "fake", "token": "abc"}))
        self.assertKept(fake, *self.end("fake", "--delete"), "not in my list")

    def test_marker_token_changed(self):
        folder = self.make()
        self.receipt()
        write(os.path.join(folder, sr.MARKER), json.dumps({"job": "job1", "token": "wrong"}))
        self.assertKept(folder, *self.end("job1", "--delete"), "token does not match")

    def test_marker_missing(self):
        folder = self.make()
        self.receipt()
        os.remove(os.path.join(folder, sr.MARKER))
        self.assertKept(folder, *self.end("job1", "--delete"), "marker file is missing")

    def test_folder_swapped_for_another(self):
        folder = self.make()
        self.receipt()
        with open(os.path.join(folder, sr.MARKER), encoding="utf-8") as f:
            marker = f.read()
        os.rename(folder, folder + "-moved")
        write(os.path.join(folder, sr.MARKER), marker)  # same token, new folder
        self.assertKept(folder, *self.end("job1", "--delete"), "file id differs")

    def test_job_folder_swapped_for_a_link_to_real_work(self):
        folder = self.make()
        self.receipt()
        os.rename(folder, folder + "-moved")
        link_dir(folder, self.outside)
        code, out = self.end("job1", "--delete")
        self.assertEqual(code, 1, out)
        self.assertIn("link or junction", out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_bad_job_names(self):
        for name in ("../real-work", "a/b", "DELETE-ME-old", "delete-me", ".zao-jobs", ""):
            code, out = run("make", "--root", self.root, "--job", name)
            self.assertEqual(code, 2, (name, out))
        code, out = self.end("../real-work", "--delete")
        self.assertEqual(code, 1, out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_root_may_not_be_a_drive_or_missing(self):
        drive = os.path.splitdrive(os.path.abspath(self.top))[0] + os.sep
        for root in (drive, os.path.join(self.top, "nope")):
            code, out = run("sweep", "--root", root, "--delete")
            self.assertEqual(code, 2, out)


class Links(Base):
    def test_link_out_of_the_folder_refuses(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        link_dir(os.path.join(folder, "node_modules"), self.outside)
        self.assertKept(folder, *self.end("job1", "--delete"), "points outside the folder")
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_link_inside_the_folder_is_fine_and_removed_as_a_link(self):
        folder = self.make("job1", "--scratch", "store")
        self.clean_repo(folder)
        self.receipt()
        write(os.path.join(folder, "store", "pkg", "index.js"))
        link_dir(os.path.join(folder, "node_modules"), os.path.join(folder, "store", "pkg"))
        code, out = self.end("job1", "--delete")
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
                mock.patch.object(sr.os, "chmod", lambda *a, **k: None):
            code, out = self.end("job1", "--delete")
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("refused by hook", out)
        self.assertLessEqual(len(calls), 2, "must stop at the first refusal")
        self.assertTrue(os.path.isfile(os.path.join(folder, sr.MARKER)), "marker goes last")
        self.assertTrue(os.path.isdir(repo))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)

    def test_stopped_removal_is_finished_by_the_next_run(self):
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
            code, out = self.end("job1", "--delete")
        self.assertEqual(code, 2, out)
        self.assertEqual(len(seen), 1)
        self.assertTrue(os.path.isfile(os.path.join(folder, sr.MARKER)), "marker goes last")
        self.assertTrue(os.path.isdir(repo))  # half removed: git can no longer read it
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertIn("REMOVED", out)
        self.assertFalse(os.path.lexists(folder))

    def test_stopped_removal_still_refuses_a_swapped_folder(self):
        folder = self.make()
        self.clean_repo(folder)
        self.receipt()
        with mock.patch.object(sr, "remove_tree", side_effect=sr.Blocked("refused")):
            self.assertEqual(self.end("job1", "--delete")[0], 2)
        os.rename(folder, folder + "-moved")
        write(os.path.join(folder, "real.txt"))
        self.assertKept(folder, *self.end("job1", "--delete"), "file id differs")

    def test_paths_longer_than_260_characters(self):
        folder = self.make("job1", "--scratch", "store")
        self.clean_repo(folder)
        self.receipt()
        deep = sr.lp(os.path.join(folder, "store", *["d" * 50] * 6))
        os.makedirs(deep)
        with open(os.path.join(deep, "f.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assertGreater(len(deep), 300)
        code, out = self.end("job1", "--delete")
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

        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 1, out)  # one folder was kept
        self.assertFalse(os.path.lexists(clean), out)
        self.assertTrue(os.path.isfile(os.path.join(dirty, "repo", "unsaved.txt")))
        self.assertIn("unsaved file", out)
        self.assertTrue(os.path.isdir(live))
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isfile(os.path.join(stranger, "file.txt")))
        self.assertIn("NOT-MINE 1 other item(s)", out)

    def test_sweep_picks_up_a_job_that_ended_but_was_kept(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.assertKept(folder, *self.end("job1", "--delete"), "no receipt")
        self.receipt()
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(repo))

    def test_sweep_with_nothing_in_the_list(self):
        write(os.path.join(self.root, "someone-elses", "file.txt"))
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "someone-elses", "file.txt")))


if __name__ == "__main__":
    unittest.main()
