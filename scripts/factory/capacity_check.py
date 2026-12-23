#!/usr/bin/env python3
"""Subscription capacity entries for the Factory feed (ORD-2466).

Every capacity number the Factory shows must say both how much is USED and how
much is REMAINING. A bare "7%" is refused, because on Dec 18 one figure was read
the wrong way round: the Codex pane says "7% left" while the Claude status bar
says "week 6%" meaning 6% used.

An entry, inside zao-factory-telemetry/0 under "capacity":

  {"subscription": "codex", "window": "seven_day",
   "used_pct": 93, "remaining_pct": 7,
   "resets_at": "2026-12-22T16:10:00Z",
   "source": "codex pane status line", "observedAt": "2026-12-18T15:35:00Z",
   "state": "measured"}

state is "measured" or "UNCHECKED". An UNCHECKED entry carries no percentages.

Run as a script on a JSON file holding a list of entries (or an object with a
"capacity" list) to validate it and print one line per subscription.
No network, no dependencies.

This is a shape helper only. Privacy screening of values (paths, secrets,
emails, IPs and the rest) is enforced by the feed contract checker
(ORD-2465 contract.py, and Factory Mode's reader), not here.
"""
import datetime
import json
import re
import sys

STATES = ("measured", "UNCHECKED")
WINDOWS = ("five_hour", "seven_day", "monthly", "other")
REQUIRED = ("subscription", "window", "source", "observedAt", "state")
OPTIONAL = ("used_pct", "remaining_pct", "resets_at")
# Same logical-name rule as the agreed contract (ORD-2465 contract.py).
LOGICAL = re.compile(r"^[a-z][a-z0-9-]{0,47}$")

# Raw readings a collector may see. Each pattern names what its number means.
_RAW = [
    (re.compile(r"(?<![\d.-])(\d{1,3})\s*%\s*(left|remaining)\b", re.I), "remaining"),
    (re.compile(r"(?<![\d.-])(\d{1,3})\s*%\s*used\b", re.I), "used"),
    # zao-statusline prints Claude's rate_limits.*.used_percentage as "week N%".
    (re.compile(r"^\s*(?:week|5h)\s+(\d{1,3})\s*%", re.I), "used"),
]


def from_raw(text):
    """Turn a raw reading into (used_pct, remaining_pct).

    Raises ValueError when the text does not say whether its number is used or
    remaining, so an ambiguous figure never reaches the page.
    """
    for pattern, meaning in _RAW:
        m = pattern.search(text or "")
        if m:
            n = int(m.group(1))
            if not 0 <= n <= 100:
                raise ValueError(f"percentage out of range in {text!r}")
            return (n, 100 - n) if meaning == "used" else (100 - n, n)
    raise ValueError(f"ambiguous capacity reading, say used or remaining: {text!r}")


def _iso(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO-8601 UTC string")
    try:
        datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not ISO-8601: {value!r}") from exc
    if "T" not in value:
        # Same rule as the contract: a date alone is not a time.
        raise ValueError(f"{field} is not ISO-8601: {value!r}")


def validate(entry):
    """Return the list of problems with one entry (empty means valid)."""
    problems = []
    if not isinstance(entry, dict):
        return ["entry is not an object"]
    for key in REQUIRED:
        if entry.get(key) in (None, ""):
            problems.append(f"missing {key}")
    for key in entry:
        if key not in REQUIRED and key not in OPTIONAL:
            problems.append(f"field not allowed: {key}")
    sub = entry.get("subscription")
    if sub not in (None, "") and not (isinstance(sub, str) and LOGICAL.fullmatch(sub)):
        problems.append("subscription must be a logical name")
    src = entry.get("source")
    if src not in (None, "") and not (isinstance(src, str) and len(src) <= 120):
        problems.append("source must be 1 to 120 characters")
    state = entry.get("state")
    if state is not None and state not in STATES:
        problems.append(f"state must be one of {STATES}")
    if entry.get("window") is not None and entry["window"] not in WINDOWS:
        problems.append(f"window must be one of {WINDOWS}")
    for key in ("observedAt", "resets_at"):
        if entry.get(key) is not None:
            try:
                _iso(entry[key], key)
            except ValueError as exc:
                problems.append(str(exc))
    used, left = entry.get("used_pct"), entry.get("remaining_pct")
    if state == "UNCHECKED":
        if used is not None or left is not None:
            problems.append("UNCHECKED entry must not carry percentages")
    elif state == "measured":
        if used is None or left is None:
            problems.append("measured entry needs both used_pct and remaining_pct")
        else:
            bad = False
            for name, v in (("used_pct", used), ("remaining_pct", left)):
                if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
                    problems.append(f"{name} must be a whole number 0 to 100")
                    bad = True
            if not bad and used + left != 100:
                problems.append("used_pct plus remaining_pct must be 100")
    return problems


def label(entry):
    """The words the page shows. Never a bare number."""
    if entry.get("state") != "measured":
        return f"{entry.get('subscription')}: UNCHECKED"
    text = f"{entry['subscription']}: {entry['used_pct']}% used, {entry['remaining_pct']}% remaining"
    if entry.get("resets_at"):
        text += f", resets {entry['resets_at']}"
    return text + f" (read {entry['observedAt']}, {entry['source']})"


def main(argv):
    if len(argv) != 2:
        print("usage: capacity_check.py <file.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    entries = data.get("capacity") if isinstance(data, dict) else data
    if not isinstance(entries, list) or not entries:
        print("FAIL file: needs a non-empty capacity list")
        return 1
    bad = 0
    for entry in entries:
        problems = validate(entry)
        if problems:
            bad += 1
            print(f"FAIL {entry.get('subscription') if isinstance(entry, dict) else entry}: {'; '.join(problems)}")
        else:
            print(f"PASS {label(entry)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
