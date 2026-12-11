#!/usr/bin/env python3
"""Idle watchdog (ORD-2160): page Zaal when a machine claims nothing with rows waiting.

Rule (Zaal, 11 Dec 2026): for each agent (Desktop coordinator, Orca orchestrator),
if it has Open rows older than 30 minutes AND no claim activity in the last
60 minutes, send one page per machine per hour with: the machine, the count of
waiting rows, the oldest row, and the likely cause. Runs every 10 minutes, but
only between 05:00 and 22:00 America/New_York.

Claim activity = a Claimed at within 60 minutes, OR a row of that agent in
Claimed/Doing/Needs check/Done whose Last edited time is within 60 minutes.
The second test exists because Desktop rows were not given a Claimed at value
(ORD-2160 diagnosis, 11 Dec 2026).

This script only decides and prints. It sends nothing unless the environment
variable WATCHDOG_PAGE_CMD is set to a command that takes the message as its
last argument, so the Telegram hookup stays a separate, approved step.

Input: --fixture FILE (JSON list of rows), or the Notion API with a token read
from ~/.zao/notion-token (mode 600). Row fields used: order_id, order, agent,
status, urgent, created, last_edited, claimed_at (ISO times, UTC).

Exit codes: 0 ran (paged or nothing to page), 1 query failed, 2 token file
permissions, 3 no token. A run that could not read the board never pages and
never reports "nothing waiting": it exits non-zero.
"""

import argparse
import datetime as dt
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

DATA_SOURCE = "41f074f5-adac-813b-98fe-000b6b8e7180"
API_URL = "https://api.notion.com/v1/data_sources/" + DATA_SOURCE + "/query"
NOTION_VERSION = "2025-09-03"
MACHINES = {"Orca orchestrator": "Mac", "Desktop coordinator": "Desktop"}
OLD_ROW = dt.timedelta(minutes=30)
NO_CLAIM = dt.timedelta(minutes=60)
PAGE_EVERY = dt.timedelta(hours=1)
ACTIVE = {"Claimed", "Doing", "Needs check", "Done"}
TZ = ZoneInfo("America/New_York")
START_HOUR, END_HOUR = 5, 22


def parse_time(value):
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)


def in_hours(now):
    local = now.astimezone(TZ)
    return START_HOUR <= local.hour < END_HOUR


def has_claim_activity(rows, now):
    for row in rows:
        claimed = parse_time(row.get("claimed_at"))
        if claimed and now - claimed <= NO_CLAIM:
            return True
        edited = parse_time(row.get("last_edited"))
        if row.get("status") in ACTIVE and edited and now - edited <= NO_CLAIM:
            return True
    return False


def likely_cause(rows, waiting, now):
    if any(str(r.get("urgent")) in ("true", "True", "__YES__", "yes") for r in waiting):
        return "an Urgent row is waiting, so the urgent check is not claiming (stuck session, needs /login, or a waiting question)"
    if not any((parse_time(r.get("last_edited")) or now - NO_CLAIM * 2) >= now - NO_CLAIM for r in rows):
        return "no row of this agent was edited in 60 minutes, so the machine may be down or logged out"
    return "only non-Urgent rows are waiting, so the hourly full tick is not claiming (the urgent check only reads Urgent rows)"


