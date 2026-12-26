#!/usr/bin/env python3
"""Tests for scripts/scratch-reap (ORD-2571). Standard library plus git. No network.

Every folder here is made up, under a temp folder. Set SCRATCH_REAP_TEST_DIR
to choose where (default: the system temp folder). No folder above that place
may hold a git repo: the script keeps everything below one.

Run from the repo root:  python3 scripts/test_scratch_reap.py -v

The suite starts git many times, which is slow on Windows. To run it in parts at
the same time (3 at most; each test makes its own temp folder, so the parts
share nothing):
  python3 scripts/test_scratch_reap.py --parts 3
One part alone, here the second of three:
  python3 scripts/test_scratch_reap.py --part 2/3
One class or one test, the plain unittest way:
  python3 scripts/test_scratch_reap.py Round3
  python3 scripts/test_scratch_reap.py Round3.test_a_bare_repo_inside_node_modules_keeps_it

Red control: set SCRATCH_REAP_SCRIPT to another copy of the script, for example
the one from an older commit, and the same tests run against that copy. A test
written for a fix must fail there.
  git show OLDER:scripts/scratch-reap > /some/temp/scratch-reap
  SCRATCH_REAP_SCRIPT=/some/temp/scratch-reap python3 scripts/test_scratch_reap.py
"""
import ast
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


def wipe(path):
    """Clean up a made-up folder. The tested remover can not be used for it: it
    takes only folders that can be made again. Never follows a link."""
    path = sr.lp(path)
    kind = sr.what_is(path)
    if kind == "dir":
        for e in list(os.scandir(path)):
            wipe(e.path)
        os.rmdir(path)
    elif kind:
        try:
            os.unlink(path)
        except PermissionError:
            if kind == "link":
                os.rmdir(path)
            else:
                os.chmod(path, stat.S_IWRITE)
                os.unlink(path)


