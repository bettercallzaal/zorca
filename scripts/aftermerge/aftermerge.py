#!/usr/bin/env python3
"""After a merge: wait for the live site to show it, then write the card.

    aftermerge.py run                     find merged PRs, wait, write cards
    aftermerge.py list                    what was merged, checked, liked, not right
    aftermerge.py mark REPO PR liked      record his answer (or not-right --words ...)
    aftermerge.py mark REPO PR dismiss    stop looking at that PR

It writes files and never sends anything. No model calls. Run it by hand or as a
step inside an existing timer. State and cards live in --home (default
~/.zao/aftermerge), outside the repo. Exit 0 ran, 2 could not read something.
"""

import argparse
import datetime
import glob
import hashlib
import html
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import zaalcheck

DEPLOY_GRACE = 300  # no deployment record after this long: say so
RETRY_5XX = 30  # seconds before the second look at a server error
PAGE_MAX = 3_000_000
STUCK_AFTER = 900  # not live this long after the merge: say so, and stop waiting on it
GIVE_UP = 3 * 86400  # not resolved this long after the merge: never looked at again
# Answers that turn away this script, which says nothing about the page itself.
REFUSED = (401, 403, 429)
FILES_MAX = 100  # gh returns no more changed files than this
# Files that make a change sensitive even when the block says it is not.
SENSITIVE_PATHS = re.compile(
    r"(^|[/._-])(auth|oauth|log-?in|sign-?in|siwe|signer|sessions?|middleware|keys?|wallets?|pay|payments?|checkout"
    r"|billing|admin|private|schema|migrations|supabase|secrets?|passwords?|tokens?|credentials?|cookies?|jwt|stripe"
    r"|webhooks?|permissions?|roles?|policy|policies|rls)([/._-]|$)|(^|/)\.env|\.(sol|sql)$|(^|/)\.github/workflows/",
    re.I)
# Where a new word starts inside a name: WalletSignIn, HeaderAuth, OAuth.
CAPITALS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# Rows in these states are finished: a later run never touches them again.
FINAL = ("card", "broken", "nothing_to_see", "one_at_a_time", "liked", "not_right", "other_run",
         "gave_up", "dismissed")


def sensitive_path(path):
    """True when a file's name says it touches sign-in, money, keys or data."""
    return any(SENSITIVE_PATHS.search(p) for p in (path, CAPITALS.sub("-", path)))


class ReadError(Exception):
    pass


def run_gh(args):
    try:
        p = subprocess.run(["gh"] + args, capture_output=True, encoding="utf-8", timeout=90)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ReadError(f"gh did not run: {e}")
    if p.returncode != 0:
        raise ReadError(f"gh {' '.join(args[:3])}: {p.stderr.strip()[:200]}")
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise ReadError(f"gh {' '.join(args[:3])}: not JSON")


def fetch(url):
    """(status, final_url, text). Status 0 means the page could not be reached."""
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache",
                                               "User-Agent": "aftermerge-check"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read(PAGE_MAX)
            stated = r.headers.get("Content-Length")
            if stated and stated.isdigit() and len(body) < min(int(stated), PAGE_MAX):
                return 0, url, ""  # cut off: not the page
            return r.status, r.geturl(), body.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.geturl(), ""
    except (OSError, ValueError, http.client.HTTPException):
        return 0, url, ""


def find_browser():
    """A screenshot tool that is already installed, or None. Installs nothing."""
    env = os.environ.get("ZAO_AFTERMERGE_BROWSER")
    if env:
        return env
    roots = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"),
             os.path.expanduser("~/.cache/ms-playwright"),
             os.path.expanduser("~/Library/Caches/ms-playwright")]
    for root in roots:
        for name in ("chrome-headless-shell.exe", "chrome-headless-shell", "headless_shell"):
            hits = sorted(glob.glob(os.path.join(root, "chromium_headless_shell-*", "*", name)))
            if hits:
                return hits[-1]
    for path in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if os.path.isfile(path):
            return path
    return shutil.which("chromium") or shutil.which("google-chrome")


