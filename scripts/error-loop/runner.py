#!/usr/bin/env python3
"""The hourly test loop for errors (ORD-2234): tests in, pass or fail out. No model, no network.

This PC has no Notion token and this script never asks for one. The hourly check
is a Claude session with the Notion connector. It runs the fixed read-only queries
that `queries` prints, saves each raw answer to a file, runs `run`, and writes back
the lines printed under the WRITE BACK heading, exactly as printed. All counting
and judging happens here.

    python -B runner.py queries
    python -B runner.py run --answers ANSWERS_DIR --state STATE_DIR
    python -B runner.py run --answers ANSWERS_DIR --state STATE_DIR --first-run
    python -B runner.py watchdog --state STATE_DIR
    python -B runner.py status --state STATE_DIR

Each test ends as PASS, FAIL or NOT READ, with the time and the number. A missing,
old, cut short or odd answer is NOT READ and never a pass. An error at level 5 or
higher with no test shows as FAILING: no test.

The rules, in step() and run() below:
  - a fail prints one note for the order that owns the error: at most one note
    per order per day, and none for a test marked number_only
  - still failing 24 hours later is told to Zaal once. A run prints at most one
    ZAAL line, and that line lists every test still failing
  - solved needs passes 24 hours apart with no fail between and a pass read in
    most of the hours between
  - a fail after a pass reopens it and the note is due again
  - the made-up test (CANARY) must fail every hour. If it passes or cannot be read,
    a test cannot be read, or the last result is more than 2 hours old, that run is
    a failed read and is written to the history. Zaal is told "the loop is down"
    only when the same cause is seen on two runs in a row, once for that outage,
    and at most twice in 24 hours. The rest stays in the history
  - a history line that cannot be read, or that names a kind, test or verdict this
    script does not know, prints no SOLVED on that run, starts every pass clock
    again and is told to Zaal once
  - "can be marked Enforced" is printed for an error row only when every test that
    lists that row is solved and was read as a pass on that same run. Beside a
    NOT READ on the same row it is never printed
  - the message to the lead holds only what changed since the run before. With no
    change and no ZAAL line the run says to send none
  - with no history the run needs --first-run; without it the run cannot run
  - on the first day no "no test" line is written back; the rows are only listed

STATE_DIR holds history.jsonl, one line per test per run. It is the only state:
every rule is worked out by reading it from the top. It must be outside any git
repo. A run holds STATE_DIR/run.lock, so two runs cannot overlap. Test 4 reads
live Orca on this machine with two read-only list commands.

Printed lines hold ids, numbers and times. No order title and no row text is
printed or written to the history.

Exit codes: run 0 ran, 2 could not run. watchdog 0 fine, 2 the loop is down.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ISO = "%Y-%m-%dT%H:%M:%SZ"
READ_AT = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
MAX_AGE_S = 900        # an answer older than this is NOT READ
MAX_AHEAD_S = 60       # Notion's clock may run a little ahead of this PC
MAX_FILE_AGE_S = 1200  # by the answer file's own time
STILL_FAILING_S = 24 * 3600
SOLVED_GAP_S = 24 * 3600
DAY_S = 24 * 3600      # one order note per order in this long; no "no test" writes this long after the first run
DOWN_S = 2 * 3600
DOWN_IN_A_ROW = 2      # Zaal is told "the loop is down" when a cause is seen on this many runs in a row
DOWN_TOLD_A_DAY = 2    # and at most this many times in 24 hours; the rest is only written to the history
KINDS = ("run", "no_test_told", "order_note", "damage_told", "down")  # the history lines that are not a test result
LOCK_STALE_S = 1800    # a lock file older than this was left by a run that died
NO_TEST_WRITES = 5     # at most this many "no test" notes are written back in one run
HEX32 = re.compile(r"[0-9a-f]{32}", re.ASCII)
ORDER = re.compile(r"ORD-(\d{1,6})", re.ASCII)
WORD = re.compile(r"[A-Z_ ]{3,30}", re.ASCII)
NUMBERED = re.compile(r"\(\w{1,4}\)\s")
FRONT_MARK = re.compile(r"^[^\w(\[]+")
WORKER_TAB = re.compile(r"worker-task_[0-9a-f]+", re.ASCII)  # the name Orca gives its own worker tabs
DATED_NAME = re.compile(
    r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b")
MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec"
PASS, FAIL, NOT_READ = "PASS", "FAIL", "NOT READ"


class CannotRun(Exception):
    pass


class NotRead(Exception):
    """The answer is missing, old, cut short or odd. The reason holds no row text."""


# ---------- small helpers ----------

def parse(text):
    return dt.datetime.strptime(text, ISO).replace(tzinfo=dt.timezone.utc)


def stamp(when):
    return when.strftime(ISO)


def read_json(path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


# ---------- the tests file ----------

def load_tests(path):
    try:
        spec = read_json(path)
        tests = spec["tests"]
        ids = [t["id"] for t in tests]
        assert len(set(ids)) == len(ids), "duplicate test id"
        for t in tests:
            assert re.fullmatch(r"[A-Z][A-Z0-9]{1,11}", t["id"]), "bad test id"
            assert t["kind"] in ("sql", "search", "orca"), "unknown kind"
            assert ORDER.fullmatch(t["owner_order"]), "bad owner order"
            assert all(HEX32.fullmatch(r) for r in t["error_rows"]), "bad error row"
            assert isinstance(t["pass_when"]["max"], int) and t["question"]
            if t["kind"] == "sql":
                assert t.get("hit") or (t.get("rows") and t.get("where")), "no query"
                for col in t.get("columns", []):
                    assert re.fullmatch(r"[a-z_]{1,20}", col["as"]), "bad column name"
                    assert col.get("sql") or (col.get("stamp") in ("et", "iso") and
                                              re.fullmatch(r"[a-z_]{1,20}", col["of"])), "bad column"
            assert all(WORD.fullmatch(w) for w in t.get("fail_words", [])), "bad fail word"
        assert sum(1 for t in tests if t.get("recurring_test")) == 1, "exactly one recurring test"
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as err:
        raise CannotRun("tests file unreadable: %s" % (str(err) or type(err).__name__))
    return spec


def wrap(name, hit, limit):
    """One query, one answer: a count line that is always there, then up to `limit` rows."""
    return ("WITH hit AS (%s) "
            "SELECT '%s' AS test, 'count' AS kind, (SELECT COUNT(*) FROM hit) AS n, NULL AS id, NULL AS agent, %s AS read_at "
            "UNION ALL "
            "SELECT '%s', 'row', NULL, id, agent, %s FROM (SELECT id, agent FROM hit ORDER BY id DESC LIMIT %d)"
            % (hit, name, READ_AT, name, READ_AT, limit))


def fill(text, spec, test=None):
    text = text.replace("{orders}", spec["orders_table"]).replace("{errors}", spec["errors_table"])
    if test and "{fail_words}" in text:
        parts = ["instr(upper(line), '%s') > 0" % w for w in test["fail_words"]]
        text = text.replace("{fail_words}", "(" + " OR ".join(parts) + ")")
    return text


def et_to_utc_hours(now):
    """Hours to add to a US Eastern clock time to get UTC: 4 in summer time, 5 in winter."""
    def sunday(month, nth, hour):
        first = dt.datetime(now.year, month, 1, hour, tzinfo=dt.timezone.utc)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    return 4 if sunday(3, 2, 7) <= now < sunday(11, 1, 6) else 5


def stamp_levels(inner, stamps, now):
    """Wrap a SELECT so each stamp column holds the UTC time its text column carries, or NULL.

    et:  the first time written like "11:14 AM ET Thu Dec 24" or "11:05 ET Sun Dec 13".
         It has no year: this year, or last year when that would be in the future.
         The 8 characters before " ET " are read from the text with 8 spaces put in
         front, so a time that is the very first thing in the text is read too.
    iso: the first time written like 2026-12-24T12:08:00Z, 2026-12-24 12:08 or 2026-12-24.
    """
    et = [(c["of"], c["as"]) for c in stamps if c["stamp"] == "et"]
    iso = [(c["of"], c["as"]) for c in stamps if c["stamp"] == "iso"]
    off = "'+%d hours'" % et_to_utc_hours(now)
    digit = "BETWEEN '0' AND '9'"
    levels = [
        ["instr({of}, ' ET ') AS {n}_q"],
        ["CASE WHEN {n}_q > 0 THEN substr('        ' || {of}, {n}_q, 8) ELSE '' END AS {n}_head",
         "substr({of}, {n}_q + 4, 10) AS {n}_tail"],
        ["CASE WHEN substr({n}_head, 7, 2) IN ('AM', 'PM') THEN substr({n}_head, 1, 5) ELSE substr({n}_head, 4, 5) END AS {n}_clock",
         "instr('" + MONTHS + "', substr({n}_tail, 5, 3)) AS {n}_mon",
         "CAST(substr({n}_tail, 9, 2) AS INTEGER) AS {n}_day"],
        ["CASE WHEN substr({n}_clock, 1, 1) " + digit + " THEN CAST(substr({n}_clock, 1, 2) AS INTEGER) "
         "ELSE CAST(substr({n}_clock, 2, 1) AS INTEGER) END AS {n}_h"],
        ["CASE WHEN substr({n}_clock, 3, 1) = ':' AND substr({n}_clock, 2, 1) " + digit +
         " AND substr({n}_clock, 4, 1) " + digit + " AND substr({n}_clock, 5, 1) " + digit +
         " AND {n}_mon > 0 AND ({n}_mon - 1) % 3 = 0 AND {n}_day BETWEEN 1 AND 31 THEN "
         "strftime('%Y', 'now') || '-' || substr('0' || (({n}_mon + 2) / 3), -2) || '-' || substr('0' || {n}_day, -2) || ' ' || "
         "substr('0' || (CASE substr({n}_head, 7, 2) WHEN 'AM' THEN {n}_h % 12 WHEN 'PM' THEN {n}_h % 12 + 12 ELSE {n}_h END), -2) || "
         "':' || substr({n}_clock, 4, 2) || ':00' END AS {n}_local"],
        ["CASE WHEN datetime({n}_local, " + off + ") > datetime('now', '+1 day') "
         "THEN datetime({n}_local, '-1 year', " + off + ") ELSE datetime({n}_local, " + off + ") END AS {n}"],
    ]
    iso_levels = [
        ["CASE WHEN instr({of}, strftime('%Y-', 'now')) > 0 THEN instr({of}, strftime('%Y-', 'now')) "
         "ELSE instr({of}, strftime('%Y-', 'now', '-1 year')) END AS {n}_p"],
        ["CASE WHEN {n}_p > 0 THEN COALESCE(datetime(replace(substr({of}, {n}_p, 19), 'T', ' ')), "
         "datetime(replace(substr({of}, {n}_p, 16), 'T', ' ')), datetime(substr({of}, {n}_p, 10))) END AS {n}"],
    ]
    sql = inner
    for depth in range(len(levels)):
        cols = [part.replace("{of}", of).replace("{n}", n) for of, n in et for part in levels[depth]]
        if depth < len(iso_levels):
            cols += [part.replace("{of}", of).replace("{n}", n) for of, n in iso for part in iso_levels[depth]]
        if cols:
            sql = "SELECT *, %s FROM (%s) AS s%d" % (", ".join(cols), sql, depth)
    return sql


def hit_of(test, spec, now):
    """The SELECT of id and agent that a test counts. Either written whole as `hit`, or as
    `rows`, the `columns` to add to them one level at a time, and the `where` that picks."""
    if "hit" in test:
        return fill(test["hit"], spec, test)
    columns = test.get("columns", [])
    sql = stamp_levels(fill(test["rows"], spec, test), [c for c in columns if "stamp" in c], now)
    for i, col in enumerate(c for c in columns if "sql" in c):
        sql = "SELECT *, %s AS %s FROM (%s) AS c%d" % (col["sql"], col["as"], sql, i)
    return "SELECT id, agent FROM (%s) AS r WHERE %s" % (sql, fill(test["where"], spec, test))


def limit_of(test, spec):
    """How many rows come back with the count. No test judges the rows: a few are kept as a check."""
    return int(test.get("row_limit", spec["row_limit"]))


def owner_numbers(spec):
    return sorted({int(ORDER.fullmatch(t["owner_order"]).group(1)) for t in spec["tests"]})


def queries(spec, now=None):
    """Every call the Notion session makes, with the file to save each raw answer as."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []

    def sql(name, save_as, hit, table, limit):
        out.append({"save_as": save_as, "tool": "notion-query-data-sources",
                    "arguments": {"data": {"mode": "sql", "data_source_urls": [table],
                                           "query": wrap(name, hit, limit)}}})

    for t in spec["tests"]:
        if t["kind"] == "sql":
            sql(t["id"], t["id"] + ".json", hit_of(t, spec, now), spec["orders_table"], limit_of(t, spec))
        elif t["kind"] == "search":
            out.append({"save_as": t["save_as"], "tool": t["tool"], "arguments": t["arguments"]})
    eq = spec["errors_query"]
    sql("errors", eq["save_as"], fill(eq["hit"], spec), spec["errors_table"], eq["row_limit"])
    owners = ("SELECT \"Order ID\" AS id, COALESCE(\"Status\", '') || ', ' || COALESCE(\"Agent\", '') AS agent "
              "FROM \"%s\" WHERE \"Order ID\" IN (%s)"
              % (spec["orders_table"], ", ".join(str(n) for n in owner_numbers(spec))))
    sql("owners", "owners.json", owners, spec["orders_table"], 50)
    return out