def run(*argv):
    """Run the script. Returns its exit code and everything it printed."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sr.main(list(argv))
    return code, out.getvalue() + err.getvalue()


def contents(folder):
    """Every path under folder, as a tuple of its parts, with the bytes of each
    file. Never follows a link."""
    found, todo = {}, [(sr.lp(folder), ())]
    while todo:
        d, parts = todo.pop()
        for e in os.scandir(d):
            here, kind = parts + (e.name,), sr.what_is(e.path)
            found[here] = kind
            if kind == "dir":
                todo.append((e.path, here))
            elif kind == "file":
                with open(e.path, "rb") as f:
                    found[here] = f.read()
    return found


PAIRS = {}  # ignore text -> a folder with a repo and its remote, made once


def pushed_pair(ignore):
    """A repo with one commit, pushed to a bare repo next to it. Real git makes it
    once for each run of this file; each test gets its own full copy."""
    if ignore not in PAIRS:
        top = tempfile.mkdtemp(dir=os.environ.get("SCRATCH_REAP_TEST_DIR"))
        atexit.register(wipe, top)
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
        self.top = tempfile.mkdtemp(dir=os.environ.get("SCRATCH_REAP_TEST_DIR"))
        self.addCleanup(wipe, self.top)
        self.root = os.path.join(self.top, "scratch")
        self.outside = os.path.join(self.top, "real-work")
        os.mkdir(self.root)
        write(os.path.join(self.outside, "precious.txt"), "do not lose\n")
        self.bare = None

    def make(self, job="job1"):
        code, out = run("make", "--root", self.root, "--job", job)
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

    def end(self, job="job1", *extra):
        return run("end", "--root", self.root, "--job", job, *extra)

    def delete(self, job="job1"):
        """`end --delete`. Whatever the case, only folders that can be made again
        may go: never the job folder, never a .git, never another file."""
        folder = os.path.join(self.root, job)
        there = sr.what_is(folder) == "dir"
        before = contents(folder) if there else {}
        code, out = self.end(job, "--delete")
        self.assertNotIn("all clean", out.lower(), out)
        if there:
            self.assertTrue(os.path.isdir(folder), "the job folder is gone\n" + out)
            after = contents(folder)
            for parts in sorted(before):
                if after.get(parts, 0) != before[parts]:
                    self.assertTrue(REMAKE_NAMES & set(parts),
                                    "removed or changed %s\n%s" % ("/".join(parts), out))
                    self.assertNotIn(".git", parts, "removed a .git\n" + out)
        return code, out

    def ready(self):
        """A job folder with one clean, pushed repo."""
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder)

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
        self.assertNotIn("REMOVED", out)
        self.assertTrue(os.path.isdir(folder), "folder must still be there")


class HappyPath(Base):
    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder)
        self.two = [os.path.join(self.repo, "node_modules"),  # ignored by git
                    os.path.join(self.folder, "node_modules")]  # in no repo: by its name
        for nm in self.two:
            write(os.path.join(nm, "pkg", "index.js"))

    def test_dry_run_is_default_and_removes_nothing(self):
        code, out = self.end()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("WOULD-REMOVE"), 2, out)
        for nm in self.two:
            self.assertTrue(os.path.isfile(os.path.join(nm, "pkg", "index.js")))

    def test_delete_removes_the_two_folders_and_nothing_else(self):
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("REMOVED"), 2, out)
        for nm in self.two:
            self.assertFalse(os.path.lexists(nm), out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)


class NoWholeFolder(Base):
    """The job folder never goes: the switch for it is gone, and so is the code."""

    def setUp(self):
        super().setUp()
        self.ready()
        self.nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(self.nm, "x.js"))

    def test_the_old_switch_stops_with_a_plain_message_and_deletes_nothing(self):
        end = ["end", "--root", self.root, "--job", "job1"]
        sweep = ["sweep", "--root", self.root, "--stale-hours", "0"]
        before = self.snapshot()
        for argv in (end + ["--whole-folder"],
                     end + ["--whole-folder", "--delete"],
                     end + ["--delete", "--whole-folder", "--online"],
                     ["end", "--whole-folder"] + end[1:] + ["--delete", "--online"],
                     ["--whole-folder"] + end + ["--delete"],
                     end + ["--delete", "--whole-folder=1"],
                     sweep + ["--whole-folder", "--delete", "--online"],
                     ["make", "--root", self.root, "--job", "job2", "--whole-folder"]):
            code, out = run(*argv)
            self.assertEqual(code, 2, (argv, out))
            self.assertIn("never removes a job folder", out)
            self.assertIn("nothing was removed", out)
            self.assertEqual(before, self.snapshot(), argv)

    def test_the_switches_that_went_with_it_are_refused(self):
        before = self.snapshot()
        for extra in (["--online"], ["--scratch", "logs"]):
            with contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stop:
                run("end", "--root", self.root, "--job", "job1", "--delete", *extra)
            self.assertEqual(stop.exception.code, 2)
            self.assertEqual(before, self.snapshot())

    def test_the_help_does_not_offer_it(self):
        for cmd in ("make", "end", "sweep", "list"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sr.main([cmd, "--help"])
            for word in ("--whole-folder", "--online", "--scratch"):
                self.assertNotIn(word, out.getvalue())

    def test_the_remover_refuses_everything_but_a_folder_with_one_of_the_names(self):
        named = self.make("node_modules")  # a job that has such a name itself
        write(os.path.join(named, "work.txt"))
        inside = os.path.join(self.folder, "tools", "node_modules")
        write(inside, "a file, not a folder\n")
        linked = os.path.join(self.folder, "node_modules")
        link_dir(linked, self.outside)
        far = os.path.join(self.outside, "node_modules")
        write(os.path.join(far, "x.js"))
        before = contents(self.top)
        for path, job in ((self.folder, self.folder), (self.folder, self.root),
                          (self.root, self.root), (self.repo, self.folder),
                          (os.path.join(self.repo, ".git"), self.folder),
                          (os.path.join(self.repo, "a.txt"), self.folder),
                          (named, named), (inside, self.folder), (linked, self.folder),
                          (far, self.folder),
                          (os.path.join(self.folder, "..", "..", "real-work", "node_modules"),
                           self.folder)):
            with self.assertRaises(sr.Blocked, msg=path):
                sr.remove_tree(path, job)
            self.assertEqual(before, contents(self.top), path)
        sr.remove_tree(self.nm, self.folder)  # a control
        self.assertFalse(os.path.lexists(self.nm))

    def test_only_one_place_in_the_script_deletes(self):
        """Reads the script itself: which function calls something that can delete,
        move or empty a file, and who calls that function."""
        with open(SCRIPT, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        risky = {"unlink", "remove", "rmdir", "removedirs", "rmtree", "rename", "renames",
                 "replace", "truncate", "move", "SetFileInformationByHandle", "DeleteFileW",
                 "system", "popen", "Popen", "run", "chmod", "write_text", "write_bytes"}
        found, callers, opens = set(), set(), set()
        for top in tree.body:
            name = getattr(top, "name", "(top)")
            for n in ast.walk(top):
                if (isinstance(n, ast.Attribute) and n.attr in risky
                        # text has a .replace too; only the one of os moves a file
                        and (n.attr != "replace" or getattr(n.value, "id", "") == "os")):
                    found.add((name, n.attr))
                if isinstance(n, ast.Name) and n.id in ("remove_tree", "win_delete_readonly"):
                    callers.add((name, n.id))
                if (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open"
                        and len(n.args) > 1 and n.args[1].value not in ("rb", "r")):
                    opens.add((name, n.args[1].value))
        self.assertEqual(found, {("remove_tree", "unlink"), ("remove_tree", "rmdir"),
                                 ("remove_tree", "chmod"), ("git", "run"),
                                 ("win_delete_readonly", "SetFileInformationByHandle")})
        self.assertEqual(callers, {("handle_remake", "remove_tree"),
                                   ("remove_tree", "win_delete_readonly")})
        self.assertEqual(opens, {("append_line", "a"), ("cmd_make", "w")})
        self.assertEqual(sr.REMAKE, REMAKE_NAMES)


class WorkStays(Base):
    """Work that is not saved, in every shape the reviews of the old whole-folder
    mode used. The node_modules next to it goes; nothing else is touched."""

    IGNORE = "node_modules/\n.env\nrecordings/\nnotes/\ndist/\ntmp/\n.worktrees/\n"

    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.repo = self.clean_repo(self.folder, ignore=self.IGNORE)

    def stays(self, *paths):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        code, out = self.delete()  # checks every other file, byte for byte
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("REMOVED"), 1, out)
        self.assertFalse(os.path.lexists(nm), out)
        for p in paths:
            self.assertTrue(os.path.lexists(p), "lost %s\n%s" % (p, out))

    def test_changed_untracked_staged_and_loose_files(self):
        write(os.path.join(self.repo, "a.txt"), "edited\n")
        write(os.path.join(self.repo, "staged.txt"))
        g(self.repo, "add", "staged.txt")
        write(os.path.join(self.repo, "new.txt"))
        write(os.path.join(self.folder, "notes.txt"))
        write(os.path.join(self.folder, "logs", "run.log"))
        self.stays(os.path.join(self.repo, "new.txt"), os.path.join(self.folder, "notes.txt"))

    def test_file_hidden_with_skip_worktree(self):
        g(self.repo, "update-index", "--skip-worktree", "a.txt")
        write(os.path.join(self.repo, "a.txt"), "edited, and hidden from git status\n")
        self.stays()

    def test_ignored_env_recording_notes_and_dist(self):
        paths = [os.path.join(self.repo, *p.split("/")) for p in (
            ".env", "recordings/call.wav", "notes/private.md", "dist/out.js")]
        for p in paths:
            write(p, "SECRET-VALUE\n")
        self.stays(*paths)
        self.assertNotIn("SECRET-VALUE", self.end()[1], "never content")

    def test_stash_and_a_stash_that_was_dropped(self):
        for text in ("one\n", "two\n"):
            write(os.path.join(self.repo, "a.txt"), text)
            g(self.repo, "stash")
        g(self.repo, "stash", "drop")
        self.stays()

    def test_commits_that_are_nowhere_else(self):
        self.commit(self.repo, "main.txt")  # not pushed
        g(self.repo, "checkout", "-b", "side")
        self.commit(self.repo, "side.txt")
        g(self.repo, "tag", "keep-this")
        g(self.repo, "checkout", "main")
        g(self.repo, "branch", "-D", "side")
        g(self.repo, "checkout", "--detach")
        self.commit(self.repo, "detached.txt")
        g(self.repo, "checkout", "main")
        g(self.repo, "reset", "--hard", "HEAD~1")
        self.stays()

    def test_repo_with_no_remote_and_files_in_a_git_folder(self):
        lonely = os.path.join(self.folder, "lonely")
        os.mkdir(lonely)
        g(lonely, "init")
        self.commit(lonely, "work.txt", "never pushed")
        write(os.path.join(self.repo, ".git", "my-notes.md"), "only here\n")
        write(os.path.join(self.repo, ".git", "hooks", "pre-push"), "#!/bin/sh\n")
        self.stays(os.path.join(self.repo, ".git", "my-notes.md"))

    def test_worktree_and_clone_in_ignored_folders(self):
        wt = os.path.join(self.repo, ".worktrees", "w")
        g(self.repo, "worktree", "add", "--detach", wt)
        inner = os.path.join(self.repo, "tmp", "inner")
        os.makedirs(os.path.dirname(inner))
        g(self.repo, "clone", self.bare, inner)
        for d in (wt, inner):
            self.commit(d)
            write(os.path.join(d, "new.txt"))
        write(os.path.join(self.repo, ".worktrees", "stray.txt"))
        self.stays()

    def test_worktree_of_an_outside_repo(self):
        main = os.path.join(self.top, "main-repo")
        os.mkdir(main)
        g(main, "init")
        self.commit(main, "a.txt", "one")
        g(main, "worktree", "add", os.path.join(self.folder, "wt"), "-b", "wt")
        before = contents(main)
        self.stays()
        self.assertEqual(before, contents(main))

    def test_commit_of_a_submodule_that_was_switched_off(self):
        lib = os.path.join(self.top, "lib-src")
        os.mkdir(lib)
        g(lib, "init")
        self.commit(lib, "lib.txt", "lib one")
        g(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", lib, "sub")
        g(self.repo, "commit", "-m", "add sub")
        self.commit(os.path.join(self.repo, "sub"), "work.txt", "never pushed")
        g(self.repo, "submodule", "deinit", "-f", "sub")
        self.stays(os.path.join(self.repo, ".git", "modules", "sub", "HEAD"))

    def test_untracked_file_in_a_folder_over_260_characters(self):
        deep = sr.lp(os.path.join(self.repo, *["d" * 50] * 6))
        os.makedirs(deep)
        with open(os.path.join(deep, "untracked-notes.md"), "w", encoding="utf-8") as f:
            f.write("only here\n")
        self.assertGreater(len(deep), 300)
        self.stays(os.path.join(deep, "untracked-notes.md"))


class NotMine(Base):
    def test_folder_that_was_there_before(self):
        self.make("some-job")  # so the root has my list
        old = os.path.join(self.root, "old-work")
        write(os.path.join(old, "node_modules", "file.txt"))
        code, out = run("make", "--root", self.root, "--job", "old-work")
        self.assertEqual(code, 2, out)
        self.assertIn("already there", out)
        self.assertKept(old, *self.delete("old-work"), "not in my list")
        self.assertTrue(os.path.isfile(os.path.join(old, "node_modules", "file.txt")))

    def test_forged_marker_without_a_list_line(self):
        self.make("some-job")
        fake = os.path.join(self.root, "fake")
        write(os.path.join(fake, sr.MARKER), json.dumps({"job": "fake", "token": "abc"}))
        write(os.path.join(fake, "node_modules", "x.js"))
        self.assertKept(fake, *self.delete("fake"), "not in my list")

    def job_with_a_folder(self):
        folder = self.make()
        write(os.path.join(folder, "node_modules", "x.js"))
        return folder

    def test_marker_token_changed(self):
        folder = self.job_with_a_folder()
        write(os.path.join(folder, sr.MARKER), json.dumps({"job": "job1", "token": "wrong"}))
        self.assertKept(folder, *self.delete(), "token does not match")

    def test_marker_missing(self):
        folder = self.job_with_a_folder()
        os.remove(os.path.join(folder, sr.MARKER))
        self.assertKept(folder, *self.delete(), "marker file is missing")

    def test_folder_swapped_for_another(self):
        folder = self.job_with_a_folder()
        with open(os.path.join(folder, sr.MARKER), encoding="utf-8") as f:
            marker = f.read()
        os.rename(folder, folder + "-moved")
        write(os.path.join(folder, sr.MARKER), marker)  # same token, new folder
        write(os.path.join(folder, "node_modules", "x.js"))
        self.assertKept(folder, *self.delete(), "file id differs")

    def test_job_folder_swapped_for_a_link_to_real_work(self):
        folder = self.job_with_a_folder()
        os.rename(folder, folder + "-moved")
        write(os.path.join(self.outside, "node_modules", "x.js"))
        link_dir(folder, self.outside)
        code, out = self.delete()
        self.assertEqual(code, 1, out)
        self.assertIn("link or junction", out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "node_modules", "x.js")))

    def test_bad_job_names(self):
        self.make("some-job")
        for name in ("../real-work", "a/b", "DELETE-ME-old", "delete-me", ".zao-jobs", ""):
            code, out = run("make", "--root", self.root, "--job", name)
            self.assertEqual(code, 2, (name, out))
        write(os.path.join(self.outside, "node_modules", "x.js"))
        code, out = self.delete("../real-work")
        self.assertEqual(code, 1, out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "node_modules", "x.js")))

    def test_root_may_not_be_a_drive_or_missing(self):
        drive = os.path.splitdrive(os.path.abspath(self.top))[0] + os.sep
        for root in (drive, os.path.join(self.top, "nope")):
            code, out = run("sweep", "--root", root, "--delete")
            self.assertEqual(code, 2, out)


class Links(Base):
    def test_link_inside_the_job_folder_is_kept(self):
        folder = self.make()
        pkg = os.path.join(folder, "store", "pkg", "index.js")
        write(pkg)
        nm = os.path.join(folder, "node_modules")
        link_dir(nm, os.path.dirname(pkg))
        self.assertKept(folder, *self.delete(), "not a real folder")
        self.assertTrue(os.path.lexists(nm))

    def test_remover_never_goes_through_a_link(self):
        folder = self.make()
        victim = os.path.join(folder, "node_modules")
        write(os.path.join(victim, "sub", "f.txt"))
        link_dir(os.path.join(victim, "sub", "out"), self.outside)
        sr.remove_tree(victim, folder)
        self.assertFalse(os.path.lexists(victim))
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))

    def test_refused_delete_is_blocked_and_stops(self):
        folder = self.make()
        for d in ("a", "b"):
            write(os.path.join(folder, d, "node_modules", "f1.js"))
            write(os.path.join(folder, d, "node_modules", "f2.js"))
        calls = []

        def refuse(p, *a, **k):
            calls.append(p)
            raise PermissionError(13, "refused by hook", p)

        with mock.patch.object(sr.os, "unlink", refuse), \
                mock.patch.object(sr, "win_delete_readonly", return_value=False), \
                mock.patch.object(sr.os, "chmod", lambda *a, **k: None):
            code, out = self.delete()
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("refused by hook", out)
        self.assertLessEqual(len(calls), 2, "must stop at the first refusal")
        self.assertTrue(os.path.isfile(os.path.join(folder, sr.MARKER)))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)

    def test_paths_longer_than_260_characters(self):
        folder = self.make()
        nm = os.path.join(folder, "node_modules")
        deep = sr.lp(os.path.join(nm, *["d" * 50] * 6))
        os.makedirs(deep)
        with open(os.path.join(deep, "f.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assertGreater(len(deep), 300)
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm))


class CrashSweep(Base):
    def old(self, folder, hours=48):
        t = time.time() - hours * 3600
        for d, dirs, files in os.walk(folder):
            for n in dirs + files:
                os.utime(os.path.join(d, n), (t, t))
        os.utime(folder, (t, t))

    def test_sweep_after_a_crash(self):
        stranger = os.path.join(self.root, "someone-elses")
        write(os.path.join(stranger, "node_modules", "file.txt"))
        nms = {}
        for job in ("crashed", "crashed-kept", "still-running"):
            ignore = "*.log\n" if job == "crashed-kept" else "node_modules/\n"
            repo = self.clean_repo(self.make(job), ignore=ignore)
            write(os.path.join(repo, "unsaved.txt"))
            nms[job] = os.path.join(repo, "node_modules")
            write(os.path.join(nms[job], "x.js"))
        self.old(os.path.join(self.root, "crashed"))
        self.old(os.path.join(self.root, "crashed-kept"))

        code, out = run("sweep", "--root", self.root)  # dry run first
        self.assertEqual(code, 1, out)
        self.assertIn("WOULD-REMOVE", out)
        self.assertTrue(os.path.isdir(nms["crashed"]))

        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 1, out)  # one folder was kept
        self.assertFalse(os.path.lexists(nms["crashed"]), out)
        for job in nms:
            self.assertTrue(os.path.isfile(os.path.join(self.root, job, "repo", "unsaved.txt")))
        self.assertTrue(os.path.isdir(nms["crashed-kept"]), out)
        self.assertTrue(os.path.isdir(nms["still-running"]), out)
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isfile(os.path.join(stranger, "node_modules", "file.txt")))
        self.assertIn("1 other item(s)", out)

    def test_sweep_picks_up_a_job_that_ended_but_was_kept(self):
        folder = self.make()
        nm = os.path.join(folder, "node_modules")
        write(os.path.join(nm, "x.js"))
        keep = os.path.join(folder, "KEEP")
        write(keep)
        self.assertKept(folder, *self.delete(), "marked to keep")
        os.remove(keep)
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)  # ended, but changed just now: still in use
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isdir(nm))
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm))

    def test_newest_change_looks_at_every_file_and_never_through_a_link(self):
        folder = self.make()
        deep = os.path.join(folder, "a", "b", "node_modules", "x.js")
        write(deep)
        link_dir(os.path.join(folder, "a", "out"), self.outside)
        self.old(self.outside, -5)  # newer than all, but behind a link
        now = time.time()
        for path in (os.path.join(folder, "a", "b", "node_modules"),
                     os.path.join(folder, "a", "b"), os.path.join(folder, "a"), folder):
            os.utime(path, (now - 9000, now - 9000))
        os.utime(os.path.join(folder, sr.MARKER), (now - 9000, now - 9000))
        os.utime(deep, (now + 50, now + 50))  # the newest but for what the link points at
        self.assertAlmostEqual(sr.newest_change(folder), now + 50, delta=2)

    def test_sweep_where_there_is_no_list_refuses_and_writes_nothing(self):
        write(os.path.join(self.root, "someone-elses", "node_modules", "file.txt"))
        before = self.snapshot()
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 2, out)
        self.assertIn("not a scratch root", out)
        self.assertEqual(before, self.snapshot())


class StoppedRemoval(Base):
    """After a removal stopped half way, the next run checks everything again."""

    def setUp(self):
        super().setUp()
        self.folder = self.make()
        self.nm = os.path.join(self.folder, "node_modules")
        write(os.path.join(self.nm, "pkg", "index.js"))
        real_rmdir = os.rmdir

        def refuse(p, *a, **k):
            if os.path.basename(p) == "node_modules":
                raise PermissionError(13, "refused", p)
            return real_rmdir(p, *a, **k)

        with mock.patch.object(sr.os, "rmdir", refuse):
            code, out = self.delete()
        self.assertEqual(code, 2, out)
        self.assertIn("BLOCKED", out)
        self.assertTrue(os.path.isdir(self.nm))

    def test_keep_file_added_after_the_stop(self):
        write(os.path.join(self.folder, "KEEP"))
        self.assertKept(self.folder, *self.delete(), "marked to keep")
        self.assertTrue(os.path.isdir(self.nm))

    def test_repo_added_after_the_stop(self):
        self.commit_in(self.nm)
        self.assertKept(self.folder, *self.delete(), "entry(ies) named .git")
        self.assertTrue(os.path.isfile(os.path.join(self.nm, "work.txt")))

    def commit_in(self, d):
        g(d, "init")
        self.commit(d, "work.txt", "never pushed")

    def test_the_rest_goes_on_the_next_run_or_sweep(self):
        write(os.path.join(self.folder, "rescued-notes.md"))
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 0, out)
        self.assertIn("REMOVED", out)
        self.assertFalse(os.path.lexists(self.nm))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "rescued-notes.md")))


class LastLook(Base):
    """S1: ownership is asked again right before the first delete."""

    def after_checks(self, change):
        real = sr.remake_problems

        def slow(*a, **k):
            res = real(*a, **k)
            change()
            return res

        return mock.patch.object(sr, "remake_problems", slow)

    def test_folder_swapped_while_it_was_being_checked(self):
        folder = self.make()
        write(os.path.join(folder, "node_modules", "x.js"))
        mine = os.path.join(folder, "node_modules", "by-hand.md")

        def swap():
            os.rename(folder, folder + "-moved")
            write(mine)

        with self.after_checks(swap):
            code, out = self.end("job1", "--delete")
        self.assertKept(folder, code, out, "changed while it was being checked")
        self.assertTrue(os.path.isfile(mine))
        self.assertTrue(os.path.isfile(os.path.join(folder + "-moved", "node_modules", "x.js")))

    def test_keep_file_added_while_it_was_being_checked(self):
        folder = self.make()
        write(os.path.join(folder, "node_modules", "x.js"))
        with self.after_checks(lambda: write(os.path.join(folder, "KEEP"))):
            self.assertKept(folder, *self.delete(), "marked to keep")


class WritesNothing(Base):
    """S3: a dry run or a refused run writes nothing anywhere."""

    def test_dry_run_that_would_remove_writes_nothing(self):
        self.ready()
        write(os.path.join(self.repo, "node_modules", "x.js"))
        before = self.snapshot()
        code, out = self.end()
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE", out)
        self.assertEqual(before, self.snapshot())

    def test_dry_run_that_keeps_writes_nothing(self):
        folder = self.make()
        repo = self.clean_repo(folder, ignore="*.log\n")
        write(os.path.join(repo, "node_modules", "new.txt"))
        before = self.snapshot()
        self.assertKept(folder, *self.end(), "does not say that the whole folder is ignored")
        code, out = run("sweep", "--root", self.root, "--stale-hours", "0")
        self.assertEqual(code, 1, out)
        self.assertEqual(before, self.snapshot())

    def test_dry_run_end_does_not_cut_the_quiet_hours_short(self):
        folder = self.make()
        nm = os.path.join(folder, "node_modules")
        write(os.path.join(nm, "x.js"))
        self.end()
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP", out)
        self.assertTrue(os.path.isdir(nm))

    def test_wrong_root_is_refused_and_nothing_is_made_there(self):
        self.ready()
        write(os.path.join(self.repo, "node_modules", "x.js"))
        before = self.snapshot()
        for root in (self.top, self.folder, self.outside):  # parent, job folder, real work
            for argv in (("end", "--root", root, "--job", "job1", "--delete"),
                         ("end", "--root", root, "--job", "repo"),
                         ("sweep", "--root", root, "--delete"),
                         ("list", "--root", root)):
                code, out = run(*argv)
                self.assertEqual(code, 2, (argv, out))
                self.assertIn("not a scratch root", out)
        self.assertEqual(before, self.snapshot())


class Lower(Base):
    """The smaller findings of the first review."""

    def test_list_line_and_marker_with_no_token_are_not_mine(self):  # L1
        self.make("some-job")
        forged = os.path.join(self.root, "forged")
        write(os.path.join(forged, "node_modules", "by-hand.txt"))
        write(os.path.join(forged, sr.MARKER), json.dumps({"job": "forged"}))
        self.ledger_add({"ev": "made", "job": "forged"})
        self.assertKept(forged, *self.end("forged"), "no token")
        self.assertKept(forged, *self.delete("forged"), "no token")

    def test_list_line_with_a_token_but_no_file_id_is_not_mine(self):  # L1
        self.make("some-job")
        forged = os.path.join(self.root, "forged")
        write(os.path.join(forged, "node_modules", "by-hand.txt"))
        write(os.path.join(forged, sr.MARKER), json.dumps({"job": "forged", "token": "abc"}))
        self.ledger_add({"ev": "made", "job": "forged", "token": "abc"})
        self.assertKept(forged, *self.delete("forged"), "no file id")

    def test_read_only_hard_link_keeps_the_flag_on_the_outside_file(self):  # L3
        folder = self.make()
        store = os.path.join(self.outside, "store.bin")
        write(store, "shared\n")
        nm = os.path.join(folder, "node_modules")
        os.makedirs(nm)
        os.link(store, os.path.join(nm, "store.bin"))
        os.chmod(store, stat.S_IREAD)
        self.addCleanup(os.chmod, store, stat.S_IWRITE | stat.S_IREAD)
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm))
        with open(store, encoding="utf-8") as f:
            self.assertEqual(f.read(), "shared\n")
        self.assertFalse(os.stat(store).st_mode & stat.S_IWRITE, "still read-only")

    def test_end_on_a_job_a_person_removed_under_a_removed_line(self):  # L5
        folder = self.make()  # the script writes no such line itself any more
        self.ledger_add({"ev": "removed", "job": "job1"})
        wipe(folder)
        before = self.snapshot()
        for extra in ((), ("--delete",)):
            code, out = self.end("job1", *extra)
            self.assertEqual(code, 0, out)
            self.assertIn("GONE", out)
        self.assertEqual(before, self.snapshot())

    def test_folder_under_a_removed_job_name_is_not_mine(self):  # L5
        folder = self.make()
        self.ledger_add({"ev": "removed", "job": "job1"})
        write(os.path.join(folder, "node_modules", "new-work.txt"))
        self.assertKept(folder, *self.delete(), "already removed")

    def test_list_line_whose_job_is_not_text_does_not_crash(self):  # L6
        self.make()
        self.ledger_add({"ev": "made", "job": ["a", "list"]})
        self.ledger_add({"ev": "ended", "job": {"a": 1}})
        for argv in (("list",), ("sweep",)):
            code, out = run(argv[0], "--root", self.root)
            self.assertEqual(code, 1, out)  # it did not crash, and it says what it did not read
            self.assertIn("NOT-READ", out)
            self.assertIn("2 line(s) of my list could not be read", out)


class Ready(Base):
    """A job folder with one clean, pushed repo."""

    def setUp(self):
        super().setUp()
        self.ready()


class CallerGitVariables(Base):
    """GIT_ variables of the caller must not reach git."""

    def test_no_git_variable_of_the_caller_is_passed_on(self):
        folder = self.make()
        self.clean_repo(folder)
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


class DefaultMode(Ready):
    """Only folders that can be made again go. The job folder never goes."""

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

    def test_a_clean_pushed_job_folder_is_never_removed(self):
        for extra in ((), ("--delete",)):
            code, out = self.end("job1", *extra)
            self.assertEqual(code, 0, out)
            self.assertNotIn("WOULD-REMOVE", out)
            self.assertNotIn("REMOVED", out)
            self.assertIn("KEPT %s (the job folder" % self.folder, out)
            self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_ignored_node_modules_goes_and_the_repo_stays(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        before = self.snapshot()
        code, out = self.end()
        self.assertEqual(code, 0, out)
        self.assertIn("WOULD-REMOVE %s" % nm, out)
        self.assertEqual(before, self.snapshot())  # a dry run writes nothing
        code, out = self.end("job1", "--delete")
        self.gone(code, out, nm)
        self.assertIn("removed 1, would remove 0, kept 0 of 1", out)
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\tended\ton disk", out)

    def test_node_modules_that_git_does_not_ignore_is_kept(self):
        repo = self.clean_repo(self.folder, "plain", ignore="*.log\n")
        nm = os.path.join(repo, "node_modules")
        write(os.path.join(nm, "notes-only-here.md"))
        self.stays(*self.end("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(nm, "notes-only-here.md"))

    def test_node_modules_with_a_tracked_file_is_kept(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "vendored.js"))
        write(os.path.join(nm, "other.js"))
        g(self.repo, "add", "-f", "node_modules/vendored.js")
        g(self.repo, "commit", "-m", "vendored")
        g(self.repo, "push", "origin", "main")
        self.stays(*self.end("job1", "--delete"), "1 tracked file(s) sit inside it",
                   os.path.join(nm, "vendored.js"), os.path.join(nm, "other.js"))

    def test_node_modules_outside_any_repo_goes_by_its_name(self):
        nm = os.path.join(self.folder, "tools", "node_modules")
        write(os.path.join(nm, "x.js"))
        store = os.path.join(self.folder, ".pnpm-store")
        write(os.path.join(store, "v3", "files", "00", "abc"))
        self.gone(*self.end("job1", "--delete"), nm, store)

    def test_dist_and_build_are_never_looked_at(self):  # decision 1
        app = self.clean_repo(self.folder, "app", ignore="dist/\nbuild/\n")
        files = [os.path.join(d, name, "bundle.js") for d in (app, os.path.join(self.folder, "out"))
                 for name in ("dist", "build")]
        for f in files:
            write(f)
        code, out = self.end("job1", "--delete")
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
        self.stays(*self.end("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(repo, "node_modules", "notes.md"),
                   os.path.join(repo, "node_modules", "bundle.js"))

    def test_folder_ignored_through_a_folder_above_it_goes(self):
        repo = self.clean_repo(self.folder, "app", ignore="out/\n")
        nm = os.path.join(repo, "out", "node_modules")
        write(os.path.join(nm, "x.js"))
        self.gone(*self.end("job1", "--delete"), nm)

    def test_a_clone_inside_node_modules_keeps_it(self):  # round 1, B2c
        nm = os.path.join(self.repo, "node_modules")
        clone = os.path.join(nm, "deep", "clone")
        os.makedirs(os.path.dirname(clone))
        g(nm, "clone", self.bare, clone)
        self.commit(clone, "work.txt", "never pushed")
        self.stays(*self.end("job1", "--delete"), "entry(ies) named .git",
                   os.path.join(clone, "work.txt"), os.path.join(clone, ".git", "HEAD"))

    def test_a_worktree_inside_node_modules_keeps_it(self):  # round 1, B2a
        repo = self.clean_repo(self.folder, "app")
        wt = os.path.join(repo, "node_modules", "wt")
        g(repo, "worktree", "add", "--detach", wt)
        write(os.path.join(wt, "untracked-notes.md"))
        self.stays(*self.end("job1", "--delete"), "entry(ies) named .git",
                   os.path.join(wt, "untracked-notes.md"))

    def test_node_modules_that_is_a_link_out_is_kept(self):
        nm = os.path.join(self.repo, "node_modules")
        link_dir(nm, self.outside)
        self.stays(*self.end("job1", "--delete"), "not a real folder",
                   os.path.join(self.outside, "precious.txt"), nm)

    def test_a_link_out_of_node_modules_keeps_it(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "pkg", "index.js"))
        link_dir(os.path.join(nm, "linked"), self.outside)
        self.stays(*self.end("job1", "--delete"), "point outside it",
                   os.path.join(self.outside, "precious.txt"),
                   os.path.join(nm, "pkg", "index.js"))

    def test_a_link_that_stays_inside_node_modules_goes_with_it(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, ".pnpm", "pkg", "index.js"))
        link_dir(os.path.join(nm, "pkg"), os.path.join(nm, ".pnpm", "pkg"))
        self.gone(*self.end("job1", "--delete"), nm)

    def test_keep_file_means_nothing_is_removed(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        write(os.path.join(self.folder, "KEEP"))
        self.stays(*self.end("job1", "--delete"), "marked to keep", nm)

    def test_a_folder_that_is_not_mine_is_not_looked_at(self):
        old = os.path.join(self.root, "old-work")
        nm = os.path.join(old, "node_modules")
        write(os.path.join(nm, "x.js"))
        self.stays(*self.end("old-work", "--delete"), "not in my list", nm)
        os.remove(os.path.join(self.folder, sr.MARKER))
        write(os.path.join(self.repo, "node_modules", "x.js"))
        self.stays(*self.end("job1", "--delete"), "marker file is missing",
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
            code, out = self.end("job1", "--delete")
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
            self.stays(*self.end("job1", "--delete"), "git status failed or gave a "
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
            code, out = self.end("job1", "--delete")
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
            self.stays(*self.end("job1", "--delete"), "not the same real folder",
                       os.path.join(nm, "notes-only-here.md"))

    def test_scratch_root_inside_a_git_repo_keeps_everything(self):
        g(self.top, "init")
        nm = os.path.join(self.folder, "tools", "node_modules")
        write(os.path.join(nm, "x.js"))
        self.stays(*self.end("job1", "--delete"), "a git repo above the job folder",
                   os.path.join(nm, "x.js"))

    def test_long_path_node_modules_with_a_new_file_is_kept(self):  # round 2, B1
        plain = self.clean_repo(self.folder, "plain", ignore="*.log\n")
        deep = sr.lp(os.path.join(plain, *["d" * 50] * 6))
        os.makedirs(os.path.join(deep, "node_modules"))
        with open(os.path.join(deep, "node_modules", "notes.md"), "w", encoding="utf-8") as f:
            f.write("only here\n")
        self.assertGreater(len(deep), 300)
        self.stays(*self.end("job1", "--delete"), "does not say that the whole folder "
                   "is ignored", os.path.join(deep, "node_modules", "notes.md"))

    def test_git_dir_of_the_caller_does_not_decide_what_is_ignored(self):  # round 2, B3
        work = self.clean_repo(self.folder, "work", ignore="*.log\n")
        nm = os.path.join(work, "node_modules")
        write(os.path.join(nm, "notes-only-here.md"))
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(self.repo, ".git"),
                                          "GIT_WORK_TREE": self.repo}):
            self.stays(*self.end("job1", "--delete"), "does not say that the whole "
                       "folder is ignored", os.path.join(nm, "notes-only-here.md"))

    def test_sweep_takes_only_what_can_be_made_again(self):
        nm = os.path.join(self.repo, "node_modules")
        write(os.path.join(nm, "x.js"))
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(nm), out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))
        code, out = run("list", "--root", self.root)
        self.assertIn("job1\topen\ton disk", out)


class ReportWords(Ready):
    """Point 3: say what was removed, what was kept and why, and what was not read."""

    def test_a_run_says_that_the_job_folder_stays(self):
        code, out = self.end()
        self.assertIn("this script never removes it", out)

    def test_a_cut_off_line_in_the_list_is_said(self):
        with open(sr.ledger_path(self.root), "a", encoding="utf-8") as f:
            f.write('{"ev": "made", "job": "half')
        for argv in (("end", "--root", self.root, "--job", "job1"),
                     ("sweep", "--root", self.root), ("list", "--root", self.root)):
            code, out = run(*argv)
            self.assertEqual(code, 1, out)
            self.assertIn("1 line(s) of my list could not be read", out)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_sweep_says_a_folder_under_a_removed_job_name(self):
        self.ledger_add({"ev": "removed", "job": "job1"})
        write(os.path.join(self.folder, "node_modules", "new-work.txt"))
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "0")
        self.assertEqual(code, 1, out)
        self.assertIn("my list says I removed this job", out)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "node_modules",
                                                    "new-work.txt")))


class GitDoesNotLook(Base):
    """Round 3 (found at 641cc1a): places git status does not look, and folders
    that only seem to be a repo. `precious` are files that exist nowhere else and
    must still be there after a run with --delete."""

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

    def kept(self, *precious):
        for extra in ((), ("--delete",)):
            code, out = self.end("job1", *extra)
            self.assertNotIn("REMOVED", out, out)
            self.assertTrue(os.path.isdir(self.folder))
            for p in precious:
                self.assertTrue(os.path.lexists(p), "lost %s\n%s" % (p, out))

    # N1: a file in the folder of a submodule that is not set up

    def test_file_in_a_submodule_folder_after_a_plain_clone(self):  # b-gitlink, sub_uninit_notes
        clone = os.path.join(self.folder, "w")
        g(self.folder, "clone", self.hub_with_submodule(), clone)
        self.assertEqual(os.listdir(os.path.join(clone, "sub")), [])
        notes = os.path.join(clone, "sub", "notes-only-here.md")
        write(notes)
        write(os.path.join(clone, "sub", "deep", "rec.wav"))
        inner = os.path.join(clone, "sub", "node_modules", "notes-only-here.md")
        write(inner)
        self.kept(notes, inner,
                                os.path.join(clone, "sub", "deep", "rec.wav"))

    def test_file_in_a_submodule_folder_that_was_switched_off(self):  # h-deinit
        clone = os.path.join(self.folder, "w")
        g(self.folder, "-c", "protocol.file.allow=always", "clone", "--recurse-submodules",
          self.hub_with_submodule(), clone)
        g(clone, "submodule", "deinit", "-f", "sub")
        self.assertEqual(os.listdir(os.path.join(clone, "sub")), [])
        rec = os.path.join(clone, "sub", "deep", "recording.wav")
        write(rec)
        self.kept(rec)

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
        wipe(os.path.join(inner, ".git"))
        notes = os.path.join(inner, "notes-only-here.md")
        write(notes)
        self.kept(notes,
                                os.path.join(inner, "inner.txt"))

    # N2: a .git entry that git does not take as that folder's own repo

    def test_hand_made_git_folder_with_a_file_in_it(self):  # d-fakedotgit
        repo = self.clean_repo(self.folder, "w")
        notes = os.path.join(repo, "x", ".git", "notes-only-here.md")
        write(notes)
        inner = os.path.join(repo, "x", "node_modules", "notes-only-here.md")
        write(inner)
        self.kept(notes, inner)

    def mirrored(self):
        """w ignores x/; w/x/x is a clean clone. What is put at w/x/.git decides the case."""
        repo = self.clean_repo(self.folder, "w", ignore="node_modules/\nx/\n")
        os.mkdir(os.path.join(repo, "x"))
        g(repo, "clone", self.bare, os.path.join(repo, "x", "x"))
        notes = os.path.join(repo, "x", "notes.txt")
        write(notes, "only here\n")
        return repo, notes

    def test_empty_git_folder_with_mirrored_names(self):  # f-bogusgit, bogus_mirror
        repo, notes = self.mirrored()
        os.mkdir(os.path.join(repo, "x", ".git"))
        self.kept(notes)

    def test_broken_git_folder_left_by_a_stopped_removal(self):  # half_mirror
        repo, notes = self.mirrored()
        half = os.path.join(self.top, "half")
        g(self.top, "clone", self.bare, half)
        os.rename(os.path.join(half, ".git"), os.path.join(repo, "x", ".git"))
        os.remove(os.path.join(repo, "x", ".git", "HEAD"))
        self.kept(notes)

    def test_dangling_git_link_with_mirrored_names(self):  # bogus_mirror_symlink
        repo, notes = self.mirrored()
        try:
            os.symlink(os.path.join(self.top, "nowhere"), os.path.join(repo, "x", ".git"))
        except (OSError, NotImplementedError) as e:
            self.skipTest("this system does not let me make a symlink: %s" % e)
        self.kept(notes)

    def core_worktree(self, other):
        repo = self.clean_repo(self.folder, "w")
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
        self.kept(notes, inner)

    def test_core_worktree_pointing_at_a_clean_copy_outside(self):  # core_worktree_out
        notes, inner = self.core_worktree(os.path.join(self.top, "co-outside"))
        self.kept(notes, inner)


class Round3(Ready):
    """The wrong deletes of the two round 3 reviews (found at 4cbeaa1), with
    --delete. Each test fails on that head."""

    def kept(self, needle, *precious, code=1):
        got, out = self.end("job1", "--delete")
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
        """A made-up list of mounts in the form of /proc/self/mountinfo. Each point
        is a path, or a path and its root field ("/" when not given). The disk
        itself is always on the list, as on a real system."""
        path = os.path.join(self.top, "mountinfo")
        disk = os.path.splitdrive(os.path.abspath(self.top))[0] + os.sep
        with open(path, "wb") as f:
            for i, p in enumerate((disk,) + points):
                p, field = (p, "/") if isinstance(p, str) else p
                real = os.fsencode(os.path.realpath(sr.lp(p))).replace(b" ", b"\\040")
                f.write(b"%d 1 8:1 %s %s rw - ext4 /dev/x rw\n" % (
                    30 + i, field.encode(), real))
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
        for argv in (["end", "--root", self.root, "--job", "job1", "--w", "--d"],
                     ["end", "--root", self.root, "--job", "job1", "--whole", "--delete"],
                     ["end", "--root", self.root, "--job", "job1", "--del"],
                     ["sweep", "--root", self.root, "--del", "--stale", "0"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                run(*argv)
            self.assertEqual(stop.exception.code, 2)
            self.assertTrue(os.path.isfile(os.path.join(self.repo, "a.txt")))

    def test_sweep_leaves_an_ended_job_that_is_in_use_again(self):
        self.assertEqual(self.end("job1", "--delete")[0], 0)
        self.assertIn("job1\tended", run("list", "--root", self.root)[1])
        fresh = os.path.join(self.repo, "node_modules", "pkg", "index.js")
        write(fresh)  # installed again, the folder is being written to
        code, out = run("sweep", "--root", self.root, "--delete")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP", out)
        self.assertNotIn("REMOVED", out)
        self.assertTrue(os.path.isfile(fresh), out)


class Round4(Ready):
    """What the two round 4 reviews found at d9a5da4, with --delete. Each test
    fails on that head, except the two named as a control."""

    kept = Round3.kept
    mount_list = Round3.mount_list
    other_disk = Round3.other_disk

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
            code, out = self.end("job1", "--delete")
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
        code, out = self.end("job1", "--delete")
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
                code, out = self.end("job1", "--delete")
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
        for argv in (["end", "--root", self.root, "--job", "job1", "--delete"],
                     ["sweep", "--root", self.root, "--delete", "--stale-hours", "0"]):
            with mock.patch.object(sr, "remove_tree", side_effect=RecursionError("made up")):
                code, out = run(*argv)  # must not raise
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
            code, out = run("sweep", "--root", self.root, "--delete",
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
                run("sweep", "--root", self.root, "--delete", *value)
            self.assertEqual(stop.exception.code, 2, value)
            self.assertTrue(os.path.isfile(precious), value)
        code, out = run("sweep", "--root", self.root, "--delete", "--stale-hours", "24")
        self.assertIn("SKIP", out)  # the job is fresh, so a good value leaves it
        self.assertTrue(os.path.isfile(precious), out)


class Round5(Ready):
    """What the round 5 Linux review found at 4fc6619: the scratch root is on
    another disk than a repo above it, git stops looking at the disk boundary,
    and that answer was taken as "no repo". With --delete. Each
    test fails on that head (the mount test where it can run)."""

    kept = Round3.kept
    BOUNDARY = ("fatal: not a git repository (or any parent up to mount point /made/up)\n"
                "Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set).\n",
                "fatal: not a git repository\n"
                "Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set).\n")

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
        code, out = self.end("job1", "--delete")  # a control: git's plain answer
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
    only when the disk agrees. Each test fails on that head,
    except the two marked as a control."""

    kept = Round3.kept
    CANT_SAY = "git could not say whether a repo above the job folder covers it"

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
        code, out = run("make", "--root", root, "--job", "j")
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
        code, out = run("end", "--root", root, "--job", "j")  # still whole: kept
        self.assertEqual(code, 1, out)
        self.assertIn(self.CANT_SAY if bare else "a git repo above the job folder covers it", out)
        return outer, root, tracked

    def stays(self, root, tracked, *needles, say=None):
        """Dry run, then --delete: kept both times, the file as it was."""
        say = say or self.CANT_SAY
        for extra in ((), ("--delete",)):
            code, out = run("end", "--root", root, "--job", "j", *extra)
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
            code, out = run("make", "--root", root, "--job", "j")
            self.assertEqual(code, 0, out)
            cand = os.path.join(root, "j", "node_modules")
            write(os.path.join(cand, "f.js"))
            self.assertEqual(sr.repo_over(root), ("no", ""))
            code, out = run("end", "--root", root, "--job", "j", "--delete")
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
        code, out = run("make", "--root", root, "--job", "j")
        self.assertEqual(code, 0, out)
        tracked = os.path.join(root, "j", "node_modules", "tracked.md")
        write(tracked, "changed\n")
        os.chmod(mid, 0o311)  # may be passed through, may not be listed
        self.addCleanup(os.chmod, mid, 0o700)
        self.stays(root, tracked, "could not be listed", mid)
        os.chmod(mid, 0o700)  # a control: listed again, and no repo above, so it goes
        code, out = run("end", "--root", root, "--job", "j", "--delete")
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
        code, out = self.end("job1", "--delete")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("REMOVED"), 2, out)
        self.assertNotIn("NOT-READ", out)
        self.assertFalse(os.path.lexists(plain), out)
        self.assertFalse(os.path.lexists(ignored), out)
        self.assertTrue(os.path.isdir(self.repo), out)


