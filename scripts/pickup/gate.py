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
  gate.json  every order that has already woken, and when, so none wakes twice
             unless the launcher refused that wake before any start.
  wake.json  the last wake, for watch.py to judge.
  refused.json  read only. launch.py lists each wake it turned down before a start.
  started.json  read only. launch.py lists every order it started, or might have.
  shadow.jsonl  one line per check.
  gate.lock   held while one gate runs. A second gate exits 2.
"""
import argparse
import datetime as dt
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
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, sort_keys=True)
    os.replace(tmp, path)


def is_pct(value):
    """A whole percent from 0 to 100. A fraction such as 0.42 is some other unit, so it is refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return float(value).is_integer() and 0 <= value <= 100


def read_approved(path):
    """The set of approved order numbers, or None when the list is unreadable."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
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


def is_new(order_id, urgent, woke):
    """What counts as a change: an order that never woke, or one that has since become urgent.

    Editing an order's text, or reopening one that already woke, is not a change.
    """
    return order_id not in woke or (urgent and not woke[order_id])


def refused_before_start(state_dir, order, last_wake, woke_again_at=None):
    """True when the launcher turned down this order's last wake before any start.

    launch.py lists each wake it refused in refused.json, and every order it started, or
    might have started, in started.json. An order on the started list never wakes again.
    watch.py gives the time of the new wake: a start made at or after that wake is in order.
    Anything unreadable counts as not refused, so the order stays quiet until a person looks.
    """
    refused = (read_json(os.path.join(state_dir, "refused.json")) or {}).get("orders")
    if not isinstance(last_wake, str) or not isinstance(refused, dict):
        return False
    if not isinstance(refused.get(order), list) or last_wake not in refused[order]:
        return False
    path = os.path.join(state_dir, "started.json")
    started = read_json(path)
    if started is None:
        return not os.path.exists(path)
    orders = started.get("orders")
    if not isinstance(orders, dict):
        return False
    if order not in orders:
        return True
    try:
        return woke_again_at is not None and parse(orders[order]["at"]) >= parse(woke_again_at)
    except (KeyError, TypeError, ValueError):
        return False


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
    if not is_pct(pct) or not fresh(usage.get("read_at"), now, "usage"):
        out.append("usage-unreadable")
    elif pct >= USAGE_STOP_PCT:
        out.append("usage-limit")
    if free_gb is None or free_gb < MIN_FREE_GB:
        out.append("disk-low")
    if os.path.exists(os.path.join(state_dir, "run.json")):
        out.append("run-in-flight")
    return out


def decide(snapshot_path, approved_path, usage_path, state_dir, free_gb, now):
    """Returns (exit_code, record). One gate at a time, and the log line is written before any state.

    A lock left by a killed run keeps every later run at exit 2 until someone removes gate.lock.
    """
    lock = os.path.join(state_dir, "gate.lock")
    try:
        open(lock, "x").close()
    except FileExistsError:
        return ERROR, {"result": "error", "why": "another gate holds gate.lock", "at": now.strftime(ISO)}
    try:
        code, record, saves = judge(snapshot_path, approved_path, usage_path, state_dir, free_gb, now)
        record["at"] = now.strftime(ISO)
        with open(os.path.join(state_dir, "shadow.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        # After the log: if the line cannot be written, the order is not marked as woken.
        for path, data in saves:
            write_json(path, data)
        return code, record
    finally:
        os.remove(lock)


def judge(snapshot_path, approved_path, usage_path, state_dir, free_gb, now):
    """Returns (exit_code, record, state files to write)."""
    if os.path.exists(os.path.join(state_dir, "OFF")):
        return ERROR, {"result": "off"}, []
    snap = read_json(snapshot_path)
    if not snap or not fresh(snap.get("read_at"), now, "snapshot"):
        return ERROR, {"result": "error", "why": "snapshot unreadable or stale"}, []
    # A broken read must not look like a quiet one.
    orders = snap.get("orders")
    if "switch" not in snap or not isinstance(orders, list) or not all(
            isinstance(o, dict) and isinstance(o.get("id"), str) and ORDER_ID.fullmatch(o["id"]) for o in orders):
        return ERROR, {"result": "error", "why": "snapshot rows malformed"}, []
    if snap.get("switch") != "on":
        return SKIP, {"result": "skip", "why": "switch not on"}, []
    approved = read_approved(approved_path)
    if approved is None:
        return ERROR, {"result": "error", "why": "approved list unreadable"}, []
    try:
        ready = eligible(snap["orders"], approved)
        # finding 6: Notion's text "__NO__" is true in Python, so only a real true or false is read.
        if not all(isinstance(o["urgent"], bool) for o in ready):
            raise TypeError("urgent")
        state_path = os.path.join(state_dir, "gate.json")
        state = read_json(state_path)
        if state is None and os.path.exists(state_path):
            return ERROR, {"result": "error", "why": "gate state unreadable"}, []
        woke = (state or {}).get("woke", {})
        woke_at = (state or {}).get("woke_at", {})
        if not isinstance(woke, dict) or not isinstance(woke_at, dict):
            return ERROR, {"result": "error", "why": "gate state unreadable"}, []
        new = [o for o in ready if is_new(o["id"], o["urgent"], woke)
               or refused_before_start(state_dir, o["id"], woke_at.get(o["id"]))]
        chosen = pick(new) if new else None
        urgent = any(o["urgent"] for o in new if o["id"] == chosen)
    except (KeyError, TypeError):
        return ERROR, {"result": "error", "why": "snapshot rows malformed"}, []
    if chosen is None:
        return SKIP, {"result": "skip", "why": "nothing new" if ready else "no eligible order"}, []
    blocked = blockers(state_dir, usage_path, free_gb, now)
    if blocked:
        # Nothing is saved, so the order is picked up once the block clears.
        return SKIP, {"result": "blocked", "would_pick": chosen, "blocked_by": blocked}, []
    woke[chosen] = urgent
    woke_at[chosen] = now.strftime(ISO)
    wake = {"at": now.strftime(ISO), "order": chosen, "urgent": urgent}
    return WAKE, {"result": "would-start", "order": chosen}, [
        (os.path.join(state_dir, "wake.json"), wake), (state_path, {"woke": woke, "woke_at": woke_at})]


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
    try:
        code, record = decide(args.snapshot, args.approved, args.usage, args.state, free_gb_of(args.disk), now)
        line = json.dumps(record, sort_keys=True)
    except Exception as err:  # exit 1 means skip, so a crash must not end there
        print(json.dumps({"result": "error", "why": type(err).__name__, "at": now.strftime(ISO)}))
        return ERROR
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
