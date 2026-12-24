#!/usr/bin/env python3
"""Offline tests for scripts/gitlab-backup/gitlab-backup.

Real git against local repos; gh, curl and the macOS `security` command are
stand-ins, so nothing leaves the machine.

Supports `--against FILE` for red-control verification.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "gitlab-backup", "gitlab-backup")

# Plays gh, curl and security. State (GitHub repo list, GitLab visibility) is
# in the JSON file named by STUB_STATE.
STUB = r'''
import json, os, subprocess, sys, urllib.parse
from pathlib import Path

tool, args = sys.argv[1], sys.argv[2:]
path = Path(os.environ["STUB_STATE"])
state = json.loads(path.read_text())

if tool == "security":
    print("stub-token")
elif tool == "gh" and args[:2] == ["repo", "list"]:
    for r in state["repos"]:
        if r["org"] == args[2]:
            print("\t".join([r["name"], "true" if r["private"] else "false", r["id"]]))
elif tool == "gh" and args[:2] == ["repo", "clone"]:
    url = "https://github.com/%s.git" % args[2]
    sys.exit(subprocess.call(["git", "clone", "-q", "--mirror", url, args[3]]))
elif tool == "curl":
    sys.stdin.read()
    method = args[args.index("-X") + 1]
    url = args[-1] if args[-1].startswith("https://") else next(a for a in args if a.startswith("https://"))
    route = url.split("/api/v4/", 1)[1]
    data = {}
    for i, a in enumerate(args):
        if a in ("--data", "--data-urlencode"):
            for pair in args[i + 1].split("&"):
                k, v = pair.split("=", 1)
                data[k] = v
    projects = state["projects"]
    if route.startswith("groups/"):
        print(json.dumps({"id": 1}))
    elif method == "POST":
        if data["path"] in projects:
            sys.exit(22)
        projects[data["path"]] = data["visibility"]
        state["seen"].append(data["visibility"])
        state["desc"][data["path"]] = data.get("description", "")
    else:
        slug = urllib.parse.unquote(route.split("/", 1)[1]).split("/")[-1]
        if slug not in projects:
            sys.exit(22)
        if method == "PUT" and "visibility" in data:
            projects[slug] = data["visibility"]
            state["seen"].append(data["visibility"])
        if method == "PUT" and "description" in data:
            state["desc"][slug] = data["description"]
        remote = path.parent / "gitlab" / (slug + ".git")
        refs = subprocess.check_output(["git", "-C", str(remote), "for-each-ref"]) if remote.exists() else b""
        print(json.dumps({"id": urllib.parse.quote(state["group"] + "/" + slug, safe=""),
                          "description": state["desc"].get(slug, ""), "empty_repo": not refs}))
    path.write_text(json.dumps(state))
else:
    sys.exit("unexpected stub call: %s %s" % (tool, args))
'''


class Sandbox:
    def __init__(self, root):
        self.root = Path(root)
        self.github = self.root / "github"
        self.gitlab = self.root / "gitlab"
        self.work = self.root / "work"
        self.state = self.root / "state.json"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        stub = self.root / "stub.py"
        stub.write_text(STUB)
        for tool in ("gh", "curl", "security"):
            f = self.bin / tool
            f.write_text(
                '#!/usr/bin/env bash\nexec "%s" "%s" %s "$@"\n'
                % (Path(sys.executable).as_posix(), stub.as_posix(), tool),
                newline="\n",
            )
            f.chmod(0o755)
        cfg = self.root / "gitconfig"
        cfg.write_text(
            "[user]\n\tname = t\n\temail = t@example.invalid\n"
            '[url "%s/"]\n\tinsteadOf = https://github.com/\n'
            '[url "%s/"]\n\tinsteadOf = https://gitlab.com/zao-creatorz/\n'
            % (self.github.as_posix(), self.gitlab.as_posix())
        )
        self.env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=str(cfg),
            GIT_CONFIG_NOSYSTEM="1",
            GITLAB_BACKUP_DIR=self.work.as_posix(),
            STUB_STATE=str(self.state),
        )
        self.env.pop("GITLAB_GROUP", None)
        self.save({"group": "zao-creatorz", "repos": [], "projects": {}, "desc": {}, "seen": []})

    def load(self):
        return json.loads(self.state.read_text())

    def save(self, state):
        self.state.write_text(json.dumps(state))

    def git(self, *args):
        return subprocess.run(
            ["git", *args], env=self.env, check=True, capture_output=True, text=True
        ).stdout

    def make_repo(self, name, repo_id, private, content="one"):
        """Create (or recreate) a GitHub repo with one commit, plus its empty GitLab remote."""
        src = self.root / ("src-" + repo_id)
        self.git("init", "-q", "-b", "main", str(src))
        (src / "f").write_text(content)
        self.git("-C", str(src), "add", "f")
        self.git("-C", str(src), "commit", "-qm", content)
        bare = self.github / "bettercallzaal" / (name + ".git")
        self.git("clone", "-q", "--bare", str(src), str(bare))
        dest = self.gitlab / ("bettercallzaal-%s.git" % name)
        if not dest.exists():
            self.git("init", "-q", "--bare", str(dest))
        state = self.load()
        state["repos"].append(
            {"org": "bettercallzaal", "name": name, "id": repo_id, "private": private}
        )
        self.save(state)

    def backup_head(self, name):
        dest = self.gitlab / ("bettercallzaal-%s.git" % name)
        return self.git("-C", str(dest), "log", "-1", "--format=%s", "main").strip()

    def run(self, *args):
        # Set PATH inside bash so the stand-ins win on every platform.
        return subprocess.run(
            [shutil.which("bash"), "-c", 'PATH="$(cd "$1" && pwd):$PATH" exec bash "$2" "${@:3}"',
             "_", self.bin.as_posix(), Path(TARGET).as_posix(), *args],
            env=self.env, capture_output=True, text=True, timeout=300,
        )


class GitlabBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.box = Sandbox(tmp.name)

    def first_private_backup(self):
        self.box.make_repo("app", "R1", private=True, content="secret")
        res = self.box.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.box.backup_head("app"), "secret")

    def assert_backup_kept_and_never_public(self, res):
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("FAILED bettercallzaal-app ", res.stderr)
        self.assertEqual(self.box.backup_head("app"), "secret")
        state = self.box.load()
        self.assertEqual(state["projects"]["bettercallzaal-app"], "private")
        self.assertNotIn("public", state["seen"])

    def replace_with_public(self):
        shutil.rmtree(self.box.github / "bettercallzaal" / "app.git", onerror=_force)
        self.box.make_repo("app", "R2", private=False, content="other")

    def test_public_github_repo_is_private_on_gitlab(self):
        self.box.make_repo("app", "R1", private=False)
        res = self.box.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.box.load()["projects"]["bettercallzaal-app"], "private")
        self.assertNotIn("public", self.box.load()["seen"])

    def test_replaced_by_public_repo_does_not_publish_old_backup(self):
        self.first_private_backup()
        state = self.box.load()
        state["repos"] = []
        self.box.save(state)
        self.replace_with_public()
        self.assert_backup_kept_and_never_public(self.box.run())

    def test_renamed_and_name_reused_by_public_repo_does_not_publish_old_backup(self):
        self.first_private_backup()
        old = self.box.github / "bettercallzaal" / "app.git"
        old.rename(old.with_name("app-old.git"))
        state = self.box.load()
        state["repos"][0]["name"] = "app-old"
        self.box.save(state)
        self.box.git("init", "-q", "--bare",
                     str(self.box.gitlab / "bettercallzaal-app-old.git"))
        self.box.make_repo("app", "R2", private=False, content="other")
        self.assert_backup_kept_and_never_public(self.box.run())

    def test_emptied_then_public_repo_does_not_publish_old_backup(self):
        self.first_private_backup()
        bare = self.box.github / "bettercallzaal" / "app.git"
        self.box.git("-C", str(bare), "update-ref", "-d", "refs/heads/main")
        state = self.box.load()
        state["repos"][0]["private"] = False
        self.box.save(state)
        self.assert_backup_kept_and_never_public(self.box.run())

    def use_new_machine(self):
        # same GitHub and GitLab, but no local copy of anything
        self.box.work = self.box.root / "work2"
        self.box.env["GITLAB_BACKUP_DIR"] = self.box.work.as_posix()

    def test_first_backup_records_github_id_on_gitlab(self):
        self.first_private_backup()
        self.assertEqual(self.box.load()["desc"]["bettercallzaal-app"], "github-repo-id:R1")

    def test_new_machine_backs_up_the_same_repo(self):
        self.first_private_backup()
        self.use_new_machine()
        res = self.box.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.box.backup_head("app"), "secret")

    def test_new_machine_replaced_repo_does_not_overwrite_backup(self):
        self.first_private_backup()
        self.use_new_machine()
        state = self.box.load()
        state["repos"] = []
        self.box.save(state)
        self.replace_with_public()
        self.assert_backup_kept_and_never_public(self.box.run())
        # the clone made by the failed run must not unlock the next one
        self.assert_backup_kept_and_never_public(self.box.run())

    def test_new_machine_backup_without_id_is_left_alone(self):
        self.first_private_backup()
        self.use_new_machine()
        state = self.box.load()
        state["desc"] = {}
        self.box.save(state)
        self.assert_backup_kept_and_never_public(self.box.run())


class BackupSurvivesGithubMistakes(unittest.TestCase):
    """GitHub loses or rewrites something after a good backup; GitLab must keep it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.box = Sandbox(tmp.name)
        self.box.make_repo("app", "R1", private=True)
        self.src = str(self.box.root / "src-R1")
        self.hub = str(self.box.github / "bettercallzaal" / "app.git")
        self.lab = str(self.box.gitlab / "bettercallzaal-app.git")
        self.commit("two")
        self.box.git("-C", self.src, "tag", "v1")
        self.box.git("-C", self.src, "push", "-q", self.hub, "main", "main:side", "v1")
        self.ok()
        self.before = self.refs()

    def commit(self, message, *extra):
        self.box.git("-C", self.src, "commit", "-q", "--allow-empty", "-m", message, *extra)

    def hub_git(self, *args):
        return self.box.git("-C", self.hub, *args)

    def refs(self):
        out = self.box.git("-C", self.lab, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines())

    def ok(self):
        res = self.box.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def refused(self):
        for _ in range(2):  # the next run must not get through either
            res = self.box.run()
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("FAILED bettercallzaal-app (push", res.stderr)
            self.assertEqual(self.refs(), self.before)

    def test_new_commits_branches_and_tags_are_copied(self):
        self.commit("three")
        self.box.git("-C", self.src, "tag", "v2")
        self.box.git("-C", self.src, "push", "-q", self.hub, "main", "main:more", "v2")
        self.ok()
        after = self.refs()
        head = self.box.git("-C", self.src, "rev-parse", "HEAD").strip()
        for ref in ("refs/heads/main", "refs/heads/more", "refs/tags/v2"):
            self.assertEqual(after[ref], head, ref)

    def test_rewritten_history_is_refused(self):
        self.commit("rewritten", "--amend")
        self.box.git("-C", self.src, "push", "-qf", self.hub, "main")
        self.refused()

    def test_shortened_history_is_refused(self):
        self.hub_git("update-ref", "refs/heads/main", "refs/heads/main~1")
        self.refused()

    def test_moved_tag_is_refused(self):
        self.hub_git("update-ref", "refs/tags/v1", "refs/heads/main~1")
        self.refused()

    def test_deleted_branch_is_kept(self):
        self.hub_git("update-ref", "-d", "refs/heads/side")
        self.ok()
        self.assertEqual(self.refs(), self.before)

    def test_deleted_main_is_kept(self):
        self.hub_git("update-ref", "-d", "refs/heads/main")
        self.ok()
        self.assertEqual(self.refs(), self.before)

    def test_deleted_tag_is_kept(self):
        self.hub_git("update-ref", "-d", "refs/tags/v1")
        self.ok()
        self.assertEqual(self.refs(), self.before)


class ArgumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.box = Sandbox(tmp.name)
        self.box.make_repo("app", "R1", private=True)

    def assert_nothing_touched(self):
        self.assertFalse(self.box.work.exists())
        self.assertEqual(self.box.load()["projects"], {})

    def test_dry_run_touches_nothing(self):
        res = self.box.run("--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("would mirror bettercallzaal/app", res.stdout)
        self.assert_nothing_touched()

    def test_any_other_argument_exits_2_and_runs_nothing(self):
        for args in (["--dryrun"], ["--help"], ["-n"], [""], ["--dry-run", "x"], ["x", "--dry-run"]):
            with self.subTest(args=args):
                res = self.box.run(*args)
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
                self.assertIn("usage:", res.stderr)
                self.assert_nothing_touched()


def _force(func, path, _exc):
    # git marks object files read-only, which blocks rmtree on Windows
    os.chmod(path, 0o700)
    func(path)


if __name__ == "__main__":
    if "--against" in sys.argv:
        i = sys.argv.index("--against")
        TARGET = os.path.abspath(sys.argv[i + 1])
        del sys.argv[i:i + 2]
    unittest.main()
