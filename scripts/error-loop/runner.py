#!/usr/bin/env python3
"""The hourly test loop for errors (ORD-2234): tests in, pass or fail out. No model, no network.

This PC has no Notion token and this script never asks for one. The hourly check
is a Claude session with the Notion connector. It runs the fixed read-only queries
that `queries` prints, saves each raw answer to a file, runs `run`, and writes back
the lines printed under the WRITE BACK heading, exactly as printed. All counting
and judging happens here.

    python -B runner.py queries
    python -B runner.py run --answers ANSWERS_DIR --state STATE_DIR
    python -B runner.py watchdog --state STATE_DIR
    python -B runner.py status --state STATE_DIR

Each test ends as PASS, FAIL or NOT READ, with the time and the number. A missing,
old, cut short or odd answer is NOT READ and never a pass. An error at level 5 or
higher with no test shows as FAILING: no test.

The rules, all in step() below:
  - the first fail prints one note for the order that owns the error
  - still failing 24 hours later prints one message for Zaal, once
  - solved needs two passes at least 20 hours apart with no fail between
  - a fail after a pass reopens it and prints the note again
  - the made-up test (CANARY) must fail every hour. If it passes or cannot be read,
    or the last result is more than 2 hours old, "the loop is down" is printed

STATE_DIR holds history.jsonl, one line per test per run. It is the only state:
every rule is worked out by reading it from the top. It must be outside any git
repo. Test 4 reads live Orca on this machine with two read-only list commands.

Printed lines hold ids, numbers and times. No order title and no row text is
printed or written to the history.

Exit codes: run 0 ran, 2 could not run. watchdog 0 fine, 2 the loop is down.
"""
import argparse
import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ISO = "%Y-%m-%dT%H:%M:%SZ"
READ_AT = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
MAX_AGE_S = 900        # an answer older than this is NOT READ
MAX_AHEAD_S = 60       # Notion's clock may run a little ahead of this PC
MAX_FILE_AGE_S = 1200  # by the answer file's own time
STILL_FAILING_S = 24 * 3600
SOLVED_GAP_S = 20 * 3600
DOWN_S = 2 * 3600
NO_TEST_WRITES = 5     # at most this many "no test" notes are written back in one run
HEX32 = re.compile(r"[0-9a-f]{32}", re.ASCII)
ORDER = re.compile(r"ORD-(\d{1,6})", re.ASCII)
WORD = re.compile(r"[A-Z_ ]{3,30}", re.ASCII)
NUMBERED = re.compile(r"\(\w{1,4}\)\s")
FRONT_MARK = re.compile(r"^[^\w(\[]+")
BARE_PAGE_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", re.ASCII)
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