def browse(url, action, browser=None):
    """Run the installed headless browser once. Its stdout, or None if it did not run."""
    browser = browser or find_browser()
    if not browser:
        return None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        try:
            return subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars",
                                   f"--user-data-dir={profile}", "--window-size=390,844",
                                   "--virtual-time-budget=8000", action, url],
                                  capture_output=True, timeout=90).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None


def shoot(url, out):
    """Phone width picture of the top of the page. True if the file was written."""
    if os.path.exists(out):
        os.remove(out)
    ran = browse(url, f"--screenshot={os.path.abspath(out)}")
    return ran is not None and os.path.isfile(out) and os.path.getsize(out) > 0


def render(url):
    """The page's HTML after its scripts have run, or "" if it cannot be had."""
    return (browse(url, "--dump-dom") or b"").decode("utf-8", "replace")


def visible_text(page, inline=""):
    # A comment adds no space: React puts an empty one between fixed text and a value.
    page = re.sub(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", lambda m: " " if m.group(1) else "", page,
                  flags=re.S | re.I)
    # Formatting inside a word or before a full stop adds no space; any other tag does.
    page = re.sub(r"</?(?:b|i|u|em|strong|small|sup|sub|mark|abbr|code|span)\b[^>]*>", inline, page, flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def shows(proof, page):
    """Inline tags can sit inside a word or between two, so either reading counts."""
    return any(proof in visible_text(page, inline) for inline in ("", " "))


def epoch(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


class Runner:
    def __init__(self, home, sites, gh=run_gh, get=fetch, shot=shoot, now=time.time, sleep=time.sleep,
                 rendered=render):
        self.home, self.sites = home, sites
        self.gh, self.get, self.shot, self.now, self.sleep = gh, get, shot, now, sleep
        self.rendered = rendered
        os.makedirs(os.path.join(home, "cards"), exist_ok=True)
        os.makedirs(os.path.join(home, "pictures"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(home, "state.db"))
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS prs (repo TEXT, number INTEGER, state TEXT, data TEXT,"
            " card TEXT, alerted INTEGER DEFAULT 0, words TEXT, updated REAL, PRIMARY KEY (repo, number))")
        self.db.commit()

    def save(self, repo, number, state, **extra):
        cols = dict(extra, state=state, updated=self.now())
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO prs (repo, number) VALUES (?, ?)", (repo, number))
            self.db.execute(f"UPDATE prs SET {', '.join(k + '=?' for k in cols)} WHERE repo=? AND number=?",
                            (*cols.values(), repo, number))

    def rows(self, where="1", args=()):
        return self.db.execute(f"SELECT * FROM prs WHERE {where} ORDER BY repo, number", args).fetchall()

    # -- notice -------------------------------------------------------------

    def notice(self, repo, hours):
        """Save newly merged PRs of one approved, public repo."""
        seen = self.gh(["repo", "view", repo, "--json", "visibility,defaultBranchRef"])
        if seen["visibility"] != "PUBLIC":
            print(f"skipped, not public: {repo}")
            return
        default = (seen.get("defaultBranchRef") or {}).get("name")
        if not default:
            raise ReadError(f"{repo}: the default branch could not be read")
        since = datetime.datetime.fromtimestamp(self.now() - hours * 3600, datetime.timezone.utc)
        found = self.gh(["pr", "list", "-R", repo, "--state", "merged", "--limit", "100",
                         "--search", f"merged:>={since:%Y-%m-%dT%H:%M:%SZ}",
                         "--json", "number,title,body,mergedAt,mergeCommit,url,files,baseRefName"])
        if len(found) >= 100:
            raise ReadError(f"{repo}: 100 or more merges, the list may be cut short")
        for pr in found:
            if pr.get("baseRefName") != default:
                continue  # merged into a side branch: nothing went live
            old = self.rows("repo=? AND number=?", (repo, pr["number"]))
            if old and old[0]["state"] not in ("not_ready",):
                continue
            fields = zaalcheck.parse(pr.get("body"))
            found_problems = zaalcheck.problems(fields, repo, self.sites)
            data = {"title": pr["title"], "url": pr["url"], "merged": pr["mergedAt"],
                    "sha": (pr.get("mergeCommit") or {}).get("oid"), "fields": fields,
                    "problems": found_problems}
            if found_problems:
                state = "not_ready"
            elif (fields["sensitive"].lower() != "no"
                  or len(pr.get("files") or []) >= FILES_MAX  # the rest were not listed
                  or any(sensitive_path(f["path"]) for f in pr.get("files") or [])):
                state = "one_at_a_time"
            elif fields["visible"].lower() == "no":
                state = "nothing_to_see"
            else:
                state = "waiting"
            self.save(repo, pr["number"], state, data=json.dumps(data))

    # -- prove it is live ---------------------------------------------------

    def deployment(self, repo, sha):
        """success, failure, pending or none for the merge commit's Production build."""
        if not sha:
            return "none"
        deps = self.gh(["api", f"repos/{repo}/deployments?sha={sha}&environment=Production"])
        if not deps:
            return "none"
        states = self.gh(["api", f"repos/{repo}/deployments/{deps[0]['id']}/statuses"])
        state = states[0]["state"] if states else "pending"
        if state in ("failure", "error"):
            return "failure"
        # GitHub marks a build "inactive" once a newer one replaces it.
        return "success" if state in ("success", "inactive") else "pending"

    def live_commit(self, repo, page, sha):
        """True, False, or None when the site has no usable /version.json."""
        origin = "/".join(page.split("/")[:3])
        status, final, text = self.get(f"{origin}/version.json?at={int(self.now())}")
        if status != 200 or not zaalcheck.page_allowed(final, self.sites[repo]):
            return None
        found = re.search(r"\b[0-9a-f]{40}\b", text)
        if not found:
            return None
        live = found.group(0)
        if live == sha:
            return True
        return self.gh(["api", f"repos/{repo}/compare/{sha}...{live}"])["status"] in ("identical", "ahead")

    def check(self, repo, data):
        """(verdict, note). Verdict: live, broken or wait."""
        fields, sha = data["fields"], data["sha"]
        age = self.now() - epoch(data["merged"])
        deploy = self.deployment(repo, sha)
        if deploy == "failure":
            return "broken", "the production build failed"
        if deploy == "pending":
            return "wait", "still building"
        if deploy == "none" and age < DEPLOY_GRACE:
            return "wait", "no deployment record yet"
        page = fields["page"]
        status, final, text = self.get(page)
        if status >= 500:
            self.sleep(RETRY_5XX)
            status, final, text = self.get(page)
        if status == 0:
            return "wait", "the page could not be reached"
        if status in REFUSED:
            return "wait", f"the page refused the check (status {status})"
        if status == 404 and deploy == "none" and age < STUCK_AFTER:
            return "wait", "the page is not there yet"
        if status != 200 or not zaalcheck.page_allowed(final, self.sites[repo]):
            return "broken", f"the page does not load (status {status}, ended at {zaalcheck.clean(final)})"
        proven = self.live_commit(repo, page, sha)
        if proven is False:
            return "wait", "the real domain still serves an older commit"
        proof = " ".join(fields["proof text"].split())
        # Some text only exists once the page's scripts have run.
        if not shows(proof, text) and not shows(proof, self.rendered(page)):
            return "wait", "the proof text is not on the page"
        if proven is None:
            note = "live, commit not proven"
            if deploy == "none":
                note += " (no deployment record, the proof text is on the page)"
            return "live", note
        return "live", "live, commit matches"

    # -- cards --------------------------------------------------------------

    def picture(self, page, label):
        name = f"{hashlib.sha256(page.encode()).hexdigest()[:12]}-{label}.png"
        out = os.path.join(self.home, "pictures", name)
        return out if self.shot(page, out) else None

    def age(self, data):
        return self.now() - epoch(data["merged"])

    def baseline(self, page):
        """Path of the last picture taken of this page before this change."""
        return os.path.join(self.home, "pictures", hashlib.sha256(page.encode()).hexdigest()[:12] + "-last.png")

    def write_card(self, repo, items, kind):
        """One card per site and kind. items: [(number, data, note)]. Returns the .md path."""
        numbers = "-".join(str(n) for n, _, _ in items)
        name = f"{datetime.date.fromtimestamp(self.now())}-{repo.split('/')[1]}-{numbers}-{kind}"
        ok = kind == "look"
        head = {"look": "Go look", "broken": "BROKEN after merge", "stuck": "Still not live"}[kind]
        parts = []
        pictured = set()
        for number, data, note in items:
            f = data["fields"]
            lines = [f["after"] if ok else f"{head}: {zaalcheck.clean(data['title'])}", f["page"]]
            lines.append(f["user test"] if ok else note)
            if ok:
                lines += [f"Before: {f['before']}", f"Where: {f['exact spot']}"]
                if f["admin test"].lower() != "none":
                    lines.append(f"As admin: {f['admin test']}")
                lines.append(f"Status: {note}")
                if f["page"] not in pictured:
                    pictured.add(f["page"])
                    base = self.baseline(f["page"])
                    before = None
                    if os.path.isfile(base):
                        before = os.path.join(self.home, "pictures", f"{name}-{number}-before.png")
                        shutil.copyfile(base, before)
                    after = self.picture(f["page"], f"{name}-{number}-after")
                    if after:
                        shutil.copyfile(after, base)
                    lines.append(f"Before picture: {before or 'none'}")
                    lines.append(f"After picture (top of the page): {after or 'no picture'}")
            lines.append(f"PR: {data['url']}")
            parts.append("\n".join(lines))
        text = "\n\n".join(parts) + "\n"
        options = ["Like it", "Not right"] if ok else []
        qid = "am-" + hashlib.sha256(name.encode()).hexdigest()[:10]
        path = os.path.join(self.home, "cards", name + ".md")
        md = text + ("\n[Like it]  [Not right]  (or reply in words)\n" if ok else "")
        handoff = {"qid": qid, "text": "\n\n".join("\n".join(
            l for l in p.split("\n") if not l.startswith(("Before picture", "After picture")))
            for p in parts), "options": options}
        for target, content in ((path, md), (path[:-3] + ".json", json.dumps(handoff, indent=2))):
            with open(target + ".tmp", "w", encoding="utf-8") as fh:
                fh.write(content)
            os.replace(target + ".tmp", target)
        return path

    # -- run ----------------------------------------------------------------

    def run(self, hours=24, wait=900, every=20):
        errors = []
        for repo in sorted(self.sites):
            try:
                self.notice(repo, hours)
            except ReadError as e:
                errors.append(str(e))
        deadline = self.now() + wait
        notes = {}
        cards = []
        while True:
            results = {}
            for row in self.rows("state IN ('waiting', 'stuck')"):
                repo, number, data = row["repo"], row["number"], json.loads(row["data"])
                verdict, note = "wait", None
                if repo in self.sites:
                    try:
                        verdict, note = self.check(repo, data)
                    except ReadError as e:
                        errors.append(str(e))
                        note = "it could not be checked"
                    notes[(repo, number)] = note
                page = data["fields"]["page"]
                if verdict == "wait":
                    if self.age(data) >= GIVE_UP:
                        self.save(repo, number, "gave_up")
                    # Only these two say the page still shows the old version.
                    elif (note in ("still building", "the real domain still serves an older commit")
                          and not os.path.isfile(self.baseline(page))):
                        self.shot(page, self.baseline(page))
                    continue
                kind = "look" if verdict == "live" else "broken"
                results.setdefault((repo, kind), []).append((number, data, note))
            for (repo, kind), items in sorted(results.items()):
                path = self.write_card(repo, items, kind)
                cards.append(path)
                for number, _, _ in items:
                    self.save(repo, number, "card" if kind == "look" else "broken", card=path)
            young = any(r["repo"] in self.sites and self.age(json.loads(r["data"])) < STUCK_AFTER
                        for r in self.rows("state='waiting'"))
            if not young or self.now() >= deadline:
                break
            self.sleep(every)
        stuck = {}
        for row in self.rows("state='waiting'"):
            key = (row["repo"], row["number"])
            data = json.loads(row["data"])
            # Say "still not live" once, only after it has really had 15 minutes.
            # A look that never saw the site says nothing about it.
            unseen = notes.get(key, "").startswith(("it could not be checked", "the page could not be reached",
                                                    "the page refused"))
            if key in notes and self.age(data) >= STUCK_AFTER and not unseen:
                stuck.setdefault(row["repo"], []).append((row["number"], data, notes[key]))
        for repo, items in sorted(stuck.items()):
            path = self.write_card(repo, items, "stuck")
            cards.append(path)
            for number, _, _ in items:
                self.save(repo, number, "stuck", card=path, alerted=1)
        for path in cards:
            print(f"card: {path}")
        for state, label in (("waiting", "still waiting"), ("not_ready", "not ready, no card"),
                             ("one_at_a_time", "sensitive, check one at a time"),
                             ("nothing_to_see", "nothing to see"), ("gave_up", "given up, not looked at again")):
            found = [f"{r['repo']}#{r['number']}" for r in self.rows("state=?", (state,))]
            if found:
                print(f"{label}: {', '.join(found)}")
        print(f"ran: {len(cards)} card(s) written, {len(errors)} read error(s)")
        for e in errors:
            print(f"COULD NOT READ: {e}", file=sys.stderr)
        return 2 if errors else 0


def lock(home):
    """One run at a time. The lock goes away by itself if the run dies."""
    os.makedirs(home, exist_ok=True)
    db = sqlite3.connect(os.path.join(home, "lock.db"), timeout=0)
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        db.close()
        return None
    return db


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--home", default=os.path.expanduser("~/.zao/aftermerge"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--hours", type=float, default=24, help="how far back to look for merges")
    r.add_argument("--wait", type=int, default=900, help="seconds to wait for the live site")
    sub.add_parser("list")
    m = sub.add_parser("mark")
    m.add_argument("repo")
    m.add_argument("number", type=int)
    m.add_argument("answer", choices=["liked", "not-right", "dismiss"])
    m.add_argument("--words", help="his own words")
    a = ap.parse_args(argv)
    os.makedirs(a.home, exist_ok=True)
    runner = Runner(a.home, zaalcheck.load_sites())
    try:
        return dispatch(runner, a)
    finally:
        runner.db.close()


def dispatch(runner, a):
    """The command itself, on an open state file."""
    if a.cmd == "list":
        for row in runner.rows():
            print(f"{row['state']:15} {row['repo']}#{row['number']}  {row['card'] or ''}")
        return 0
    if a.cmd == "mark":
        if a.answer == "dismiss":
            if not runner.rows("repo=? AND number=?", (a.repo, a.number)):
                print("no such PR is recorded")
                return 1
            runner.save(a.repo, a.number, "dismissed", words=a.words)
            return 0
        if not runner.rows("repo=? AND number=? AND state IN ('card', 'liked', 'not_right')", (a.repo, a.number)):
            print("no card was written for that PR")
            return 1
        runner.save(a.repo, a.number, a.answer.replace("-", "_"), words=a.words)
        return 0
    held = lock(a.home)
    if held is None:
        print("another run holds the lock, nothing done")
        return 0
    try:
        return runner.run(a.hours, a.wait)
    finally:
        held.close()


if __name__ == "__main__":
    sys.exit(main())
