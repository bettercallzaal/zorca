#!/usr/bin/env python3
r"""Poll Agent orders and ring configured local coordinators.

Desktop setup
    Zaal adds %USERPROFILE%\.zao\private\notion-precheck.env himself.
    It can contain a bare value or a NOTION_TOKEN assignment.
    Make python, claude and orca available on the scheduled user's PATH.
    Run install-doorbell-desktop.cmd to preview the task, then use --apply
    to register it. Keep Orca running with the coordinator pane connected.
    Set DOORBELL_PANE_MATCH if the worktree is named other than zorca-desktop.
    The task and ring helper append to ~/.zao/logs/doorbell-desktop.log.
"""

import argparse
import datetime as dt
import hashlib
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
STALE_WINDOW = dt.timedelta(hours=2)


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


def candidate(page, now, selected_machine=None):
    agent = prop_value(page, "Agent")
    machine = MACHINES.get(agent)
    if not machine or (selected_machine and machine != selected_machine):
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
    is_stale = status in ("Claimed", "Doing") and edited and edited < now - STALE_WINDOW
    if not (is_open_recent or is_answer_recent or is_stale):
        return None
    title = rich_text(prop_value(page, "Order")) or rich_text(prop_value(page, "Name")) or page.get("title", "")
    order_id = prop_value(page, "Order ID") or page.get("id", "")
    return {
        "id": page.get("id", ""), "machine": machine, "order_id": str(order_id), "title": title,
        "kind": "answer" if is_answer_recent else "new" if is_open_recent else "stale",
    }


def read_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data if isinstance(data, list) else data.get("results", [])


def query_notion(token, now, machine=None):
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
            {"and": [
                {"or": [
                    {"property": "Status", "status": {"equals": "Claimed"}},
                    {"property": "Status", "status": {"equals": "Doing"}},
                ]},
                {"timestamp": "last_edited_time", "last_edited_time": {
                    "before": (now - STALE_WINDOW).isoformat(),
                }},
            ]},
        ]
    }
    if machine:
        agent = next(agent for agent, target in MACHINES.items() if target == machine)
        for branch in filt["or"]:
            branch["and"].append({"property": "Agent", "select": {"equals": agent}})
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
    if os.name != "nt" and stat.S_IMODE(info.st_mode) & 0o077:
        raise PermissionError("token file permissions must be 600 or stricter")
    contents = path.read_text(encoding="utf-8-sig").strip()
    for line in contents.splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key.strip() == "NOTION_TOKEN":
            value = value.strip()
            if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
                value = value[1:-1]
            return value or None
    if "=" not in contents and len(contents.splitlines()) == 1:
        return contents or None
    return None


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
    if not configured:
        return None
    if os.name != "nt":
        return shlex.split(configured)
    # Preserve backslashes in Windows paths while grouping quoted arguments.
    lexer = shlex.shlex(configured, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    return list(lexer)


def event_updates(item, page, now, events, known):
    page_id = item["id"]
    if item["kind"] == "stale":
        key = page_id + ":stale"
        previous = parse_time(events.get(key))
        return None if previous and now - previous < STALE_WINDOW else {key: now.isoformat()}
    if item["machine"] == "Mac":
        return None if page_id in known else {}

    # A page-level edit is also the fallback timestamp for answers. Track the
    # answer content so unrelated edits do not masquerade as new answers.
    answer = rich_text(prop_value(page, "Zaal's answer")).strip()
    answer_time = answer_edited_at(page)
    updates = {}
    if item["kind"] == "answer":
        key = page_id + ":answer"
        fingerprint = hashlib.sha256((str(answer_time) + "\n" + answer).encode()).hexdigest()
        if events.get(key) != fingerprint:
            updates[key] = fingerprint

    if prop_value(page, "Status") == "Open":
        key = page_id + ":new"
        version = page.get("last_edited_time") or page.get("created_time") or ""
        edited = parse_time(version)
        if item["kind"] == "new" or (edited and now - WINDOW <= edited <= now):
            if events.get(key) != version:
                if not updates:
                    item["kind"] = "new"
                updates[key] = version
    return updates or None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--fixture")
    parser.add_argument("--once", action="store_true", help="run one poll; this is the default")
    parser.add_argument("--machine", choices=sorted(MACHINES.values()))
    parser.add_argument("--json-candidates", action="store_true", help="pass candidate JSON to the Desktop command")
    args = parser.parse_args(argv)
    machine = args.machine or os.environ.get("DOORBELL_MACHINE") or None
    if machine and machine not in MACHINES.values():
        parser.error("DOORBELL_MACHINE must be Mac or Desktop")
    home = Path.home()
    now = utcnow()
    if args.fixture:
        pages = read_fixture(args.fixture)
    else:
        try:
            override = os.environ.get("DOORBELL_TOKEN_FILE")
            token_path = Path(override).expanduser() if override else home / ".zao" / "notion-token"
            token = token_from(token_path)
        except PermissionError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if token is None:
            print("no token file")
            return 3
        try:
            pages = query_notion(token, now, machine)
        except Exception as exc:
            print("Notion query failed: " + type(exc).__name__, file=sys.stderr)
            return 1
    candidates = [(item, page) for page in pages if (item := candidate(page, now, machine))]
    if not candidates:
        return 0
    state_path = home / ".zao" / "doorbell-state.json"
    state = load_state(state_path)
    known = set(state["pages"])
    last_ring = state["last_ring"]
    events = state.setdefault("events", {})
    eligible = []
    for item, page in candidates:
        previous = parse_time(last_ring.get(item["machine"]))
        if previous and now - previous < RATE_LIMIT:
            continue
        updates = event_updates(item, page, now, events, known)
        if updates is not None:
            eligible.append((item, updates))
    if args.dry_run:
        for item, _ in eligible:
            print("{} {} {} {}".format(now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                                       item["machine"], item["order_id"], item["title"]))
        return 0
    new_pages = []
    new_rings = dict(last_ring)
    rung = False
    failed = False
    for item, updates in eligible:
        try:
            command = command_for(item["machine"])
            if not command:
                print("desktop ring not configured")
                continue
            line = "New row: {}. Run it now.".format(item["title"])
            options = {}
            if item["machine"] == "Desktop" and args.json_candidates:
                options = {"input": json.dumps(item), "text": True}
            subprocess.run(command + [line], check=True, **options)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            detail = f"exit {exc.returncode}" if isinstance(exc, subprocess.CalledProcessError) else type(exc).__name__
            print(f"Ring failed for {item['order_id']}: {detail}", file=sys.stderr)
            failed = True
            continue
        if item["kind"] == "stale":
            updates[item["id"] + ":stale"] = utcnow().isoformat()
        else:
            new_pages.append(item["id"])
        events.update(updates)
        rung = True
        new_rings[item["machine"]] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
        print("{} {} {} {}".format(now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                                   item["machine"], item["order_id"], item["title"]))
    if rung:
        state["pages"] = list(known.union(new_pages))
        state["last_ring"] = new_rings
        save_state(state_path, state)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