# ---------- reading the answers ----------

def file_fresh(path, now):
    try:
        age = now.timestamp() - os.path.getmtime(path)
    except OSError:
        raise NotRead("answer file missing")
    if age > MAX_FILE_AGE_S:
        raise NotRead("answer file is old")
    if age < -MAX_AHEAD_S:
        raise NotRead("answer file is dated in the future")


def results_of(path, now):
    file_fresh(path, now)
    try:
        raw = read_json(path)
    except (OSError, ValueError):
        raise NotRead("answer is not readable JSON")
    if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
        raise NotRead("answer has no results list")
    if raw.get("has_more") is not False:
        raise NotRead("answer cut short: has_more is not false")
    return raw["results"]


def read_counted(path, name, limit, now, id_kind="int"):
    """A wrapped SQL answer. Returns (n, [(id, agent), ...]) or raises NotRead."""
    rows = results_of(path, now)
    keys = {"test", "kind", "n", "id", "agent", "read_at"}
    if not rows or not all(isinstance(r, dict) and set(r) == keys for r in rows):
        raise NotRead("answer is empty or has other columns")
    if any(r["test"] != name for r in rows):
        raise NotRead("answer belongs to another test")
    counts = [r for r in rows if r["kind"] == "count"]
    items = [r for r in rows if r["kind"] == "row"]
    if len(counts) != 1 or len(counts) + len(items) != len(rows):
        raise NotRead("answer does not have exactly one count line")
    n = counts[0]["n"]
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise NotRead("count is not a whole number")
    if len(items) != min(n, limit):
        raise NotRead("answer cut short: %d rows, count says %d" % (len(items), n))
    seen, out, times = set(), [], []
    for r in rows:
        try:
            times.append(parse(r["read_at"]))
        except (TypeError, ValueError):
            raise NotRead("read time unreadable")
    for r in items:
        rid = r["id"]
        good = (isinstance(rid, int) and not isinstance(rid, bool) and rid > 0) if id_kind == "int" \
            else (isinstance(rid, str) and bool(HEX32.fullmatch(rid)))
        if not good or rid in seen or not (r["agent"] is None or isinstance(r["agent"], str)):
            raise NotRead("a row is odd or repeated")
        seen.add(rid)
        out.append((rid, r["agent"] or ""))
    if (max(times) - min(times)).total_seconds() > 120:
        raise NotRead("rows were read at different times")
    if (max(times) - now).total_seconds() > MAX_AHEAD_S:
        raise NotRead("read time is in the future")
    if (now - min(times)).total_seconds() > MAX_AGE_S:
        raise NotRead("answer is old")
    return n, out


