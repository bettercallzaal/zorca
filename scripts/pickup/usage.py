#!/usr/bin/env python3
"""Writes usage.json for the pickup gate from what is already on this PC (ORD-2234).

Source: the small records the status line already writes, one file a session, in
~/.zao/usage (override with --dir or ZAO_USAGE_DIR). They need no key and no
sign-in file, and this script opens nothing else. Only two fields are read from
each: `at` (when it was written) and `seven_day` (the weekly percent). The
session id and folder in those files are never copied out.

The highest weekly percent among records written in the last hour is used, with
that record's own time as read_at. No record in the last hour means no usage.json.

The percent must be a whole number from 0 to 100. Anything else, such as 0.42 or
12.5, is taken as some other unit and that record is passed over. A record that
stored a fraction as exactly 0 or 1 cannot be told from a real 0 or 1 percent.

By hand instead:  --hand hand.json  holding {"read_at": "2026-01-01T12:00:00Z",
"week_pct": 12}. A hand number older than one hour is refused, the same limit the
gate applies.

    python -B usage.py --out usage.json
    python -B usage.py --out usage.json --hand hand.json

Exit codes: 0 usage.json written, 2 refused (nothing written).
"""
import argparse
import datetime as dt
import json
import os
import sys

from gate import ISO, MAX_AGE_S, fresh, is_pct, read_json, write_json


def from_records(folder, now):
    """(week_pct, read_at) from the newest hour of status line records, or None."""
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
    except OSError:
        return None
    best = None
    for name in names:
        path = os.path.join(folder, name)
        try:
            if now.timestamp() - os.path.getmtime(path) > MAX_AGE_S["usage"]:
                continue
        except OSError:
            continue
        rec = read_json(path) or {}
        at, pct = rec.get("at"), rec.get("seven_day")
        if not isinstance(at, (int, float)) or isinstance(at, bool) or not is_pct(pct):
            continue
        if not -1 < now.timestamp() - at <= MAX_AGE_S["usage"]:  # now has no fraction of a second
            continue
        if best is None or (pct, -at) > (best[0], -best[1]):
            best = (pct, at)
    if best is None:
        return None
    return best[0], dt.datetime.fromtimestamp(int(best[1]), dt.timezone.utc).strftime(ISO)


def from_hand(path, now):
    hand = read_json(path) or {}
    if not is_pct(hand.get("week_pct")) or not fresh(hand.get("read_at"), now, "usage"):
        return None
    return hand["week_pct"], hand["read_at"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--dir", default=os.environ.get("ZAO_USAGE_DIR") or os.path.join(os.path.expanduser("~"), ".zao", "usage"))
    ap.add_argument("--hand", help="a dated hand-written number, used instead of the records")
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    try:
        got = from_hand(args.hand, now) if args.hand else from_records(args.dir, now)
        source = "hand" if args.hand else "records"
        if got is None:
            print(json.dumps({"result": "refused", "why": "no %s number from the last hour" % source,
                              "at": now.strftime(ISO)}))
            return 2
        write_json(args.out, {"read_at": got[1], "week_pct": got[0], "source": source})
    except Exception as err:
        print(json.dumps({"result": "refused", "why": type(err).__name__, "at": now.strftime(ISO)}))
        return 2
    print(json.dumps({"result": "written", "week_pct": got[0], "read_at": got[1], "source": source}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