def links_in(text):
    """Links in a Result, by the same reader scripts/done-proof-check uses (ORD-2394)."""
    path = os.path.join(HERE, os.pardir, "done-proof-check")
    loader = importlib.machinery.SourceFileLoader("done_proof_check", path)
    spec = importlib.util.spec_from_loader("done_proof_check", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod.links_in(text)


def has_proof_link(text):
    """A web link, a link Notion shows as a mention, or a Notion page id."""
    text = text if isinstance(text, str) else ""
    return bool(links_in(text)) or bool(BARE_PAGE_ID.search(text))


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
        parts = ["instr(top, '%s') > 0 OR instr(tail, '%s') > 0" % (w, w) for w in test["fail_words"]]
        text = text.replace("{fail_words}", "(" + " OR ".join(parts) + ")")
    return text


def limit_of(test, spec):
    """How many rows come back with the count. Only test 2 uses the rows; the rest keep a few as a check."""
    return int(test.get("row_limit", spec["row_limit"]))


def owner_numbers(spec):
    return sorted({int(ORDER.fullmatch(t["owner_order"]).group(1)) for t in spec["tests"]})


def queries(spec):
    """Every call the Notion session makes, with the file to save each raw answer as."""
    out = []

    def sql(name, save_as, hit, table, limit):
        out.append({"save_as": save_as, "tool": "notion-query-data-sources",
                    "arguments": {"data": {"mode": "sql", "data_source_urls": [table],
                                           "query": wrap(name, hit, limit)}}})

    for t in spec["tests"]:
        if t["kind"] == "sql":
            sql(t["id"], t["id"] + ".json", fill(t["hit"], spec, t), spec["orders_table"], limit_of(t, spec))
            if "recheck" in t:
                out.append(json.loads(fill(json.dumps(t["recheck"]), spec)))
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
    if "recheck" not in test or n == 0:
        return n, "%d found" % n
    # The SQL cannot see a link Notion shows as a mention: read the same rows again in rows mode.
    again = results_of(os.path.join(answers, test["recheck"]["save_as"]), now)
    texts = {}
    for r in again:
        if not isinstance(r, dict) or "Order ID" not in r or "Result" not in r:
            raise NotRead("second read has other columns")
        try:
            texts[int(r["Order ID"])] = r["Result"]
        except (TypeError, ValueError):
            raise NotRead("second read has an odd order number")
    if len(texts) != len(again) or set(texts) != {rid for rid, _ in rows}:
        raise NotRead("second read does not hold the same orders")
    no_link = sum(1 for text in texts.values() if not has_proof_link(text))
    unread = n - len(rows)
    if unread and not no_link:
        raise NotRead("answer cut short: %d of %d were not read again" % (unread, n))
    return no_link, "%d of %d have no link, mentions counted as links%s" % (
        no_link, len(rows), (", %d more not read" % unread) if unread else "")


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
    for page in test["pages"]:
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
    return stale, "%d of %d listed pages not updated for %d hours" % (stale, len(test["pages"]), test["max_age_hours"])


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
    return items


def judge_orca(test, spec, answers, now, files=None):
    files = files or {}
    label = machine_label()
    if not label:
        raise NotRead("this machine has no agreed name")
    other = "Desktop" if label == "Mac" else "Mac"
    tabs = orca_list(orca_json(["terminal", "list"], files.get("terminals")), "terminals")
    lanes = orca_list(orca_json(["worktree", "list"], files.get("worktrees")), "worktrees")
    bad_tabs = bad_lanes = wrong_machine = 0
    for tab in tabs:
        title = FRONT_MARK.sub("", tab.get("title") or "") if isinstance(tab, dict) else ""
        wrong_machine += title.startswith(other + ":")
        bad_tabs += not title.startswith(label + ":")
    live = [w for w in lanes if isinstance(w, dict) and not w.get("isArchived")]
    for lane in live:
        name = lane.get("displayName") or ""
        wrong_machine += name.startswith(other + ":")
        bad_lanes += not (name.startswith(label + ":") or NUMBERED.match(name))
    return bad_tabs + bad_lanes, "tabs %d of %d, lanes %d of %d, of these %d start with the other machine" % (
        bad_tabs, len(tabs), bad_lanes, len(live), wrong_machine)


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


def read_history(state):
    """(lines, how many could not be read). A line that is not JSON is skipped and counted."""
    lines, bad = [], 0
    try:
        with open(history_path(state), encoding="utf-8-sig") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    item = json.loads(raw)
                    parse(item["at"])
                    lines.append(item)
                except (ValueError, KeyError, TypeError):
                    bad += 1
    except FileNotFoundError:
        pass
    except OSError:
        raise CannotRun("history unreadable")
    return lines, bad


def step(st, verdict, at):
    """One result for one test. Returns the events this result causes. `st` is changed in place.

    phase: None (never read), failing, passing, solved.
    """
    events = []
    if verdict == FAIL:
        if st.get("phase") != "failing":
            events.append("reopened" if st.get("phase") in ("passing", "solved") else "opened")
            st.update(phase="failing", fail_since=at, told_24h=False, pass_since=None)
        elif not st.get("told_24h") and (at - st["fail_since"]).total_seconds() >= STILL_FAILING_S:
            st["told_24h"] = True
            events.append("still_failing_24h")
        st["not_read_since"] = None
    elif verdict == PASS:
        if st.get("phase") in (None, "failing"):
            st.update(phase="passing", pass_since=at)
            events.append("first_pass")
        elif st.get("phase") == "passing" and (at - st["pass_since"]).total_seconds() >= SOLVED_GAP_S:
            st["phase"] = "solved"
            events.append("solved")
        st["not_read_since"] = None
    else:  # NOT READ is never a pass and never a fail: it does not start, break or finish anything
        if not st.get("not_read_since"):
            st.update(not_read_since=at, told_not_read=False)
        elif not st.get("told_not_read") and (at - st["not_read_since"]).total_seconds() >= DOWN_S:
            st["told_not_read"] = True
            events.append("not_read_2h")
    st["last"], st["last_at"] = verdict, at
    return events


def replay(lines):
    """Per-test state, the last run time, the run count and the rows already told 'no test'."""
    states, last_run, runs, told = {}, None, 0, set()
    for item in lines:
        at = parse(item["at"])
        if item.get("kind") == "run":
            last_run, runs = at, max(runs, int(item.get("run", 0)))
        elif item.get("kind") == "no_test_told":
            told.add(item.get("row"))
        elif item.get("test") and item.get("verdict") in (PASS, FAIL, NOT_READ):
            step(states.setdefault(item["test"], {}), item["verdict"], at)
    return states, last_run, runs, told


def hours(seconds):
    return "%.1f" % (seconds / 3600.0)


def run(spec, answers, state, now, files=None, out=print):
    state = check_state_dir(state)
    lines, bad = read_history(state)
    states, last_run, runs, told = replay(lines)
    run_no, at = runs + 1, stamp(now)
    new, write_back = [{"at": at, "kind": "run", "run": run_no}], []
    out("ERROR-LOOP | run %d | %s" % (run_no, at))
    if bad:
        out("INFO | %d history lines could not be read and were skipped" % bad)
    if last_run and (now - last_run).total_seconds() > DOWN_S:
        write_back.append("ZAAL | [error loop] the loop is down: no result was written for %s hours (last one %s). "
                          "This run at %s is the first one since." % (hours((now - last_run).total_seconds()), stamp(last_run), at))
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
    for test, verdict, n, why in results:
        tid, number = test["id"], ("-" if n is None else str(n))
        st = states.setdefault(tid, {})
        before = st.get("last")
        events = step(st, verdict, now)
        new.append({"at": at, "run": run_no, "test": tid, "verdict": verdict, "n": n, "why": why})
        out("RESULT | %s | %s | %s | %s | %s" % (tid, verdict, number, why, at))
        if test.get("recurring_test"):
            if not canary_ok:
                out("INFO | the made-up test did not fail: the loop is down")
                if before in (None, FAIL):
                    write_back.append("ZAAL | [error loop] the loop is down: the made-up test that must fail every hour "
                                      "read as %s at %s (%s)." % (verdict, at, why))
            continue
        tally[verdict] += 1
        rule = "pass is %d or fewer" % test["pass_when"]["max"]
        line = "[error loop %s] %s %s (%s) at %s. %s" % (tid, verdict, number, rule, at, test["question"])
        if verdict == NOT_READ:
            line = "[error loop %s] NOT READ at %s: %s. Not a pass. %s" % (tid, at, why, test["question"])
        if "solved" in events:
            line += " SOLVED: two passes %s hours apart with no fail between. This row can be marked Enforced." % hours(
                (now - st["pass_since"]).total_seconds())
        for row in test["error_rows"]:
            write_back.append("CHECK-FIELD | %s | %s" % (row, line))
        if "opened" in events or "reopened" in events:
            word = "REOPENED, it failed again after passing" if "reopened" in events else "FAIL"
            write_back.append("ORDER-NOTE | %s | [error loop %s] %s %s: %s Number now: %s (%s; %s). This order owns the fix. "
                              "Next step: bring the number to the pass rule." % (
                                  test["owner_order"], tid, at, word, test["question"], number, rule, why))
        if "still_failing_24h" in events:
            owner = owners.get(test["owner_order"])
            block = ("%s is at %s" % (test["owner_order"], owner)) if owner else (
                "%s owns the fix (its status was not read)" % test["owner_order"])
            write_back.append("ZAAL | [error loop %s] still failing after %s hours: %s Number now: %s (%s). Blocking it: %s." % (
                tid, hours((now - st["fail_since"]).total_seconds()), test["question"], number, rule, block))
        if "not_read_2h" in events and canary_ok:
            write_back.append("ZAAL | [error loop %s] the loop is down for this test: not read for %s hours (%s)." % (
                tid, hours((now - st["not_read_since"]).total_seconds()), why))
    # Errors at level 5 or higher with no test.
    covered = {row for t in spec["tests"] for row in t["error_rows"]}
    no_test = None
    try:
        _, error_rows = read_counted(os.path.join(answers, spec["errors_query"]["save_as"]), "errors",
                                     spec["errors_query"]["row_limit"], now, id_kind="hex")
        missing = sorted(((row, level) for row, level in error_rows if row not in covered),
                         key=lambda x: (-int(x[1]) if x[1].isdigit() else 0, x[0]))
        no_test, written = len(missing), 0
        for row, level in missing:
            out("FAILING: no test | %s | level %s" % (row, level))
            if row not in told and written < NO_TEST_WRITES:
                written += 1
                new.append({"at": at, "kind": "no_test_told", "row": row})
                write_back.append("CHECK-FIELD | %s | [error loop] FAILING: no test at %s. This level %s error has no "
                                  "test in scripts/error-loop/tests.json." % (row, at, level))
    except NotRead as err:
        out("INFO | the list of level 5 and higher errors is NOT READ: %s" % err)
    out("SUMMARY | pass %d | fail %d | not read %d | no test %s" % (
        tally[PASS], tally[FAIL], tally[NOT_READ], "NOT READ" if no_test is None else no_test))
    out("WRITE BACK | %d lines, exactly as printed" % len(write_back))
    for line in write_back:
        out(line)
    with open(history_path(state), "a", encoding="utf-8") as fh:
        for item in new:
            fh.write(json.dumps(item, sort_keys=True) + "\n")
    return 0


def watchdog(spec, state, now, out=print):
    """For something outside the loop: is there a result from the last 2 hours, with the made-up test failing?"""
    lines, _ = read_history(os.path.abspath(state))
    states, last_run, _, _ = replay(lines)
    canary = next(t["id"] for t in spec["tests"] if t.get("recurring_test"))
    if not last_run:
        out("the loop is down: no result was ever written")
        return 2
    age = (now - last_run).total_seconds()
    if age > DOWN_S:
        out("the loop is down: no result for %s hours (last one %s)" % (hours(age), stamp(last_run)))
        return 2
    if states.get(canary, {}).get("last") != FAIL:
        out("the loop is down: the made-up test did not fail in the last run (%s)" % stamp(last_run))
        return 2
    out("OK: last result %s, the made-up test failed as it must" % stamp(last_run))
    return 0


def status(spec, state, out=print):
    states, last_run, runs, _ = replay(read_history(os.path.abspath(state))[0])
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
            print(json.dumps(queries(spec), indent=1))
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
        return run(spec, args.answers, args.state, now, files, say)
    except CannotRun as err:
        say("CANNOT RUN | %s" % err)
        return 2
    except ValueError:
        say("CANNOT RUN | a time could not be read")
        return 2


if __name__ == "__main__":
    sys.exit(main())
