#!/usr/bin/env python3
"""The merge freeze, in one place, for every ready-merge tool (ORD-2492).

Merges are FROZEN unless ~/.zao/merge-freeze.txt says otherwise. The first line that is
not blank and not a comment must read:

    OFF YYYY-MM-DD <who lifted it and why>

A missing file, an unreadable file, an empty file or any other wording means FROZEN, so a
lost file never opens the gate. Only Zaal lifts the freeze; no tool here writes this file.

It covers zm, zao-merge-all, zao-merge-go and tier1-auto-merge. It cannot cover a direct
`zao-merge` line (that tool lives in zaal-dotfiles) or a click on the GitHub page.
"""
import os
import re

FREEZE_FILE = os.path.expanduser("~/.zao/merge-freeze.txt")
_OFF = re.compile(r"^OFF (\d{4}-\d{2}-\d{2}) (\S.*)$")


def read_text(path):
    """A small text file however Windows saved it: Notepad adds a BOM and PowerShell 5 writes UTF-16."""
    with open(path, "rb") as f:
        raw = f.read()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def freeze_state(path=None):
    """(frozen, why). Fails closed."""
    path = path or FREEZE_FILE
    try:
        lines = [ln.strip() for ln in read_text(path).splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    except FileNotFoundError:
        return True, "merge freeze is on (no lift recorded in %s)" % path
    except (OSError, UnicodeDecodeError) as e:
        return True, "merge freeze is on (cannot read %s: %s)" % (path, e)
    m = _OFF.match(lines[0]) if lines else None
    if not m:
        return True, "merge freeze is on (%s)" % (lines[0][:80] if lines else "%s is empty" % path)
    return False, "merge freeze lifted %s: %s" % (m.group(1), m.group(2)[:80])
