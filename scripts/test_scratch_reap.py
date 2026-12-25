#!/usr/bin/env python3
"""Tests for scripts/scratch-reap (ORD-2571). Standard library plus git. No network.

Every folder here is made up, under a temp folder. Set SCRATCH_REAP_TEST_DIR
to choose where (default: the system temp folder). The "remotes" are bare repos
in that same temp folder, so --online here asks a local folder, not the network.

Run from the repo root:  python3 scripts/test_scratch_reap.py -v

Red control: set SCRATCH_REAP_SCRIPT to another copy of the script, for example
the one from an older commit, and the same tests run against that copy. A test
written for a fix must fail there.
  git show OLDER:scripts/scratch-reap > /some/temp/scratch-reap
  SCRATCH_REAP_SCRIPT=/some/temp/scratch-reap python3 scripts/test_scratch_reap.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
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

    def clean_repo(self, folder, name="repo", ignore="node_modules/\n"):
        """A repo inside the job folder with one commit, pushed to its own made-up remote."""
        self.bare = tempfile.mkdtemp(dir=self.top, suffix=".git")
        g(self.top, "init", "--bare", self.bare)
        repo = os.path.join(folder, name)
        os.mkdir(repo)
        g(repo, "init")
        write(os.path.join(repo, "a.txt"))
        write(os.path.join(repo, ".gitignore"), ignore)
        g(repo, "add", "-A")
        g(repo, "commit", "-m", "one")
        g(repo, "remote", "add", "origin", self.bare)
        g(repo, "push", "-u", "origin", "main")
        return repo

    def receipt(self, job="job1"):
        write(sr.receipt_path(self.root, job), "what the job did\n")

    def end(self, job="job1", *extra):
        return run("end", "--root", self.root, "--job", job, *extra)

    def delete(self, job="job1", *extra):
        return self.end(job, "--delete", "--online", *extra)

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
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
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
        self.assertIn("NOT-MINE 1 other item(s)", out)

    def test_sweep_picks_up_a_job_that_ended_but_was_kept(self):
        folder = self.make()
        repo = self.clean_repo(folder)
        self.assertKept(folder, *self.end("job1", "--delete", "--online"), "no receipt")
        self.receipt()
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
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
        code, out = run("sweep", "--root", self.root, "--delete", "--online")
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
        self.assertKept(self.folder, *self.delete(), "not on the remote right now")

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
            self.assertEqual(code, 0, out)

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
            self.assertKept(folder, *self.end("job1", "--online"), "not on the remote right now")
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


if __name__ == "__main__":
    unittest.main()
