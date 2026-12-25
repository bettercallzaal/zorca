#!/usr/bin/env python3
"""The checker for the pickup gate, with no AI in it (ORD-2569).

Run it before every gate check. It judges facts, never the model's own report.
It writes OFF (with the reason) when a fact is bad, and a fresh sign.json when
all is well. It never deletes anything and never turns the loop back on.

Turns the loop off when:
  - a wake names an order that already woke and has not become urgent since
    (woke for nothing; this memory is the checker's own, not the gate's).
    One case is in order: the launcher listed the order's last wake as refused
    before any start (refused.json), and no start came before the new wake
  - a wake or a run names an order that is not on the approved list
  - two runs in a row have no receipt written before their deadline
  - the approved list, the wake or the run file cannot be read
  - gate.lock is older than ten minutes: a gate was killed and left it
  - launch.lock is older than fifteen minutes: a launcher was killed and left it
    (a launcher may wait on two Orca calls of five minutes each, so its limit is longer)

Low usage headroom, low disk and a stale checker do not switch off. The gate
refuses to start on each of them by itself.

Exit codes: 0 signed, 2 off.
"""
import argparse
import datetime as dt
import json
import os
import sys

from gate import ISO, ORDER_ID, is_new, parse, read_approved, read_json, refused_before_start, write_json

MAX_FAILS = 2
MAX_LOCK_S = 600
MAX_LAUNCH_LOCK_S = 900  # launch.py may wait 300 s on worker-list and 300 s on worker-start


def switch_off(state_dir, why, now):
    path = os.path.join(state_dir, "OFF")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("%s %s\n" % (now.strftime(ISO), why))
    write_json(os.path.join(state_dir, "sign.json"), {"at": now.strftime(ISO), "ok": False, "why": why})
    return why


def on_time(path, receipt, deadline):
    """The receipt says it was written by the deadline, and so does the file itself."""
    try:
        written = dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc)
        return parse(receipt["at"]) <= deadline and written <= deadline
    except (OSError, KeyError, TypeError, ValueError):
        return False


def check(approved_path, state_dir, now):
    """Returns the reason the loop is off, or None after signing."""
    if os.path.exists(os.path.join(state_dir, "OFF")):
        return "already off"
    approved = read_approved(approved_path)
    if approved is None:
        return switch_off(state_dir, "approved list unreadable", now)

    # Never removed here: a person looks first.
    for name, limit in (("gate.lock", MAX_LOCK_S), ("launch.lock", MAX_LAUNCH_LOCK_S)):
        try:
            lock_age = now.timestamp() - os.path.getmtime(os.path.join(state_dir, name))
        except FileNotFoundError:
            lock_age = 0
        if lock_age > limit:
            return switch_off(state_dir, "%s left by a killed run" % name, now)

    wake_path = os.path.join(state_dir, "wake.json")
    judged_path = os.path.join(state_dir, "judged.json")
    wake = read_json(wake_path)
    # Each wake is judged once: a finished order may leave the approved list later.
    if os.path.exists(wake_path) and not (wake and wake == read_json(judged_path)):
        order, urgent = (wake or {}).get("order"), (wake or {}).get("urgent")
        if not isinstance(order, str) or not isinstance(urgent, bool):
            return switch_off(state_dir, "wake record unreadable", now)
        if order not in approved:
            return switch_off(state_dir, "wrong order: not on the approved list", now)
        woken_path = os.path.join(state_dir, "woken.json")
        woken = read_json(woken_path)
        if woken is None:
            if os.path.exists(woken_path):
                return switch_off(state_dir, "woken list unreadable", now)
            woken = {}
        # The checker's own record of when each order last woke. Unreadable means no time on record.
        at_path = os.path.join(state_dir, "woken_at.json")
        woken_at = read_json(at_path) or {}
        if not is_new(order, urgent, woken) and not refused_before_start(
                state_dir, order, woken_at.get(order), wake.get("at")):
            return switch_off(state_dir, "woke with nothing new", now)
        woken[order] = urgent
        woken_at[order] = wake.get("at")
        write_json(woken_path, woken)
        write_json(at_path, woken_at)
        write_json(judged_path, wake)

    run_path = os.path.join(state_dir, "run.json")
    if os.path.exists(run_path):
        run = read_json(run_path) or {}
        order, run_id = run.get("order"), str(run.get("run_id", ""))
        try:
            deadline = parse(run.get("deadline"))
        except (TypeError, ValueError):
            return switch_off(state_dir, "run record unreadable", now)
        if not isinstance(order, str) or order not in approved or not ORDER_ID.fullmatch(order) or not run_id.isalnum():
            return switch_off(state_dir, "wrong order: run is not for an approved order", now)
        receipt_path = os.path.join(state_dir, "receipt-%s-%s.json" % (order, run_id))
        receipt = read_json(receipt_path)
        done = (bool(receipt) and receipt.get("order") == order and receipt.get("run_id") == run.get("run_id")
                and on_time(receipt_path, receipt, deadline))
        if done or now > deadline:
            fails_path = os.path.join(state_dir, "fails.json")
            before = (read_json(fails_path) or {}).get("in_a_row", 0)
            fails = 0 if done else (before if isinstance(before, int) else 0) + 1
            write_json(fails_path, {"in_a_row": fails})
            # Kept, not deleted: the next run writes its own run.json.
            os.replace(run_path, os.path.join(state_dir, "run-%s-%s.json" % (order, run_id)))
            if fails >= MAX_FAILS:
                return switch_off(state_dir, "%d runs in a row left no receipt" % fails, now)

    write_json(os.path.join(state_dir, "sign.json"), {"at": now.strftime(ISO), "ok": True})
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--approved", required=True)
    ap.add_argument("--state", required=True)
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    try:
        why = check(args.approved, args.state, now)
    except Exception as err:  # no fresh sign is written, and the exit is the off code
        why = "checker error: %s" % type(err).__name__
    print(json.dumps({"at": now.strftime(ISO), "off": why}))
    return 2 if why else 0


if __name__ == "__main__":
    sys.exit(main())
