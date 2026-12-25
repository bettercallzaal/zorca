#!/usr/bin/env python3
"""The reader for the pickup gate: a saved Notion SQL result in, snap.json out (ORD-2234).

This PC has no Notion token and this script never asks for one. The hourly check
is a Claude session with the Notion connector. It runs the two queries printed by
--print-query, saves each raw result to a file, and this script checks those
files. It has no network, no model call and starts nothing.

    python -B reader.py --print-query --approved approved.txt
    python -B reader.py --rows rows.json --count count.json --approved approved.txt \
        --switch-file SWITCH --out snap.json

Only the approved orders are read, so the list stays short. Titles and row text
are never asked for, and nothing but ids and the listed fields is written or
printed.

The row's last edited time is read too. launch.py refuses an order whose row
was edited after the approved list was last saved.

It writes nothing and exits 2 on: a missing column, a bad or old read time, an
unknown status, a duplicate id, a row that is not on the approved list, or a list
cut short (the row count must equal the COUNT query, and has_more must be false).

Exit codes: 0 snap.json written, 2 refused.
"""
import argparse
import datetime as dt
import json
import re
import sys

from gate import ISO, MAX_AGE_S, parse, read_approved, read_json, write_json

TABLE = "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
STATUSES = {"Open", "Claimed", "Doing", "Needs check", "Done", "Blocked", "Archived"}
COLUMNS = ("Order ID", "Status", "Agent", "Machine", "Urgent", "Created", "Last edited time", "url", "read_at")
URL = re.compile(r"https://app\.notion\.com/p/[0-9a-f]{32}", re.ASCII)
CREATED = re.compile(r"(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:\.\d+)?Z", re.ASCII)
URGENT = {"__YES__": True, "__NO__": False, None: False}
MAX_APPROVED = 50
MAX_GAP_S = 120   # between the rows read and the count read
MAX_AHEAD_S = 60  # Notion's clock may run a little ahead of this PC
READ_AT = "strftime('%Y-%m-%dT%H:%M:%SZ','now') AS read_at"


class Refused(Exception):
    pass


def numbers(approved):
    return sorted(int(a.split("-")[1]) for a in approved)


def queries(approved):
    """The two tool arguments for the Notion session. The read time comes from the query itself."""
    nums = numbers(approved)
    marks = ", ".join("?" for _ in nums)
    where = 'FROM "%s" WHERE "Order ID" IN (%s)' % (TABLE, marks)
    rows = ('SELECT "Order ID", "Status", "Agent", "Machine", "Urgent", "Created", "Last edited time", url, %s %s '
            'ORDER BY "Order ID"' % (READ_AT, where))
    count = "SELECT COUNT(*) AS n, %s %s" % (READ_AT, where)
    return [{"save_as": name, "data": {"mode": "sql", "data_source_urls": [TABLE], "query": q, "params": nums}}
            for name, q in (("rows.json", rows), ("count.json", count))]


def results(path, what):
    raw = read_json(path)
    if raw is None or not isinstance(raw.get("results"), list):
        raise Refused("%s unreadable" % what)
    if raw.get("has_more") is not False:
        raise Refused("%s cut short: has_more is not false" % what)
    return raw["results"]


def read_time(text, what):
    try:
        return parse(text)
    except (TypeError, ValueError):
        raise Refused("%s read time unreadable" % what)


