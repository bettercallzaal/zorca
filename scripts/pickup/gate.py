#!/usr/bin/env python3
"""Orders pickup gate for the Desktop, SHADOW ONLY (ORD-2569).

It reads a snapshot of the orders and says whether a model would be woken, and
for which order. It has no code that starts anything: no subprocess, no network,
no model call. A later change that launches work needs its own review.

Exit codes: 0 would wake, 1 skip, 2 error or switched off.

Files in --state:
  OFF        present means off. Written by watch.py, or by hand. Never removed here.
  sign.json  watch.py's fresh sign. No fresh sign, no start.
  run.json   the run in flight, written by a launcher. None exists in shadow.
  gate.json  the fingerprint of the last wake.
  wake.json  the last wake, for watch.py to judge.
  shadow.jsonl  one line per check.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys

WAKE, SKIP, ERROR = 0, 1, 2
AGENT = "Desktop coordinator"
ISO = "%Y-%m-%dT%H:%M:%SZ"
ORDER_ID = re.compile(r"ORD-\d{1,6}", re.ASCII)
MAX_AGE_S = {"snapshot": 900, "sign": 600, "usage": 3600}
USAGE_STOP_PCT = 95
MIN_FREE_GB = 25


def parse(text):
    return dt.datetime.strptime(text, ISO).replace(tzinfo=dt.timezone.utc)


def fresh(text, now, kind):
    """True when the time is readable, not in the future and not too old."""
    try:
        age = (now - parse(text)).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 <= age <= MAX_AGE_S[kind]


def read_json(path):
    """A dict, or None when the file is missing, unreadable or not an object."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, sort_keys=True)
    os.replace(tmp, path)


def read_approved(path):
    """The set of approved order numbers, or None when the list is unreadable."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = [line.split("#", 1)[0].strip() for line in fh]
    except (OSError, ValueError):
        return None
    lines = [line for line in lines if line]
    if not all(ORDER_ID.fullmatch(line) for line in lines):
        return None
    return set(lines)


def eligible(orders, approved):
    """Approved, Open, assigned to this machine's coordinator."""
    return [o for o in orders
            if o["id"] in approved and o["status"] == "Open" and o["agent"] == AGENT
            and o.get("machine") in (None, "", "Desktop")]


def fingerprint(orders):
    """What counts as a change: which orders are eligible, and their urgency."""
    key = sorted((o["id"], bool(o["urgent"])) for o in orders)
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]


def pick(orders):
    """Urgent first, then newest created, as scripts/open-rows.sql orders them."""
    return max(orders, key=lambda o: (bool(o["urgent"]), o["created"], o["id"]))["id"]


def blockers(state_dir, usage_path, free_gb, now):
    out = []
    sign = read_json(os.path.join(state_dir, "sign.json"))
    if not sign or sign.get("ok") is not True or not fresh(sign.get("at"), now, "sign"):
        out.append("no-fresh-sign")
    usage = read_json(usage_path) or {}
    pct = usage.get("week_pct")
    if not isinstance(pct, (int, float)) or isinstance(pct, bool) or not fresh(usage.get("read_at"), now, "usage"):
        out.append("usage-unreadable")
    elif pct >= USAGE_STOP_PCT:
        out.append("usage-limit")
    if free_gb is None or free_gb < MIN_FREE_GB:
        out.append("disk-low")
    if os.path.exists(os.path.join(state_dir, "run.json")):
        out.append("run-in-flight")
    return out


def decide(snapshot_path, approved_path, usage_path, state_dir, free_gb, now):
    """Returns (exit_code, record). Writes state only when it would wake."""
    if os.path.exists(os.path.join(state_dir, "OFF")):
        return ERROR, {"result": "off"}
    snap = read_json(snapshot_path)
    if not snap or not fresh(snap.get("read_at"), now, "snapshot"):
        return ERROR, {"result": "error", "why": "snapshot unreadable or stale"}
    if snap.get("switch") != "on":
        return SKIP, {"result": "skip", "why": "switch not on"}
    approved = read_approved(approved_path)
    if approved is None:
        return ERROR, {"result": "error", "why": "approved list unreadable"}
    try:
        ready = eligible(snap["orders"], approved)
        print_now = fingerprint(ready)
        chosen = pick(ready) if ready else None
    except (KeyError, TypeError):
        return ERROR, {"result": "error", "why": "snapshot rows malformed"}
    state_path = os.path.join(state_dir, "gate.json")
    state = read_json(state_path)
    if state is None and os.path.exists(state_path):
        return ERROR, {"result": "error", "why": "gate state unreadable"}
    last = (state or {}).get("fingerprint")
    if print_now == last:
        return SKIP, {"result": "skip", "why": "nothing new", "fingerprint": print_now}
    if not ready:
        write_json(state_path, {"fingerprint": print_now})
        return SKIP, {"result": "skip", "why": "no eligible order", "fingerprint": print_now}
    blocked = blockers(state_dir, usage_path, free_gb, now)
    if blocked:
        # The fingerprint is not saved, so the order is picked up once the block clears.
        return SKIP, {"result": "blocked", "would_pick": chosen, "blocked_by": blocked}
    write_json(os.path.join(state_dir, "wake.json"),
               {"at": now.strftime(ISO), "order": chosen, "fingerprint": print_now, "previous": last})
    write_json(state_path, {"fingerprint": print_now})
    return WAKE, {"result": "would-start", "order": chosen, "fingerprint": print_now}


def free_gb_of(path):
    try:
        return shutil.disk_usage(path).free / 1024 ** 3
    except OSError:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("snapshot", "approved", "usage", "state"):
        ap.add_argument("--" + name, required=True)
    ap.add_argument("--disk", default="C:\\", help="drive whose free space is checked")
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    code, record = decide(args.snapshot, args.approved, args.usage, args.state, free_gb_of(args.disk), now)
    record["at"] = now.strftime(ISO)
    line = json.dumps(record, sort_keys=True)
    with open(os.path.join(args.state, "shadow.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
