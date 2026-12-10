#!/usr/bin/env python3
"""Poll Agent orders and ring configured local coordinators."""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile
import urllib.request

DATA_SOURCE = "41f074f5-adac-813b-98fe-000b6b8e7180"
API_URL = "https://api.notion.com/v1/data_sources/" + DATA_SOURCE + "/query"
NOTION_VERSION = "2025-09-03"
MACHINES = {"Orca orchestrator": "Mac", "Desktop coordinator": "Desktop"}
WINDOW = dt.timedelta(minutes=10)
RATE_LIMIT = dt.timedelta(minutes=5)


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def parse_time(value):
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def rich_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(part.get("plain_text", part.get("text", {}).get("content", "")) for part in value)
    if isinstance(value, dict):
        if "title" in value:
            return rich_text(value["title"])
        if "rich_text" in value:
            return rich_text(value["rich_text"])
        if "plain_text" in value:
            return str(value["plain_text"])
    return ""


def properties(page):
    return page.get("properties", page)


def prop(page, name):
    return properties(page).get(name, {})


def prop_value(page, name):
    value = prop(page, name)
    if not isinstance(value, dict):
        return value
    for key in ("status", "select", "title", "rich_text", "unique_id", "number"):
        if key in value:
            item = value[key]
            if key in ("status", "select") and isinstance(item, dict):
                return item.get("name", "")
            if key == "unique_id" and isinstance(item, dict):
                return str(item.get("prefix", "") or "") + str(item.get("number", ""))
            if key in ("title", "rich_text"):
                return rich_text(item)
            return item
    return value.get("value", "")


def answer_edited_at(page):
    answer = prop(page, "Zaal's answer")
    if isinstance(answer, dict):
        value = answer.get("last_edited_time") or answer.get("last_edited_time_property")
        if value:
            return parse_time(value)
    # Fixtures and alternate query projections can expose the property's edit time directly.
    return parse_time(prop_value(page, "Zaal's answer edited time"))


def candidate(page, now):
    props = properties(page)
    agent = prop_value(page, "Agent")
    machine = MACHINES.get(agent)
    if not machine:
        return None
    status = prop_value(page, "Status")
    created = parse_time(prop_value(page, "Created")) or parse_time(page.get("created_time"))
    edited = parse_time(page.get("last_edited_time"))
    answer = rich_text(prop_value(page, "Zaal's answer"))
    answer_time = answer_edited_at(page)
    is_open_recent = status == "Open" and ((created and now - WINDOW <= created <= now) or
                                             (edited and now - WINDOW <= edited <= now))
    # Notion exposes page-level last_edited_time, not an edit timestamp for
    # ordinary rich_text properties. The query limits these to recently edited
    # pages; fixture projections may provide the property's own timestamp.
    answer_edited = answer_time or edited
    is_answer_recent = bool(answer.strip()) and answer_edited and now - WINDOW <= answer_edited <= now
    if not (is_open_recent or is_answer_recent):
        return None
    title = rich_text(prop_value(page, "Order")) or rich_text(prop_value(page, "Name")) or page.get("title", "")
    order_id = prop_value(page, "Order ID") or page.get("id", "")
    return {"id": page.get("id", ""), "machine": machine, "order_id": str(order_id), "title": title}


def read_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("results", data if isinstance(data, list) else [])


def query_notion(token, now):
    cutoff = (now - WINDOW).isoformat(timespec="seconds")
    filt = {
        "or": [
            {"and": [
                {"property": "Status", "status": {"equals": "Open"}},
                {"or": [
                    {"property": "Created", "date": {"on_or_after": cutoff}},
                    {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": cutoff}},
                ]},
            ]},
            {"and": [
                {"property": "Zaal's answer", "rich_text": {"is_not_empty": True}},
                {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": cutoff}},
            ]},
        ]
    }
    results = []
    cursor = None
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
            page = json.loads(response.read().decode("utf-8"))
        results.extend(page.get("results", []))
        if not page.get("has_more"):
            return results
        cursor = page.get("next_cursor")
        if not cursor:
            return results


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
        if not isinstance(data, dict):
            return {"pages": [], "last_ring": {}}
        data.setdefault("pages", [])
        data.setdefault("last_ring", {})
        return data
    except FileNotFoundError:
        return {"pages": [], "last_ring": {}}


def save_state(path, state):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".doorbell-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def command_for(machine):
    if machine == "Mac":
        return shlex.split(os.environ.get("DOORBELL_MAC_CMD", "~/bin/zao-notify.sh").replace("~", str(Path.home()), 1))
    configured = os.environ.get("DOORBELL_DESKTOP_CMD")
    return shlex.split(configured) if configured else None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--fixture")
    parser.add_argument("--once", action="store_true", help="run one poll; this is the default")
    args = parser.parse_args(argv)
    home = Path.home()
    now = utcnow()
    if args.fixture:
        pages = read_fixture(args.fixture)
    else:
        try:
            token = token_from(home / ".zao" / "notion-token")
        except PermissionError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if token is None:
            print("no token file")
            return 3
        try:
            pages = query_notion(token, now)
        except Exception as exc:
            print("Notion query failed: " + type(exc).__name__, file=sys.stderr)
            return 1
    candidates = [item for page in pages if (item := candidate(page, now))]
    if not candidates:
        return 0
    state_path = home / ".zao" / "doorbell-state.json"
    state = load_state(state_path)
    known = set(state["pages"])
    last_ring = state["last_ring"]
    eligible = []
    for item in candidates:
        if item["id"] in known:
            continue
        previous = parse_time(last_ring.get(item["machine"]))
        if previous and now - previous < RATE_LIMIT:
            continue
        eligible.append(item)
    if args.dry_run:
        for item in eligible:
            print("{} {} {} {}".format(now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                                       item["machine"], item["order_id"], item["title"]))
        return 0
    new_pages = []
    new_rings = dict(last_ring)
    for item in eligible:
        command = command_for(item["machine"])
        if command is None:
            if item["machine"] == "Desktop":
                print("desktop ring not configured")
            continue
        subprocess.run(command + ["New row: {}. Run it now.".format(item["title"])], check=True)
        new_pages.append(item["id"])
        new_rings[item["machine"]] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
        print("{} {} {} {}".format(now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                                   item["machine"], item["order_id"], item["title"]))
    if new_pages:
        state["pages"] = list(known.union(new_pages))
        state["last_ring"] = new_rings
        save_state(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