def build(rows_path, count_path, approved_path, switch_path, now):
    """Returns the snapshot, or raises Refused with a reason that holds no row text."""
    approved = read_approved(approved_path)
    if approved is None:
        raise Refused("approved list unreadable")
    if not approved or len(approved) > MAX_APPROVED:
        raise Refused("approved list empty or over %d" % MAX_APPROVED)
    rows = results(rows_path, "rows")
    count = results(count_path, "count")
    if len(count) != 1 or not isinstance(count[0], dict) or set(count[0]) != {"n", "read_at"}:
        raise Refused("count result malformed")
    n = count[0]["n"]
    if not isinstance(n, int) or isinstance(n, bool):
        raise Refused("count is not a whole number")
    if n != len(rows):
        raise Refused("list cut short: %d rows, count says %d" % (len(rows), n))
    times = [read_time(count[0]["read_at"], "count")]
    orders, seen = [], set()
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise Refused("row %d is not an object" % i)
        missing = [c for c in COLUMNS if c not in r]
        if missing:
            raise Refused("row %d: missing column %s" % (i, missing[0]))
        num = r["Order ID"]
        if not isinstance(num, int) or isinstance(num, bool) or num < 1:
            raise Refused("row %d: bad order number" % i)
        oid = "ORD-%d" % num
        if oid in seen:
            raise Refused("duplicate id %s" % oid)
        seen.add(oid)
        if oid not in approved:
            raise Refused("%s is not on the approved list" % oid)
        if r["Status"] not in STATUSES:
            raise Refused("%s: unknown status" % oid)
        if r["Urgent"] not in URGENT:
            raise Refused("%s: urgent unreadable" % oid)
        if not all(r[c] is None or isinstance(r[c], str) for c in ("Agent", "Machine")):
            raise Refused("%s: agent or machine unreadable" % oid)
        made = CREATED.fullmatch(r["Created"]) if isinstance(r["Created"], str) else None
        if not made:
            raise Refused("%s: created time unreadable" % oid)
        edited = CREATED.fullmatch(r["Last edited time"]) if isinstance(r["Last edited time"], str) else None
        if not edited:
            raise Refused("%s: last edited time unreadable" % oid)
        if not isinstance(r["url"], str) or not URL.fullmatch(r["url"]):
            raise Refused("%s: link unreadable" % oid)
        times.append(read_time(r["read_at"], oid))
        orders.append({"id": oid, "status": r["Status"], "agent": r["Agent"] or "", "machine": r["Machine"] or "",
                       "urgent": URGENT[r["Urgent"]], "created": "%sT%sZ" % made.groups(), "edited": "%sT%sZ" % edited.groups(),
                       "url": r["url"]})
    first, last = min(times), max(times)
    if (last - first).total_seconds() > MAX_GAP_S:
        raise Refused("rows and count were read more than %d s apart" % MAX_GAP_S)
    if (last - now).total_seconds() > MAX_AHEAD_S:
        raise Refused("read time is in the future")
    if (now - first).total_seconds() > MAX_AGE_S["snapshot"]:
        raise Refused("read time is too old")
    try:
        with open(switch_path, encoding="utf-8-sig") as fh:
            switch = "on" if fh.read().strip() == "on" else "off"
    except (OSError, ValueError):
        switch = "off"
    return {"read_at": min(first, now).strftime(ISO), "switch": switch, "orders": orders}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--approved", required=True)
    ap.add_argument("--print-query", action="store_true", help="print the two queries to run and stop")
    for name in ("rows", "count", "switch-file", "out"):
        ap.add_argument("--" + name)
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    try:
        if args.print_query:
            approved = read_approved(args.approved)
            if not approved or len(approved) > MAX_APPROVED:
                raise Refused("approved list unreadable, empty or over %d" % MAX_APPROVED)
            print(json.dumps(queries(approved), indent=1))
            return 0
        if not (args.rows and args.count and args.switch_file and args.out):
            raise Refused("--rows, --count, --switch-file and --out are all needed")
        snap = build(args.rows, args.count, args.approved, args.switch_file, now)
        write_json(args.out, snap)
    except Refused as err:
        print(json.dumps({"result": "refused", "why": str(err), "at": now.strftime(ISO)}))
        return 2
    except Exception as err:  # the reason is the error's kind, never its text
        print(json.dumps({"result": "refused", "why": type(err).__name__, "at": now.strftime(ISO)}))
        return 2
    print(json.dumps({"result": "written", "orders": len(snap["orders"]), "switch": snap["switch"],
                      "read_at": snap["read_at"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