def judge_sql(test, spec, answers, now):
    n, rows = read_counted(os.path.join(answers, test["id"] + ".json"), test["id"], limit_of(test, spec), now)
    return n, "%d found" % n


def judge_search(test, spec, answers, now):
    path = os.path.join(answers, test["save_as"])
    file_fresh(path, now)
    try:
        raw = read_json(path)
    except (OSError, ValueError):
        raise NotRead("answer is not readable JSON")
    found = raw.get("results") if isinstance(raw, dict) else None
    if not isinstance(found, list):
        raise NotRead("answer has no results list")
    seen = {}
    for r in found:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            seen[r["id"].replace("-", "")] = r.get("timestamp")
    stale = 0
    pages = [p for p in test["pages"] if not DATED_NAME.search(p.get("name", ""))]
    dated = len(test["pages"]) - len(pages)
    if not pages:
        raise NotRead("no listed page is left to read")
    for page in pages:
        if page["id"] not in seen:
            raise NotRead("a listed page is not in the answer")
        try:
            edited = dt.datetime.strptime(str(seen[page["id"]])[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            raise NotRead("a listed page has no readable edit time")
        age = (now - edited).total_seconds()
        if age < -MAX_AHEAD_S:
            raise NotRead("a listed page is dated in the future")
        if age > test["max_age_hours"] * 3600:
            stale += 1
    return stale, "%d of %d listed pages not updated for %d hours%s" % (
        stale, len(pages), test["max_age_hours"], (", %d dated day pages left out" % dated) if dated else "")


def machine_label():
    name = os.environ.get("ZAO_MACHINE") or {"darwin": "mac", "win32": "windows"}.get(sys.platform)
    return {"mac": "Mac", "windows": "Desktop"}.get(name)


def orca_json(args, saved):
    """One read-only Orca list, or a saved copy of one (the unit tests)."""
    if saved:
        try:
            return read_json(saved)
        except (OSError, ValueError):
            raise NotRead("saved Orca list unreadable")
    exe = shutil.which("orca")
    if not exe:
        raise NotRead("orca is not on this machine's path")
    try:
        done = subprocess.run([exe] + args + ["--json"], capture_output=True, timeout=90)
        return json.loads(done.stdout.decode("utf-8", "replace"))
    except (OSError, ValueError, subprocess.SubprocessError):
        raise NotRead("Orca did not answer")


def orca_list(data, key):
    result = data.get("result") if isinstance(data, dict) and data.get("ok") is True else None
    items = result.get(key) if isinstance(result, dict) else None
    if not isinstance(items, list) or result.get("truncated") is not False or result.get("totalCount") != len(items):
        raise NotRead("Orca list is odd or cut short")
    if not items:
        raise NotRead("Orca list of %s is empty" % key)
    if not all(isinstance(item, dict) for item in items):
        raise NotRead("Orca list of %s holds an odd item" % key)
    return items


def judge_orca(test, spec, answers, now, files=None):
    files = files or {}
    label = machine_label()
    if not label:
        raise NotRead("this machine has no agreed name")
    other = "Desktop" if label == "Mac" else "Mac"
    tabs = orca_list(orca_json(["terminal", "list"], files.get("terminals")), "terminals")
    lanes = orca_list(orca_json(["worktree", "list"], files.get("worktrees")), "worktrees")
    def starts(name, machine):
        """The machine name as the first word: "Desktop: lead" and "Desktop coordinator" both do."""
        return bool(re.match(re.escape(machine) + r"(?![A-Za-z0-9_])", name))

    bad_tabs = bad_lanes = wrong_machine = 0
    titles = [FRONT_MARK.sub("", tab.get("title") or "") for tab in tabs]
    named = [t for t in titles if not WORKER_TAB.fullmatch(t)]
    for title in named:
        wrong_machine += starts(title, other)
        bad_tabs += not starts(title, label)
    if not all(isinstance(w.get("isArchived"), bool) for w in lanes):
        raise NotRead("an Orca lane does not say if it is archived")
    live = [w for w in lanes if not w["isArchived"]]
    if not live:
        raise NotRead("Orca shows no live lane")
    for lane in live:
        name = lane.get("displayName") or ""
        wrong_machine += starts(name, other)
        bad_lanes += not (starts(name, label) or NUMBERED.match(name))
    return bad_tabs + bad_lanes, "tabs %d of %d, lanes %d of %d, of these %d start with the other machine, %d Orca worker tabs left out" % (
        bad_tabs, len(named), bad_lanes, len(live), wrong_machine, len(titles) - len(named))


JUDGES = {"sql": judge_sql, "search": judge_search, "orca": judge_orca}


def judge(test, spec, answers, now, files=None):
    """(verdict, number or None, a short reason with no row text)."""
    try:
        if test["kind"] == "orca":
            n, why = judge_orca(test, spec, answers, now, files)
        else:
            n, why = JUDGES[test["kind"]](test, spec, answers, now)
    except NotRead as err:
        return NOT_READ, None, str(err)
    except Exception as err:  # an odd answer is never a pass; the reason is the error's kind only
        return NOT_READ, None, "odd answer (%s)" % type(err).__name__
    return (PASS if n <= test["pass_when"]["max"] else FAIL), n, why


# ---------- history and the rules ----------

def history_path(state):
    return os.path.join(state, "history.jsonl")


def check_state_dir(state):
    path = os.path.abspath(state)
    probe = path
    while True:
        if os.path.exists(os.path.join(probe, ".git")):
            raise CannotRun("the state folder is inside a git repo: use one outside")
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    os.makedirs(path, exist_ok=True)
    return path


def known_line(item, tests):
    """Is this history line one this script writes? `tests` is the set of test ids in the tests file."""
    if not isinstance(item, dict):
        return False
    whole = lambda v: isinstance(v, int) and not isinstance(v, bool)
    kind = item.get("kind")
    if kind is None:
        return isinstance(item.get("test"), str) and item["test"] in tests and item.get("verdict") in (PASS, FAIL, NOT_READ)
    if kind == "run":
        return whole(item.get("run"))
    if kind == "damage_told":
        return whole(item.get("count"))
    if kind == "order_note":
        return isinstance(item.get("test"), str) and item["test"] in tests and isinstance(item.get("order"), str)
    if kind == "no_test_told":
        return isinstance(item.get("row"), str)
    if kind == "down":
        return all(isinstance(item.get(k), list) and all(isinstance(c, str) for c in item[k]) for k in ("causes", "told"))
    return False


def test_ids(spec):
    return {t["id"] for t in spec["tests"]}


def read_history(state, tests):
    """(lines, how many could not be read). A line that cannot be read is counted, and its place
    is kept as {"kind": "damaged"}: what it said is not known, so no pass clock may run across it.
    A line that is good JSON but names a kind, test or verdict this script does not know is
    damaged too: a changed FAIL line must not pass without a word."""
    lines, bad = [], 0
    try:
        with open(history_path(state), encoding="utf-8-sig") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    item = json.loads(raw)
                    parse(item["at"])
                    if not known_line(item, tests):
                        raise ValueError("unknown line")
                    lines.append(item)
                except (ValueError, KeyError, TypeError):
                    bad += 1
                    lines.append({"kind": "damaged"})
    except FileNotFoundError:
        pass
    except OSError:
        raise CannotRun("history unreadable")
    return lines, bad


def take_lock(state):
    """One run at a time. Returns the lock file's path; the caller removes it."""
    path = os.path.join(state, "run.lock")
    for attempt in (1, 2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, ("%d %d" % (os.getpid(), int(time.time()))).encode("ascii"))
            os.close(fd)
            return path
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(path)
            except OSError:
                continue  # it went away just now: try once more
            if age <= LOCK_STALE_S or attempt == 2:
                raise CannotRun("another run holds the lock file run.lock in the state folder (%d seconds old)" % age)
            try:
                os.remove(path)  # left by a run that died
            except OSError:
                raise CannotRun("an old lock file run.lock in the state folder could not be removed")
        except OSError:
            raise CannotRun("the lock file could not be made in the state folder")
    raise CannotRun("the lock file could not be taken")


def step(st, verdict, at):
    """One result for one test. Returns the events this result causes. `st` is changed in place.

    phase: None (never read), failing, passing, solved.
    """
    events = []
    if verdict == FAIL:
        if st.get("phase") != "failing":
            how = "reopened" if st.get("phase") in ("passing", "solved") else "opened"
            events.append(how)
            st.update(phase="failing", fail_since=at, told_24h=False, pass_since=None, opened_as=how)
        elif not st.get("told_24h") and (at - st["fail_since"]).total_seconds() >= STILL_FAILING_S:
            st["told_24h"] = True
            events.append("still_failing_24h")
    elif verdict == PASS:
        if st.get("phase") in (None, "failing") or st.get("pass_since") is None:
            if st.get("phase") in (None, "failing"):
                events.append("first_pass")
            st.update(phase="passing", pass_since=at, pass_hours={0})
        else:
            gap = (at - st["pass_since"]).total_seconds()
            st["pass_hours"].add(int(gap // 3600))
            # Solved: 24 hours since the first pass, and a pass read in most of the hours between.
            if st["phase"] == "passing" and gap >= SOLVED_GAP_S and len(st["pass_hours"]) * 2 > gap // 3600:
                st["phase"] = "solved"
                events.append("solved")
    # NOT READ is never a pass and never a fail: it does not start, break or finish anything.
    # run_locked() counts it as a failed read of the loop.
    st["last"], st["last_at"] = verdict, at
    return events


def restart_pass_clocks(states):
    """After a history line that could not be read: a fail may be lost, so no pass before it counts."""
    for st in states.values():
        if st.get("phase") in ("passing", "solved"):
            st.update(phase="passing", pass_since=None, pass_hours=set())


def replay(lines):
    """Everything the rules need, worked out from the history lines in order."""
    h = {"states": {}, "last_run": None, "first_run": None, "runs": 0, "told": set(),
         "noted": {}, "order_noted": {}, "damage_told": 0,
         "down": {}, "down_told_at": [], "run_was_down": False,
         "said": {}, "no_test": None}  # the newest reading of each test and of the "no test" list
    for item in lines:
        kind = item.get("kind")
        if kind == "damaged":
            restart_pass_clocks(h["states"])
            h["said"], h["no_test"] = {}, None  # what the lead was last sent is not known: send it again
            continue
        at = parse(item["at"])
        if kind == "run":
            end_outages(h)
            h["last_run"], h["runs"] = at, max(h["runs"], int(item.get("run", 0)))
            h["first_run"] = h["first_run"] or at
            h["no_test"] = item.get("no_test")
        elif kind == "down":
            # One failed read of the loop: how many runs in a row each cause has been seen, and whether it was told.
            seen = {}
            for cause in item["causes"]:
                old = h["down"].get(cause, {"runs": 0, "since": at, "told": False})
                seen[cause] = {"runs": old["runs"] + 1, "since": old["since"],
                               "told": old["told"] or cause in item["told"]}
            h["down"], h["run_was_down"] = seen, True
            if item["told"]:
                h["down_told_at"].append(at)
        elif kind == "no_test_told":
            h["told"].add(item.get("row"))
        elif kind == "order_note":
            h["noted"][item.get("test")] = at
            h["order_noted"][item.get("order")] = at
        elif kind == "damage_told":
            h["damage_told"] = max(h["damage_told"], int(item.get("count", 0)))
            restart_pass_clocks(h["states"])
        elif item.get("test") and item.get("verdict") in (PASS, FAIL, NOT_READ):
            step(h["states"].setdefault(item["test"], {}), item["verdict"], at)
            h["said"][item["test"]] = reading(item["verdict"], item.get("n"), item.get("why"))
    end_outages(h)
    return h


def end_outages(h):
    """A run that wrote no failed read ends every outage: the next failed read is the first of a new one."""
    if not h["run_was_down"]:
        h["down"] = {}
    h["run_was_down"] = False


def reading(verdict, n, why):
    """What makes two results the same for the lead: verdict and number, and the reason when NOT READ."""
    return (verdict, n, why if verdict == NOT_READ else None)


def solved_words(st, row, spec, states):
    """The SOLVED sentence for one test on one error row. The row itself needs all its tests solved."""
    mine = [t["id"] for t in spec["tests"] if row in t["error_rows"]]
    left = [tid for tid in mine if states.get(tid, {}).get("phase") != "solved"]
    # A test solved on an earlier run stays solved when it is NOT READ on this one. Its line on this
    # row then says NOT READ, so the row gets no good word on this run: what cannot be read proves nothing.
    unread = [tid for tid in mine if tid not in left and states[tid].get("last") != PASS]
    if left:
        row_words = "This test is solved. The row is not: it has another test that is not solved (%s)." % ", ".join(left)
    elif unread:
        row_words = ("This test is solved. Nothing is said about the row on this run: another of its tests could "
                     "not be read (%s). Look at the row again when that test is read." % ", ".join(unread))
    else:
        row_words = "This row can be marked Enforced."
    return " SOLVED: passes %s hours apart with no fail between, read in %d of those hours. %s" % (
        hours((st["last_at"] - st["pass_since"]).total_seconds()), len(st["pass_hours"]), row_words)


def hours(seconds):
    return "%.1f" % (seconds / 3600.0)


def run(spec, answers, state, now, files=None, out=print, first_run=False):
    state = check_state_dir(state)
    lock = take_lock(state)
    try:
        return run_locked(spec, answers, state, now, files, out, first_run)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def run_locked(spec, answers, state, now, files, out, first_run):
    lines, bad = read_history(state, test_ids(spec))
    if not lines and not first_run:
        raise CannotRun("no history was found in the state folder. If this is the first run ever, run it once "
                        "with --first-run. If it is not, the history was lost: tell the lead")
    if lines and first_run:
        raise CannotRun("--first-run was given but the state folder already holds a history")
    h = replay(lines)
    states, last_run = h["states"], h["last_run"]
    run_no, at = h["runs"] + 1, stamp(now)
    new, write_back, zaal = [{"at": at, "kind": "run", "run": run_no}], [], []
    down = {}  # what makes this run a failed read of the loop: a short name, then the words for Zaal
    out("ERROR-LOOP | run %d | %s" % (run_no, at))
    if first_run:
        out("INFO | first run: a new history starts here")
    if bad:
        out("INFO | %d history lines could not be read" % bad)
    if bad > h["damage_told"]:
        # What the line said is not known, so nothing is called solved on this run and every pass clock starts again.
        restart_pass_clocks(states)
        new.append({"at": at, "kind": "damage_told", "count": bad})
        zaal.append("%d history lines could not be read or are not lines this script writes. A fail may be lost, so nothing is called SOLVED on this run "
                    "and every pass clock starts again at %s." % (bad, at))
    if last_run and (now - last_run).total_seconds() > DOWN_S:
        down["gap"] = "no result was written for %s hours before this run (last one %s)" % (
            hours((now - last_run).total_seconds()), stamp(last_run))
    try:
        _, owner_rows = read_counted(os.path.join(answers, "owners.json"), "owners", 50, now)
        owners = {"ORD-%d" % rid: text for rid, text in owner_rows}
    except NotRead:
        owners = {}
    tally = {PASS: 0, FAIL: 0, NOT_READ: 0}
    canary_ok = True
    results = []
    for test in spec["tests"]:
        verdict, n, why = judge(test, spec, answers, now, files)
        results.append((test, verdict, n, why))
        if test.get("recurring_test"):
            canary_ok = verdict == FAIL
    newly_24h, not_read, lead = False, [], []
    # Every test is stepped first: what is said about a row depends on all the tests of that row.
    caused = {test["id"]: step(states.setdefault(test["id"], {}), verdict, now) for test, verdict, n, why in results}
    for test, verdict, n, why in results:
        tid, number = test["id"], ("-" if n is None else str(n))
        st, events = states[tid], caused[tid]
        new.append({"at": at, "run": run_no, "test": tid, "verdict": verdict, "n": n, "why": why})
        shown = "RESULT | %s | %s | %s | %s | %s" % (tid, verdict, number, why, at)
        out(shown)
        if h["said"].get(tid) != reading(verdict, n, why):
            lead.append(shown)
        if test.get("recurring_test"):
            if not canary_ok:
                out("INFO | the made-up test did not fail: the loop is down")
                down[tid] = "the made-up test that must fail every hour read as %s (%s)" % (verdict, why)
            continue
        tally[verdict] += 1
        rule = "pass is %d or fewer" % test["pass_when"]["max"]
        line = "[error loop %s] %s %s (%s) at %s. %s" % (tid, verdict, number, rule, at, test["question"])
        if verdict == NOT_READ:
            line = "[error loop %s] NOT READ at %s: %s. Not a pass. %s" % (tid, at, why, test["question"])
        if "solved" in events:
            lead.append("SOLVED | %s | passes 24 hours apart, see the 24h check field of its error rows" % tid)
        for row in test["error_rows"]:
            write_back.append("CHECK-FIELD | %s | %s" % (
                row, line + (solved_words(st, row, spec, states) if "solved" in events else "")))
        # A note is due while the test fails and none was written since this fail began. One per order per day.
        # A number_only test reports its number: no order note, and it is not in the 24 hour list.
        noted = h["noted"].get(tid)
        if test.get("number_only"):
            pass
        elif st.get("phase") == "failing" and (noted is None or noted < st["fail_since"]):
            owner = test["owner_order"]
            last_note = h["order_noted"].get(owner)
            if last_note is not None and (now - last_note).total_seconds() < DAY_S:
                out("INFO | the note for %s on %s is held: that order had a note %s hours ago, one a day at most" % (
                    tid, owner, hours((now - last_note).total_seconds())))
            else:
                word = "REOPENED, it failed again after passing" if st.get("opened_as") == "reopened" else "FAIL"
                since = "" if verdict == FAIL else " The last reading was %s." % verdict
                write_back.append("ORDER-NOTE | %s | [error loop %s] %s %s: %s Number now: %s (%s; %s).%s This order owns the fix. "
                                  "Next step: bring the number to the pass rule." % (
                                      owner, tid, at, word, test["question"], number, rule, why, since))
                h["noted"][tid] = h["order_noted"][owner] = now
                new.append({"at": at, "kind": "order_note", "order": owner, "test": tid})
        newly_24h = newly_24h or ("still_failing_24h" in events and not test.get("number_only"))
        if verdict == NOT_READ:
            not_read.append((tid, "%s was not read (%s)" % (tid, why)))
    if newly_24h:
        # One list of every test still failing after 24 hours, not one line each.
        still = []
        for test, verdict, n, why in results:
            st = states[test["id"]]
            if test.get("recurring_test") or test.get("number_only") or st.get("phase") != "failing":
                continue
            failing_for = (now - st["fail_since"]).total_seconds()
            if failing_for < STILL_FAILING_S:
                continue
            owner = owners.get(test["owner_order"])
            block = ("%s is at %s" % (test["owner_order"], owner)) if owner else (
                "%s owns the fix (its status was not read)" % test["owner_order"])
            still.append("%s for %s hours, number now %s (pass is %d or fewer), %s" % (
                test["id"], hours(failing_for), "not read" if n is None else n, test["pass_when"]["max"], block))
        zaal.append("still failing after 24 hours: %s." % "; ".join(still))
    if canary_ok:  # with the made-up test itself not failing, that one cause says it all
        down.update(not_read)
    if down:
        # A failed read. Every one is written to the history. Zaal is told when a cause is seen on two runs
        # in a row, once for that outage, and at most twice in 24 hours.
        runs = {c: h["down"].get(c, {}).get("runs", 0) + 1 for c in down}
        due = [c for c in down if runs[c] >= DOWN_IN_A_ROW and not h["down"][c]["told"]]
        told_today = len([t for t in h["down_told_at"] if (now - t).total_seconds() < DAY_S])
        tell = due if told_today < DOWN_TOLD_A_DAY else []
        if tell:
            zaal.append("the loop is down: %s." % "; ".join(
                "%s, seen on %d runs in a row since %s" % (down[c], runs[c], stamp(h["down"][c]["since"])) for c in tell))
        for c in down:
            if c in tell:
                continue
            if c in due:
                held = "Zaal was told %d times in the last 24 hours, the most allowed" % told_today
            elif runs[c] < DOWN_IN_A_ROW:
                held = "run %d in a row, Zaal is told at %d" % (runs[c], DOWN_IN_A_ROW)
            else:
                held = "Zaal was already told about this outage"
            out("INFO | failed read, written to the history and not told: %s (%s)" % (down[c], held))
        new.append({"at": at, "kind": "down", "run": run_no, "causes": sorted(down), "told": sorted(tell)})
    if zaal:
        write_back.append("ZAAL | [error loop] " + " ".join(zaal))
    # Errors at level 5 or higher with no test.
    covered = {row for t in spec["tests"] for row in t["error_rows"]}
    first_day = h["first_run"] is None or (now - h["first_run"]).total_seconds() < DAY_S
    no_test, no_test_key = "NOT READ", "NOT READ"
    try:
        open_errors, error_rows = read_counted(os.path.join(answers, spec["errors_query"]["save_as"]), "errors",
                                     spec["errors_query"]["row_limit"], now, id_kind="hex")
        missing = sorted(((row, level) for row, level in error_rows if row not in covered),
                         key=lambda x: (-int(x[1]) if x[1].isdigit() else 0, x[0]))
        no_test, written = str(len(missing)), 0
        if open_errors > len(error_rows):
            no_test = "%d or more, the list was cut: %d of %d errors read" % (len(missing), len(error_rows), open_errors)
            out("INFO | the list of level 5 and higher errors was cut: %d of %d read. The rest is not checked for a test" % (
                len(error_rows), open_errors))
        # The count alone would hide one row closed and another opened in the same hour.
        no_test_key = "%s; %s" % (no_test, hashlib.sha256(" ".join(sorted(r for r, _ in missing)).encode("ascii")).hexdigest()[:12])
        for row, level in missing:
            shown = "FAILING: no test | %s | level %s" % (row, level)
            out(shown)
            if first_run:
                lead.append(shown)
            if row not in h["told"] and written < NO_TEST_WRITES and not first_day:
                written += 1
                new.append({"at": at, "kind": "no_test_told", "row": row})
                write_back.append("CHECK-FIELD | %s | [error loop] FAILING: no test at %s. This level %s error has no "
                                  "test in scripts/error-loop/tests.json." % (row, at, level))
        if missing and first_day:
            out("INFO | first day: the %d rows above are listed for the lead and none is written back" % len(missing))
    except NotRead as err:
        out("INFO | the list of level 5 and higher errors is NOT READ: %s" % err)
    new[0]["no_test"] = no_test_key
    summary = "SUMMARY | pass %d | fail %d | not read %d | no test %s" % (tally[PASS], tally[FAIL], tally[NOT_READ], no_test)
    out(summary)
    # The message to the lead: only what changed since the run before. The same thing is never sent twice.
    if h["no_test"] != no_test_key and not lead:
        lead.append("the list of errors with no test changed")
    if lead:
        lead.insert(0, summary)
    if lead or zaal:
        out("MESSAGE | send one: %d LEAD lines%s" % (len(lead), " and the ZAAL line" if zaal else ""))
    else:
        out("MESSAGE | none: nothing changed since the run before")
    for line in lead:
        out("LEAD | " + line)
    out("WRITE BACK | %d lines, exactly as printed" % len(write_back))
    for line in write_back:
        out(line)
    path = history_path(state)
    glued = False
    try:
        with open(path, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            glued = fh.read(1) != b"\n"  # a cut last line: do not glue the next line to it
    except OSError:
        pass
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        if glued:
            fh.write("\n")
        for item in new:
            fh.write(json.dumps(item, sort_keys=True) + "\n")
    return 0


def watchdog(spec, state, now, out=print):
    """For something outside the loop: is there a result from the last 2 hours, with the made-up test failing?"""
    lines, _ = read_history(os.path.abspath(state), test_ids(spec))
    h = replay(lines)
    states, last_run = h["states"], h["last_run"]
    canary = next(t["id"] for t in spec["tests"] if t.get("recurring_test"))
    if not last_run:
        out("the loop is down: no result was ever written")
        return 2
    age = (now - last_run).total_seconds()
    if age < -MAX_AHEAD_S:
        out("the loop is down: the newest result is dated in the future (%s), so its age cannot be read" % stamp(last_run))
        return 2
    if age > DOWN_S:
        out("the loop is down: no result for %s hours (last one %s)" % (hours(age), stamp(last_run)))
        return 2
    if states.get(canary, {}).get("last") != FAIL:
        out("the loop is down: the made-up test did not fail in the last run (%s)" % stamp(last_run))
        return 2
    out("OK: last result %s, the made-up test failed as it must" % stamp(last_run))
    return 0


def status(spec, state, out=print):
    h = replay(read_history(os.path.abspath(state), test_ids(spec))[0])
    states, last_run, runs = h["states"], h["last_run"], h["runs"]
    out("runs %d | last %s" % (runs, stamp(last_run) if last_run else "never"))
    for t in spec["tests"]:
        st = states.get(t["id"], {})
        out("%s | %s | last %s" % (t["id"], st.get("phase") or "never read", st.get("last") or "-"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("queries", "run", "watchdog", "status"))
    ap.add_argument("--tests", default=os.path.join(HERE, "tests.json"))
    ap.add_argument("--answers")
    ap.add_argument("--state")
    ap.add_argument("--first-run", action="store_true",
                    help="say that no history exists yet. Without it a run with no history cannot run")
    ap.add_argument("--orca-terminals", help="a saved `orca terminal list --json` (unit tests)")
    ap.add_argument("--orca-worktrees", help="a saved `orca worktree list --json` (unit tests)")
    ap.add_argument("--now", help="a UTC time to use as now (unit tests)")
    args = ap.parse_args(argv)

    def say(text):
        print(str(text).encode("ascii", "replace").decode("ascii"))

    try:
        spec = load_tests(args.tests)
        now = parse(args.now) if args.now else dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        if args.command == "queries":
            print(json.dumps(queries(spec, now), indent=1))
            return 0
        if not args.state:
            raise CannotRun("--state is needed")
        if args.command == "watchdog":
            return watchdog(spec, args.state, now, say)
        if args.command == "status":
            return status(spec, args.state, say)
        if not args.answers:
            raise CannotRun("--answers is needed")
        files = {"terminals": args.orca_terminals, "worktrees": args.orca_worktrees}
        return run(spec, args.answers, args.state, now, files, say, args.first_run)
    except CannotRun as err:
        say("CANNOT RUN | %s" % err)
        return 2
    except ValueError:
        say("CANNOT RUN | a time could not be read")
        return 2


if __name__ == "__main__":
    sys.exit(main())