class Round7(Ready):
    """What the round 7 Linux review found at e510363: the scratch root is a bind
    mount of a folder inside a repo. The way up from the mount never passes that
    repo, so git and the disk both say "no repo". The list of mounts shows it.
    The lists here are stand-ins, so these run on any system; the last test makes
    the real case and needs Linux."""

    kept = Round3.kept
    mount_list = Round3.mount_list

    def setUp(self):
        super().setUp()
        self.nm = os.path.join(self.repo, "node_modules")
        self.precious = os.path.join(self.nm, "tracked-above.md")
        write(self.precious, "changed, and only here\n")

    def with_list(self, *points, **how):
        return mock.patch.object(sr, "MOUNT_LIST", self.mount_list(*points, **how))

    def stays(self, needle="a bind mount is on the way to it"):
        code, out = self.end()
        self.assertEqual(code, 1, out)
        self.assertNotIn("WOULD-REMOVE", out)
        out = self.kept(needle, self.precious)
        self.assertIn("NOT-READ", out)
        return out

    def goes(self):
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.nm), out)

    def test_scratch_root_that_is_a_bind_mount_of_a_folder(self):
        with self.with_list((self.root, "/home/me/repo/scratch")):
            out = self.stays()
        self.assertIn("/home/me/repo/scratch", out)

    def test_bind_mount_above_the_scratch_root(self):
        with self.with_list((self.top, "/home/me/repo")):
            self.stays()

    def test_bind_mount_with_another_mount_on_the_same_place(self):
        for points in (((self.root, "/repo/scratch"), (self.root, "/")),
                       ((self.root, "/"), (self.root, "/repo/scratch"))):
            with self.with_list(*points):
                self.stays()

    def test_bind_mount_above_a_disk_that_holds_the_scratch_root(self):
        with self.with_list((self.top, "/repo"), (self.root, "/")):
            self.stays()

    def test_bind_mount_whose_folder_was_deleted_or_is_a_subvolume(self):
        for field in ("/repo/scratch//deleted", "/@home"):
            with self.with_list((self.root, field)):
                self.stays()

    def test_bind_mount_behind_a_link_to_the_scratch_root(self):
        far = os.path.join(self.top, "far")
        os.mkdir(far)
        real, middle, first = (os.path.join(self.top, "real"), os.path.join(far, "middle"),
                               os.path.join(self.top, "first"))
        os.mkdir(real)
        try:
            link_dir(middle, real)
            link_dir(first, middle)
        except (OSError, subprocess.CalledProcessError) as e:
            self.skipTest("this system does not let me make a link: %s" % e)
        for point in (real, far):  # the far end, and a step in the middle of the chain
            with self.with_list((point, "/repo/x")):
                answer, text = sr.repo_over(first)
            self.assertEqual(answer, "unknown", text)
            self.assertIn("a bind mount is on the way", text)
        with self.with_list():
            self.assertEqual(sr.repo_over(first), ("no", ""))  # a control

    def test_one_folder_asked_alone(self):
        cand = os.path.join(self.folder, "plain", "node_modules")
        write(os.path.join(cand, "f.js"))
        with self.with_list((self.root, "/repo/scratch")):
            why, unread = sr.git_problems(cand, [])
        self.assertTrue(why, "taken as: no repo covers it")
        self.assertIn("a bind mount is on the way", why[0])
        self.assertEqual(unread, [sr.show(cand)])

    def test_a_list_that_can_not_be_read_or_can_not_be_right(self):
        path = os.path.join(self.top, "made-up-list")
        with mock.patch.object(sr, "MOUNT_LIST", path):
            self.stays("list of mounts")  # not there
            good = b"25 1 8:1 / / rw,noatime shared:1 - ext4 /dev/x rw\n"
            for text in (b"", b"\n\n", b"garbage\n", good + b"36 25 98:0\n",
                         good + b"36 25 98:0 /repo /mn", good + b"36 25 98:0 /a /b rw - ext4\n",
                         b"25 1 8:1 / /made/up/other/place rw - ext4 /dev/x rw\n"):
                with open(path, "wb") as f:
                    f.write(text)
                self.stays("list of mounts")

    def test_mounts_that_hide_nothing_do_not_keep_the_job(self):  # a control
        beside = os.path.join(self.top, "beside")
        os.mkdir(beside)
        with self.with_list((self.root, "/"), (beside, "/repo/other")):
            self.goes()

    def test_plain_disk_does_not_keep_the_job(self):  # a control
        with self.with_list():
            self.goes()

    def test_real_bind_mount_of_a_folder_in_a_repo_on_linux(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("needs Linux")
        probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("this system does not let me make a mount (unshare -Urm)")
        outer = os.path.join(self.top, "outer")
        inner, point = os.path.join(outer, "scratch"), os.path.join(self.top, "mnt")
        os.makedirs(inner)
        os.mkdir(point)
        g(outer, "init")
        code, out = run("make", "--root", inner, "--job", "j")
        self.assertEqual(code, 0, out)
        tracked = os.path.join(inner, "j", "node_modules", "tracked.md")
        write(tracked, "first\n")
        g(outer, "add", "-f", "scratch/j/node_modules/tracked.md")
        g(outer, "commit", "-m", "tracked")
        write(tracked, "changed\n")
        sh = ('mount --bind "$1" "$2" && { "$3" "$4" end --root "$2" --job j; '
              'echo "dry run gave $?"; "$3" "$4" end --root "$2" --job j --delete; '
              'echo "delete gave $?"; }')
        r = subprocess.run(["unshare", "-Urm", "sh", "-c", sh, "sh", inner, point,
                            sys.executable, SCRIPT], capture_output=True, text=True)
        out = r.stdout + r.stderr
        self.assertTrue(os.path.isfile(tracked), out)
        with open(tracked, encoding="utf-8") as f:
            self.assertEqual(f.read(), "changed\n", out)
        self.assertIn("a bind mount is on the way to it", out)
        self.assertIn("dry run gave 1", out)
        self.assertIn("delete gave 1", out)
        self.assertNotIn("REMOVED", out)
        self.assertNotIn("WOULD-REMOVE", out)
        self.assertNotIn("BLOCKED", out)


class Round8(Ready):
    """What the round 8 Windows review found at d84ae68: a repo in the job that
    tracks files in a node_modules through a junction elsewhere in the job. On
    Windows real git makes the case. Elsewhere git does not go through a link, so
    there the link alone is what must keep the folder."""

    def setUp(self):
        super().setUp()
        self.store = os.path.join(self.folder, "store")
        self.nm = os.path.join(self.store, "node_modules")
        self.file = os.path.join(self.nm, "x")
        write(self.file, "first\n")

    def track(self, repo, path):
        """Commit path (it goes through a junction), then change the file."""
        g(repo, "add", ".")
        if os.name == "nt":  # the case is real: git holds the old text only
            got = subprocess.run(["git", "ls-files", "--", path], cwd=repo, check=True,
                                 capture_output=True, text=True, env=GIT_ENV).stdout
            self.assertEqual(got.strip(), path)
        g(repo, "commit", "-m", "through a junction")

    def stays(self, link, file, needle="elsewhere in the job lead to it"):
        write(file, "changed, and only here\n")
        code, out = self.end()
        self.assertEqual(code, 1, out)
        self.assertNotIn("WOULD-REMOVE", out)
        code, out = self.delete()
        self.assertTrue(os.path.isfile(file), out)
        with open(file, encoding="utf-8") as f:
            self.assertEqual(f.read(), "changed, and only here\n", out)
        self.assertKept(self.folder, code, out, needle)
        self.assertIn(link, out)

    def test_repo_beside_it_tracks_through_a_junction_to_it(self):  # shape 1
        link = os.path.join(self.repo, "vendor")
        link_dir(link, self.nm)
        self.track(self.repo, "vendor/x")
        self.stays(link, self.file)

    def test_repo_beside_it_tracks_through_a_junction_to_the_folder_above(self):  # shape 2
        link = os.path.join(self.repo, "vendor")
        write(os.path.join(self.repo, ".gitignore"), "")
        link_dir(link, self.store)
        self.track(self.repo, "vendor/node_modules/x")
        self.stays(link, self.file)

    def test_same_repo_tracks_an_ignored_folder_through_its_own_junction(self):  # shape 3
        nm = os.path.join(self.repo, "app", "node_modules")
        write(os.path.join(nm, "x"), "first\n")
        link = os.path.join(self.repo, "vendor")
        link_dir(link, nm)
        self.track(self.repo, "vendor/x")
        wipe(self.store)  # so the only folder with a name is the tracked one
        self.stays(link, os.path.join(nm, "x"))

    def test_a_link_into_it_and_a_link_that_has_one_of_the_names(self):
        write(os.path.join(self.nm, "pkg", "i.js"))
        for name, to in (("pkg", os.path.join(self.nm, "pkg")), ("node_modules", self.nm)):
            link = os.path.join(self.repo, name)
            link_dir(link, to)
            self.stays(link, self.file)
            wipe(link)

    def test_a_link_whose_target_can_not_be_read_keeps_every_folder(self):
        link = os.path.join(self.repo, "vendor")
        link_dir(link, self.outside)
        real = os.stat

        def refuse(p, *a, **k):
            if str(p).endswith("vendor"):
                raise PermissionError(13, "made-up refusal")
            return real(p, *a, **k)

        with mock.patch.object(sr.os, "stat", refuse):
            self.stays(link, self.file, "a link whose target could not be read")

    def test_links_that_do_not_lead_to_it_do_not_keep_it(self):  # a control
        beside = os.path.join(self.folder, "store", "node_modules2")
        gone = os.path.join(self.folder, "gone")
        os.mkdir(beside)
        os.mkdir(gone)
        link_dir(os.path.join(self.repo, "beside"), beside)
        link_dir(os.path.join(self.repo, "out"), self.outside)
        link_dir(os.path.join(self.repo, "dangling"), gone)
        link_dir(os.path.join(self.nm, "within"), self.nm)
        os.rmdir(gone)
        code, out = self.delete()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.nm), out)
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "precious.txt")))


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
