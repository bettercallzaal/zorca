#!/usr/bin/env python3
"""Canonical 40-char verdict parser, zao-merge --dry-run parser, and PR body helpers.

Shared across ready-merge tools (zao-merge-go, tier1-auto-merge, tailscale-dashboard)
so every gate agrees on what constitutes a valid pinned 40-char verdict and what
zao-merge --dry-run accepted or refused.
"""
import re

# A verdict line is found loosely and read strictly (ORD-2492). "head <sha>: NOT **CLEAN**" is a verdict,
# and it is not CLEAN: it comes back UNREADABLE, so an older CLEAN never stands behind it.
_SEAT_FIND_RE = re.compile(
    r"^\s*Seat evaluator (?:re-)?verdict\b[^\n]*?\bhead\s+([0-9a-f]{7,40})\b", re.IGNORECASE)
_SEAT_LINE_RE = re.compile(
    r"^\s*Seat evaluator (?:re-)?verdict(?: \d+(?: of \d+)?(?: today)?)?(?: \([^\n]*\))?(?:,| at) "
    r"head\s+([0-9a-f]{7,40})\s*:\s*\**\s*(?:(CLEAN)\b\**\.?(?=\s|$)(?![^\n]*\*\*NEEDS_WORK)|(NEEDS_WORK)\b)",
    re.IGNORECASE,
)
_VERDICT_FIND_RE = re.compile(r"^\s*VERDICT:[^\n]*?\b([0-9a-f]{7,40})\b", re.IGNORECASE)
_VERDICT_LINE_RE = re.compile(
    r"^\s*VERDICT:\s*(CLEAN|NEEDS_WORK)\s+at\s+([0-9a-fA-F]{7,40})\b",
    re.IGNORECASE,
)
_SHORT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,39}$")
_FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_ALLOW_SHRINK_RE = re.compile(r"--allow-shrink\s+([^\s]+)")
_KNOWN_RED_RE = re.compile(r"--known-red-ok\s+([^\s]+)")
_SUPERSEDES_RE = re.compile(
    r"\b(?:supersedes|replaces)\s+#(\d+)(?:\s*(?:,|and|&)\s*#(\d+))*",
    re.IGNORECASE,
)
_HASH_NUM_RE = re.compile(r"#(\d+)")


def parse_verdict_line(body):
    """Parse line 1 of a PR comment for a canonical verdict.

    Returns (verdict_word, sha_str) or (None, None). The word is UNREADABLE when the line is a
    verdict that names a head but says neither CLEAN nor NEEDS_WORK in a known form.
    Ignores 'Mac second-opinion verdict' advisory lines (not a merge gate) and
    body-only mentions below line 1.
    """
    if not body:
        return None, None
    first = ""
    for ln in str(body).splitlines():
        if ln.strip():
            first = ln.strip()
            break
    if not first:
        return None, None
    if first.lower().startswith("mac second-opinion verdict"):
        return None, None

    m = _SEAT_LINE_RE.match(first)
    if m:
        # zao-merge needs bold. An unbolded CLEAN re-verdict must not stand in front of an older NEEDS_WORK.
        if m.group(2) and "re-verdict" in first.lower() and f"**{m.group(2)}**" not in first:
            return None, None
        return (m.group(2) or m.group(3)).upper(), m.group(1).lower()
    m = _VERDICT_LINE_RE.match(first)
    if m:
        return m.group(1).upper(), m.group(2).lower()
    m = _SEAT_FIND_RE.match(first) or _VERDICT_FIND_RE.match(first)
    if m:
        return "UNREADABLE", m.group(1).lower()
    return None, None


def classify_pr_verdict(comments, current_head):
    """Return (status, pinned_40, matched_sha) for a PR's comments against current_head.

    - status in {'CLEAN', 'NEEDS_WORK', 'SHORT_SHA_CLEAN', 'SHORT_SHA_NEEDS_WORK',
                 'UNREADABLE', 'STALE_GRADE', 'UNGRADED'}
    - pinned_40 is True ONLY when the newest canonical verdict matches the exact
      40-character current_head on line 1.
    """
    head = (current_head or "").strip().lower()
    head_valid = bool(_FULL_SHA_RE.match(head))

    newest = None
    for c in comments or []:
        body = c.get("body") if isinstance(c, dict) else str(c)
        v, sha = parse_verdict_line(body)
        if v and sha:
            newest = (v, sha)

    if newest is None:
        return "UNGRADED", False, None

    v, sha = newest
    if not head_valid:
        return "STALE_GRADE", False, sha
    if v == "UNREADABLE" and head.startswith(sha):
        return "UNREADABLE", False, sha

    if _FULL_SHA_RE.match(sha):
        if sha == head:
            return v, True, sha
        return "STALE_GRADE", False, sha

    if _SHORT_SHA_RE.match(sha) and head.startswith(sha):
        return f"SHORT_SHA_{v}", False, sha

    return "STALE_GRADE", False, sha


def parse_dry_run_output(returncode, stdout, stderr=""):
    """Interpret `zao-merge ... --dry-run` output into a structured preflight result."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    if "ALREADY MERGED" in combined:
        return {
            "status": "ALREADY_MERGED",
            "flags": [],
            "reason": "PR is already merged",
        }
    if returncode == 0 and "DRY RUN: every pre-merge gate passed" in combined:
        return {
            "status": "PASS",
            "flags": [],
            "reason": "every pre-merge gate passed",
        }

    flags = []
    for m in _ALLOW_SHRINK_RE.finditer(combined):
        flag = f"--allow-shrink {m.group(1)}"
        if flag not in flags:
            flags.append(flag)
    for m in _KNOWN_RED_RE.finditer(combined):
        flag = f"--known-red-ok {m.group(1)}"
        if flag not in flags:
            flags.append(flag)
    # Also detect Vercel or named failing check when head-green reports failure
    if not any(f.startswith("--known-red-ok") for f in flags):
        m_red = re.search(r"head-green\s+FAIL[^\n]*?:\s*([^\n]+)", combined, re.IGNORECASE)
        if m_red and "vercel" in m_red.group(1).lower():
            flags.append("--known-red-ok Vercel")

    reason = ""
    for ln in combined.splitlines():
        s = ln.strip()
        if s.startswith("REFUSED:"):
            reason = s
            break
    if not reason:
        for ln in combined.splitlines():
            s = ln.strip()
            if s:
                reason = s
    if flags:
        return {
            "status": "NEEDS_FLAGS",
            "flags": flags,
            "reason": reason or "requires explicit human flag",
        }
    return {
        "status": "REFUSED",
        "flags": [],
        "reason": reason or f"zao-merge dry-run failed (exit {returncode})",
    }


def extract_superseded_prs(body):
    """Extract sorted unique PR numbers named after 'Supersedes #N' or 'Replaces #N'."""
    nums = set()
    for m in _SUPERSEDES_RE.finditer(body or ""):
        for h in _HASH_NUM_RE.findall(m.group(0)):
            nums.add(int(h))
    return sorted(nums)