def evaluate(rows, now, last_paged):
    """Return (pages, notes). pages is a list of dicts; nothing is sent here."""
    pages, notes = [], []
    if not in_hours(now):
        return pages, ["outside 05:00-22:00 America/New_York, no page"]
    for agent, machine in MACHINES.items():
        mine = [r for r in rows if r.get("agent") == agent]
        waiting = [r for r in mine
                   if r.get("status") == "Open"
                   and (parse_time(r.get("created")) or now) <= now - OLD_ROW]
        if not waiting:
            notes.append("{}: no Open row older than 30 min".format(machine))
            continue
        if has_claim_activity(mine, now):
            notes.append("{}: {} waiting but it claimed within 60 min".format(machine, len(waiting)))
            continue
        previous = parse_time(last_paged.get(machine))
        if previous and now - previous < PAGE_EVERY:
            notes.append("{}: {} waiting, already paged at {}".format(machine, len(waiting), last_paged[machine]))
            continue
        waiting.sort(key=lambda r: parse_time(r.get("created")) or now)
        oldest = waiting[0]
        age_min = int((now - (parse_time(oldest.get("created")) or now)).total_seconds() // 60)
        message = "IDLE {}: {} Open row(s) waiting, none claimed in 60 min. Oldest {} ({}, {} min). Likely cause: {}.".format(
            machine, len(waiting), oldest.get("order_id", "?"), oldest.get("order", ""), age_min,
            likely_cause(mine, waiting, now))
        pages.append({"machine": machine, "message": message})
    return pages, notes


def read_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("rows", data) if isinstance(data, dict) else data


def flatten(page):
    props = page.get("properties", {})

    def text(name):
        value = props.get(name, {})
        for key in ("title", "rich_text"):
            if key in value:
                return "".join(p.get("plain_text", "") for p in value[key])
        for key in ("status", "select"):
            if isinstance(value.get(key), dict):
                return value[key].get("name", "")
        return ""

    uid = props.get("Order ID", {}).get("unique_id") or {}
    claimed = (props.get("Claimed at", {}).get("date") or {}).get("start")
    return {
        "order_id": "{}-{}".format(uid.get("prefix") or "ORD", uid.get("number", "")) if uid else "",
        "order": text("Order"),
        "agent": text("Agent"),
        "status": text("Status"),
        "urgent": "true" if props.get("Urgent", {}).get("checkbox") else "false",
        "created": props.get("Created", {}).get("created_time") or page.get("created_time"),
        "last_edited": page.get("last_edited_time"),
        "claimed_at": claimed,
    }


def query_notion(token):
    """Every row of the two agents that is Open, or edited in the last 2 hours."""
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat(timespec="seconds")
    filt = {"and": [
        {"or": [{"property": "Agent", "select": {"equals": a}} for a in MACHINES]},
        {"or": [
            {"property": "Status", "status": {"equals": "Open"}},
            {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": cutoff}},
        ]},
    ]}
    rows, cursor = [], None
    while True:
        body = {"page_size": 100, "filter": filt}
        if cursor:
            body["start_cursor"] = cursor
        request = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": "Bearer " + token,
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        rows.extend(flatten(p) for p in data.get("results", []))
        cursor = data.get("next_cursor")
        if not data.get("has_more") or not cursor:
            return rows


def token_from(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise PermissionError("token file permissions must be 600 or stricter")
    return path.read_text(encoding="utf-8").strip()


def load_state(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def save_state(path, state):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".watchdog-", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
        handle.write("\n")
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture")
    parser.add_argument("--now", help="ISO time, for tests")
    parser.add_argument("--state", default=str(Path.home() / ".zao" / "idle-watchdog-state.json"))
    parser.add_argument("--dry-run", action="store_true", help="print only; never send or write state")
    args = parser.parse_args(argv)
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if args.fixture:
        rows = read_fixture(args.fixture)
    else:
        try:
            token = token_from(Path.home() / ".zao" / "notion-token")
        except PermissionError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if token is None:
            print("no token file", file=sys.stderr)
            return 3
        try:
            rows = query_notion(token)
        except Exception as exc:
            print("Notion query failed: " + type(exc).__name__, file=sys.stderr)
            return 1
    state_path = Path(args.state)
    state = load_state(state_path)
    pages, notes = evaluate(rows, now, state)
    for note in notes:
        print("note: " + note)
    command = os.environ.get("WATCHDOG_PAGE_CMD")
    for page in pages:
        print("PAGE " + page["message"])
        if args.dry_run or not command:
            continue
        subprocess.run(shlex.split(command) + [page["message"]], check=True)
        state[page["machine"]] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
        save_state(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
