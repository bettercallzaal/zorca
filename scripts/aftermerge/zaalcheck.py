#!/usr/bin/env python3
"""Read and check the "Zaal check" block in a PR body.

    zaalcheck.py --body-file body.md --repo owner/name
    zaalcheck.py --pr 12 --repo owner/name

Exit 0 ready, 1 not ready, 2 could not read. The block is plain text written by
whoever opened the PR: it is read, never run.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlsplit

SITES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites.json")

ALWAYS = ("visible", "sensitive", "order")
VISIBLE_ONLY = ("page", "preview path", "before", "after", "exact spot",
                "spot selector", "proof text", "user test", "admin test")
SENSITIVE = ("no", "sign-in", "money", "private data", "live database")
MAX_WORDS = 11  # "under 12 words"
# These lines go into the card, and the card text goes on to other tools.
CARD_TEXT = ("before", "after", "exact spot", "user test", "admin test")
SHELL_CHARS = "\"'`$\\"
# Chat apps turn a bare "site.com/path" into a link too, so a word, a dot and two
# or more letters counts. That also refuses a file name such as page.tsx.
ADDRESS = re.compile(
    r"[a-z][a-z0-9+.-]*://\S*|\bwww\.\S+|//[\w\[]\S*"
    r"|(?:[\w.+-]+@)?\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b(?:[/:?#]\S*)?", re.I)


def clean(text):
    """Text that did not come from the block: addresses and shell characters removed."""
    text = ADDRESS.sub("(link removed)", text or "")
    return "".join(c for c in text if c not in SHELL_CHARS)


def load_sites(path=SITES_FILE):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse(body):
    """The block's lines as {key: value}, or None if there is no block."""
    fields = None
    text = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    for line in text.splitlines():
        line = line.strip()
        if fields is None:
            if re.match(r"#{1,6}\s*zaal check$", line, re.I):
                fields = {}
            continue
        if line.startswith("#"):
            break
        m = re.match(r"([A-Za-z][A-Za-z ]*?)\s*:\s*(.*)$", line)
        if m:
            fields.setdefault(m.group(1).lower(), m.group(2).strip())
    return fields


def page_allowed(url, hosts):
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return False
    return (u.scheme == "https" and u.hostname in hosts and not u.username
            and port is None and not re.search(r"\s", url))


def problems(fields, repo=None, sites=None):
    """Every reason the block is not ready. Empty list means ready."""
    if fields is None:
        return ['no "## Zaal check" block']
    out = []
    visible = fields.get("visible", "").lower()
    keys = ALWAYS + (VISIBLE_ONLY if visible == "yes" else ())
    out += [f"missing or empty: {k}" for k in keys if not fields.get(k)]
    if visible and visible not in ("yes", "no"):
        out.append("visible must be yes or no")
    sensitive = fields.get("sensitive", "").lower()
    if sensitive and sensitive not in SENSITIVE:
        out.append("sensitive must be one of: " + ", ".join(SENSITIVE))
    if fields.get("order") and not re.fullmatch(r"ORD-\d+", fields["order"]):
        out.append("order must look like ORD-1234")
    if visible == "yes":
        for k in ("before", "after"):
            if len(fields.get(k, "").split()) > MAX_WORDS:
                out.append(f"{k} must be under 12 words")
        for k in CARD_TEXT:
            value = fields.get(k, "")
            if ADDRESS.search(value) or any(c in SHELL_CHARS for c in value):
                out.append(f"{k} must not have a web address, quotes, backticks, $ or \\")
        page = fields.get("page")
        if page and any(c in SHELL_CHARS for c in page):
            out.append("page must not have quotes, backticks, $ or \\")
        if page:
            sites = load_sites() if sites is None else sites
            if repo:
                hosts = sites.get(repo, [])
            else:
                hosts = [h for hs in sites.values() for h in hs]
            if not page_allowed(page, hosts):
                out.append("page must be an https link on an approved site (scripts/aftermerge/sites.json)")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--body-file", help="file with the PR text, - for stdin")
    src.add_argument("--pr", type=int)
    # Without the repo any approved site would pass here and be refused after the merge.
    ap.add_argument("--repo", required=True, help="owner/name")
    a = ap.parse_args(argv)
    try:
        if a.body_file == "-":
            body = sys.stdin.read()
        elif a.body_file:
            with open(a.body_file, encoding="utf-8") as f:
                body = f.read()
        else:
            p = subprocess.run(["gh", "pr", "view", str(a.pr), "-R", a.repo, "--json", "body"],
                               capture_output=True, encoding="utf-8", timeout=60)
            if p.returncode != 0:
                print(f"could not read the PR: {p.stderr.strip()}")
                return 2
            body = json.loads(p.stdout)["body"]
        found = problems(parse(body), a.repo)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"could not check: {e}")
        return 2
    if found:
        print("NOT READY")
        for p in found:
            print(f"- {p}")
        return 1
    print("READY")
    return 0


if __name__ == "__main__":
    sys.exit(main())
