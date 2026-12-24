"""Unit tests for the error test loop. Every row here is made up. Run:

    python -B -m unittest discover -s scripts/error-loop -p "test_*.py"
"""
import datetime as dt
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runner  # noqa: E402

NOW = dt.datetime(2026, 12, 24, 12, 8, 0, tzinfo=dt.timezone.utc)
SPEC = runner.load_tests(os.path.join(HERE, "tests.json"))
BY_ID = {t["id"]: t for t in SPEC["tests"]}
ROW_A = "a" * 32
ROW_B = "b" * 32
H = dt.timedelta(hours=1)


def counted(name, n, rows=None, at=NOW, limit=50):
    """A made-up answer in the shape the wrapped query returns."""
    at = runner.stamp(at)
    if rows is None:
        rows = [(9000 - i, "Made-up agent") for i in range(min(n, limit))]
    out = [{"test": name, "kind": "count", "n": n, "id": None, "agent": None, "read_at": at}]
    out += [{"test": name, "kind": "row", "n": None, "id": i, "agent": a, "read_at": at} for i, a in rows]
    return {"results": out, "has_more": False}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="error-loop-test-")
        self.answers = os.path.join(self.tmp, "answers")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.answers)
        self.old_machine = os.environ.get("ZAO_MACHINE")
        os.environ["ZAO_MACHINE"] = "windows"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self.old_machine is None:
            os.environ.pop("ZAO_MACHINE", None)
        else:
            os.environ["ZAO_MACHINE"] = self.old_machine

    def put(self, name, data, now=NOW, raw=None):
        path = os.path.join(self.answers, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(raw if raw is not None else json.dumps(data))
        os.utime(path, (now.timestamp(), now.timestamp()))
        return path

    def orca(self, tabs=("Desktop: lead",), lanes=(("Desktop: lane", False),), truncated=False):
        t = self.put("orca-t.json", {"ok": True, "result": {
            "terminals": [{"title": x} for x in tabs], "totalCount": len(tabs), "truncated": truncated}})
        w = self.put("orca-w.json", {"ok": True, "result": {
            "worktrees": [{"displayName": n, "isArchived": a} for n, a in lanes],
            "totalCount": len(lanes), "truncated": False}})
        return {"terminals": t, "worktrees": w}

    def world(self, now=NOW, t1=0, t2=0, t5=0, canary=1, stale_pages=0, errors=(), tabs=("Desktop: lead",), skip=()):
        """Every answer file for one made-up hour."""
        files = self.orca(tabs=tabs)
        made = {
            "T1.json": counted("T1", t1, at=now, limit=5),
            "T2.json": counted("T2", t2, at=now),
            "T2-rows.json": {"results": [{"Order ID": str(9000 - i), "Result": "made-up text, no link"}
                                         for i in range(t2)], "has_more": False},
            "T5.json": counted("T5", t5, at=now, limit=5),
            "CANARY.json": counted("CANARY", canary, at=now, limit=1),
            "errors.json": counted("errors", len(errors), rows=list(errors), at=now),
            "owners.json": counted("owners", 1, rows=[(2234, "Doing, Made-up agent")], at=now),
            "T3.json": {"results": [
                {"id": p["id"], "timestamp": runner.stamp(now - (30 * H if i < stale_pages else H))}
                for i, p in enumerate(BY_ID["T3"]["pages"])]},
        }
        for name, data in made.items():
            if name not in skip:
                self.put(name, data, now)
        for path in files.values():
            os.utime(path, (now.timestamp(), now.timestamp()))
        return files

    def go(self, now=NOW, **kw):
        files = self.world(now, **kw)
        lines = []
        code = runner.run(SPEC, self.answers, self.state, now, files, lines.append)
        self.assertEqual(code, 0)
        return lines

    def results(self, lines):
        return {l.split(" | ")[1]: l.split(" | ")[2] for l in lines if l.startswith("RESULT | ")}

    def back(self, lines, kind):
        start = next(i for i, l in enumerate(lines) if l.startswith("WRITE BACK"))
        return [l for l in lines[start + 1:] if l.startswith(kind + " | ")]


class Queries(Base):
    def test_every_query_is_one_read_only_select_with_no_placeholder_left(self):
        qs = runner.queries(SPEC)
        self.assertEqual(sorted(q["save_as"] for q in qs), sorted(
            ["T1.json", "T2.json", "T2-rows.json", "T3.json", "T5.json", "CANARY.json", "errors.json", "owners.json"]))
        for q in qs:
            text = json.dumps(q)
            self.assertNotIn("{orders}", text)
            self.assertNotIn("{errors}", text)
            self.assertNotIn("{fail_words}", text)
            if q["arguments"].get("data", {}).get("mode") == "sql":
                sql = q["arguments"]["data"]["query"]
                self.assertTrue(sql.startswith("WITH hit AS (SELECT "))
                self.assertNotIn(";", sql)
                self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH)\b", sql.upper()))
                self.assertIn("'now') AS read_at", sql)
        self.assertEqual({q["tool"] for q in qs}, {"notion-query-data-sources", "notion-search"})

    def test_the_tests_file_has_the_five_and_one_recurring_test(self):
        self.assertEqual([t["id"] for t in SPEC["tests"]], ["T1", "T2", "T3", "T4", "T5", "CANARY"])
        self.assertTrue(BY_ID["CANARY"]["recurring_test"])
        self.assertIn("RECURRING TEST", BY_ID["CANARY"]["label"])
        for t in SPEC["tests"]:
            for key in ("id", "error_rows", "owner_order", "question", "kind", "pass_when"):
                self.assertIn(key, t)

    def test_a_broken_tests_file_cannot_run(self):
        path = os.path.join(self.tmp, "bad.json")
        with open(path, "w") as fh:
            fh.write('{"tests": [{"id": "T1"}]}')
        with self.assertRaises(runner.CannotRun):
            runner.load_tests(path)


class Verdicts(Base):
    def judge(self, tid="T1", files=None):
        return runner.judge(BY_ID[tid], SPEC, self.answers, NOW, files)

    def test_zero_is_a_pass_with_the_number(self):
        self.put("T1.json", counted("T1", 0))
        self.assertEqual(self.judge()[:2], (runner.PASS, 0))

    def test_more_than_the_rule_is_a_fail_with_the_number(self):
        self.put("T1.json", counted("T1", 57, limit=5))
        self.assertEqual(self.judge()[:2], (runner.FAIL, 57))

    def not_read(self, data=None, raw=None, at=NOW, mtime=NOW):
        if data is not None or raw is not None:
            self.put("T1.json", data, mtime, raw)
        verdict, n, why = self.judge()
        self.assertEqual((verdict, n), (runner.NOT_READ, None))
        return why

    def test_missing_answer_is_not_read(self):
        self.assertIn("missing", self.not_read())

    def test_answer_that_is_not_json_is_not_read(self):
        self.not_read(raw="Here are the rows you asked for: none")

    def test_empty_answer_is_not_read_never_a_pass(self):
        self.not_read({"results": [], "has_more": False})
        self.not_read({})
        self.not_read([])

    def test_cut_short_by_has_more_is_not_read(self):
        data = counted("T1", 0)
        data["has_more"] = True
        self.assertIn("cut short", self.not_read(data))
        del data["has_more"]
        self.not_read(data)

    def test_fewer_rows_than_the_count_is_not_read(self):
        data = counted("T1", 4, limit=5)
        data["results"].pop()
        self.assertIn("cut short", self.not_read(data))

    def test_old_answer_is_not_read(self):
        self.assertIn("old", self.not_read(counted("T1", 0, at=NOW - dt.timedelta(minutes=16))))

    def test_old_file_with_a_fresh_looking_time_inside_is_not_read(self):
        self.assertIn("old", self.not_read(counted("T1", 0), mtime=NOW - dt.timedelta(minutes=21)))

    def test_answer_from_the_future_is_not_read(self):
        self.not_read(counted("T1", 0, at=NOW + dt.timedelta(minutes=2)))

    def test_answer_for_another_test_is_not_read(self):
        self.assertIn("another test", self.not_read(counted("T5", 0)))

    def test_no_count_line_or_two_count_lines_is_not_read(self):
        data = counted("T1", 1)
        self.not_read({"results": data["results"][1:], "has_more": False})
        self.not_read({"results": [data["results"][0]] * 2, "has_more": False})

    def test_odd_number_is_not_read(self):
        for n in ("0", None, -1, 1.5, True):
            data = counted("T1", 0)
            data["results"][0]["n"] = n
            self.not_read(data)

    def test_repeated_row_other_column_or_odd_time_is_not_read(self):
        self.not_read(counted("T1", 2, rows=[(5, "x"), (5, "x")]))
        data = counted("T1", 0)
        data["results"][0]["extra"] = 1
        self.not_read(data)
        data = counted("T1", 0)
        data["results"][0]["read_at"] = "just now"
        self.not_read(data)

    def test_reasons_and_history_hold_no_row_text(self):
        lines = self.go(t1=3, t2=2, t5=1)
        with open(runner.history_path(self.state), encoding="utf-8") as fh:
            text = "\n".join(lines) + fh.read()
        self.assertNotIn("Made-up agent\"", text.replace("Doing, Made-up agent", ""))
        self.assertNotIn("made-up text", text)
        text.encode("ascii")


class TestTwoLinks(Base):
    def run_t2(self, results):
        rows = [(9000 - i, "") for i in range(len(results))]
        self.put("T2.json", counted("T2", len(results), rows=rows))
        self.put("T2-rows.json", {"results": [{"Order ID": str(9000 - i), "Result": r}
                                              for i, r in enumerate(results)], "has_more": False})
        return runner.judge(BY_ID["T2"], SPEC, self.answers, NOW)

    def test_a_link_notion_shows_as_a_mention_is_a_link(self):
        mention = 'Done, see <mention-page url="https://www.notion.so/' + "c" * 32 + '">the page</mention-page>'
        self.assertEqual(self.run_t2([mention])[:2], (runner.PASS, 0))

    def test_markdown_link_and_notion_page_id_are_links(self):
        self.assertEqual(self.run_t2(["Proof: [the page](https://notion.example/x)", "proof is page " + "d" * 32])[0], runner.PASS)
        self.assertEqual(self.run_t2(["Proof: <mention url=\"notion://page/1\"/>"])[0], runner.PASS)

    def test_no_link_at_all_is_flagged_and_counted(self):
        verdict, n, why = self.run_t2(["all done, trust me", "Done, see <mention-page url=\"https://x.example/a\"/>", None])
        self.assertEqual((verdict, n), (runner.FAIL, 2))
        self.assertIn("2 of 3", why)

    def test_second_read_missing_or_different_is_not_read(self):
        self.put("T2.json", counted("T2", 1, rows=[(9000, "")]))
        self.assertEqual(runner.judge(BY_ID["T2"], SPEC, self.answers, NOW)[0], runner.NOT_READ)
        self.put("T2-rows.json", {"results": [{"Order ID": "8999", "Result": "x"}], "has_more": False})
        self.assertEqual(runner.judge(BY_ID["T2"], SPEC, self.answers, NOW)[0], runner.NOT_READ)
        self.put("T2-rows.json", {"results": [{"Order ID": "9000", "Result": "x"}], "has_more": True})
        self.assertEqual(runner.judge(BY_ID["T2"], SPEC, self.answers, NOW)[0], runner.NOT_READ)

    def test_no_candidates_passes_without_the_second_read(self):
        self.put("T2.json", counted("T2", 0))
        self.assertEqual(runner.judge(BY_ID["T2"], SPEC, self.answers, NOW)[:2], (runner.PASS, 0))


class TestThreeLivePages(Base):
    def run_t3(self, ages_hours, drop=0):
        pages = BY_ID["T3"]["pages"][drop:]
        found = [{"id": "%s-%s-%s-%s-%s" % (p["id"][:8], p["id"][8:12], p["id"][12:16], p["id"][16:20], p["id"][20:]),
                  "timestamp": (NOW - dt.timedelta(hours=a)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
                 for p, a in zip(pages, ages_hours)]
        found.append({"id": "e" * 32, "timestamp": "2020-01-01T00:00:00.000Z"})
        self.put("T3.json", {"results": found})
        return runner.judge(BY_ID["T3"], SPEC, self.answers, NOW)

    def test_all_fresh_passes(self):
        self.assertEqual(self.run_t3([1, 5, 23])[:2], (runner.PASS, 0))

    def test_stale_pages_are_counted(self):
        self.assertEqual(self.run_t3([1, 25, 300])[:2], (runner.FAIL, 2))

    def test_a_listed_page_missing_from_the_answer_is_not_read(self):
        self.assertEqual(self.run_t3([1, 1], drop=1)[0], runner.NOT_READ)

    def test_no_edit_time_is_not_read(self):
        self.put("T3.json", {"results": [{"id": p["id"]} for p in BY_ID["T3"]["pages"]]})
        self.assertEqual(runner.judge(BY_ID["T3"], SPEC, self.answers, NOW)[0], runner.NOT_READ)


class TestFourNames(Base):
    def run_t4(self, **kw):
        return runner.judge(BY_ID["T4"], SPEC, self.answers, NOW, self.orca(**kw))

    def test_every_name_right_passes(self):
        self.assertEqual(self.run_t4(tabs=("Desktop: lead", "* Desktop: builder"),
                                     lanes=(("Desktop: lane", False), ("(d43) old lane", False)))[:2], (runner.PASS, 0))

    def test_wrong_names_are_counted_and_archived_lanes_left_out(self):
        verdict, n, why = self.run_t4(tabs=("Desktop: lead", "claude", "Mac: stray", ""),
                                      lanes=(("master", False), ("worker-2", True), ("Desktop: ok", False)))
        self.assertEqual((verdict, n), (runner.FAIL, 4))
        self.assertIn("tabs 3 of 4", why)
        self.assertIn("lanes 1 of 2", why)
        self.assertIn("1 start with the other machine", why)

    def test_a_cut_short_or_failed_list_is_not_read(self):
        self.assertEqual(self.run_t4(truncated=True)[0], runner.NOT_READ)
        files = self.orca()
        with open(files["terminals"], "w") as fh:
            fh.write('{"ok": false}')
        self.assertEqual(runner.judge(BY_ID["T4"], SPEC, self.answers, NOW, files)[0], runner.NOT_READ)
        files["terminals"] = os.path.join(self.tmp, "nothing.json")
        self.assertEqual(runner.judge(BY_ID["T4"], SPEC, self.answers, NOW, files)[0], runner.NOT_READ)

    def test_on_the_mac_the_mac_name_is_the_right_one(self):
        os.environ["ZAO_MACHINE"] = "mac"
        self.assertEqual(self.run_t4(tabs=("Mac: lead",), lanes=(("Mac: lane", False),))[0], runner.PASS)
        self.assertEqual(self.run_t4()[0], runner.FAIL)


class Rules(unittest.TestCase):
    """step() alone: one made-up result at a time."""

    def feed(self, seq):
        st, out = {}, []
        for hours, verdict in seq:
            out.append(runner.step(st, verdict, NOW + dt.timedelta(hours=hours)))
        return st, out

    def test_first_fail_opens_once(self):
        _, out = self.feed([(0, "FAIL"), (1, "FAIL"), (2, "FAIL")])
        self.assertEqual(out, [["opened"], [], []])

    def test_still_failing_after_24_hours_tells_zaal_once(self):
        _, out = self.feed([(0, "FAIL"), (23, "FAIL"), (24, "FAIL"), (25, "FAIL"), (60, "FAIL")])
        self.assertEqual(out, [["opened"], [], ["still_failing_24h"], [], []])

    def test_solved_needs_two_passes_20_hours_apart(self):
        st, out = self.feed([(0, "FAIL"), (1, "PASS"), (2, "PASS"), (20, "PASS"), (21, "PASS"), (22, "PASS")])
        self.assertEqual(out, [["opened"], ["first_pass"], [], [], ["solved"], []])
        self.assertEqual(st["phase"], "solved")

    def test_a_fail_between_starts_the_20_hours_again(self):
        st, out = self.feed([(0, "PASS"), (10, "FAIL"), (11, "PASS"), (21, "PASS"), (30, "PASS"), (31, "PASS")])
        self.assertEqual(out, [["first_pass"], ["reopened"], ["first_pass"], [], [], ["solved"]])

    def test_a_later_fail_reopens_a_solved_test(self):
        st, out = self.feed([(0, "PASS"), (20, "PASS"), (40, "FAIL"), (64, "FAIL")])
        self.assertEqual(out, [["first_pass"], ["solved"], ["reopened"], ["still_failing_24h"]])
        self.assertEqual(st["phase"], "failing")

    def test_not_read_is_never_a_pass_and_never_a_fail(self):
        st, out = self.feed([(0, "PASS"), (20, "NOT READ"), (40, "NOT READ")])
        self.assertEqual(st["phase"], "passing")
        st, out = self.feed([(0, "NOT READ"), (20, "NOT READ")])
        self.assertIsNone(st.get("phase"))
        st, out = self.feed([(0, "FAIL"), (1, "NOT READ"), (2, "FAIL")])
        self.assertEqual(out[2], [])

    def test_not_read_for_2_hours_is_told_once(self):
        _, out = self.feed([(0, "NOT READ"), (1, "NOT READ"), (2, "NOT READ"), (3, "NOT READ"), (4, "PASS"), (5, "NOT READ")])
        self.assertEqual(out, [[], [], ["not_read_2h"], [], ["first_pass"], []])


class WholeRuns(Base):
    def test_one_run_prints_time_number_and_a_summary(self):
        lines = self.go(t1=3)
        self.assertEqual(self.results(lines), {"T1": "FAIL", "T2": "PASS", "T3": "PASS", "T4": "PASS", "T5": "PASS", "CANARY": "FAIL"})
        self.assertIn("RESULT | T1 | FAIL | 3 | 3 found | 2026-12-24T12:08:00Z", lines)
        self.assertIn("SUMMARY | pass 4 | fail 1 | not read 0 | no test 0", lines)

    def test_a_fail_prints_one_note_for_the_owning_order_and_not_again_next_hour(self):
        notes = self.back(self.go(t1=3), "ORDER-NOTE")
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("ORDER-NOTE | ORD-2234 | [error loop T1] "))
        self.assertEqual(self.back(self.go(NOW + H, t1=3), "ORDER-NOTE"), [])

    def test_the_made_up_test_never_gets_a_note_or_a_check_line(self):
        lines = self.go()
        self.assertFalse([l for l in self.back(lines, "ORDER-NOTE") + self.back(lines, "CHECK-FIELD") if "CANARY" in l])
        self.assertEqual(self.back(lines, "ZAAL"), [])

    def test_every_error_row_of_a_test_gets_a_check_line_each_run(self):
        lines = self.go(t1=3)
        checks = self.back(lines, "CHECK-FIELD")
        for row in BY_ID["T1"]["error_rows"]:
            self.assertTrue(any(l.startswith("CHECK-FIELD | %s | [error loop T1] FAIL 3 " % row) for l in checks))
        self.assertTrue(any("[error loop T4] PASS 0 " in l for l in checks))

    def test_still_failing_after_24_hours_prints_one_message_for_zaal_once(self):
        self.go(t5=2)
        for h in range(1, 24):
            self.assertEqual(self.back(self.go(NOW + h * H, t5=2), "ZAAL"), [])
        told = self.back(self.go(NOW + 24 * H, t5=2), "ZAAL")
        self.assertEqual(len(told), 1)
        self.assertIn("[error loop T5] still failing after 24.0 hours", told[0])
        self.assertIn("ORD-2234 is at Doing, Made-up agent", told[0])
        self.assertEqual(self.back(self.go(NOW + 25 * H, t5=2), "ZAAL"), [])

    def test_solved_after_two_passes_20_hours_apart_then_a_fail_reopens(self):
        self.go(t1=1)
        self.go(NOW + 1 * H)
        self.assertFalse([l for l in self.go(NOW + 2 * H) if "SOLVED" in l])
        solved = [l for l in self.go(NOW + 21 * H) if "SOLVED" in l and "T1" in l]
        self.assertEqual(len(solved), len(BY_ID["T1"]["error_rows"]))
        self.assertTrue(all(l.startswith("CHECK-FIELD | ") for l in solved))
        notes = self.back(self.go(NOW + 22 * H, t1=2), "ORDER-NOTE")
        self.assertEqual(len(notes), 1)
        self.assertIn("REOPENED", notes[0])

    def test_a_not_read_test_shows_in_its_check_line_as_not_a_pass(self):
        lines = self.go(skip=("T5.json",))
        self.assertEqual(self.results(lines)["T5"], "NOT READ")
        self.assertTrue(any("[error loop T5] NOT READ at" in l and "Not a pass" in l for l in self.back(lines, "CHECK-FIELD")))
        self.assertIn("SUMMARY | pass 4 | fail 0 | not read 1 | no test 0", lines)

    def test_made_up_test_passing_means_the_loop_is_down_told_once(self):
        self.go()
        lines = self.go(NOW + H, canary=0)
        told = self.back(lines, "ZAAL")
        self.assertEqual(len(told), 1)
        self.assertIn("the loop is down", told[0])
        self.assertIn("PASS", told[0])
        self.assertEqual(self.back(self.go(NOW + 2 * H, canary=0), "ZAAL"), [])
        self.go(NOW + 3 * H)
        self.assertEqual(len(self.back(self.go(NOW + 4 * H, canary=0), "ZAAL")), 1)

    def test_made_up_test_missing_means_the_loop_is_down_even_on_the_first_run(self):
        told = self.back(self.go(skip=("CANARY.json",)), "ZAAL")
        self.assertEqual(len(told), 1)
        self.assertIn("the loop is down", told[0])
        self.assertIn("NOT READ", told[0])

    def test_a_gap_of_more_than_2_hours_prints_the_loop_is_down(self):
        self.go()
        self.assertEqual(self.back(self.go(NOW + 2 * H), "ZAAL"), [])
        told = self.back(self.go(NOW + 5 * H), "ZAAL")
        self.assertEqual(len(told), 1)
        self.assertIn("the loop is down: no result was written for 3.0 hours", told[0])

    def test_one_test_not_read_for_2_hours_prints_one_message(self):
        self.go(skip=("T5.json",))
        self.assertEqual(self.back(self.go(NOW + H, skip=("T5.json",)), "ZAAL"), [])
        told = self.back(self.go(NOW + 2 * H, skip=("T5.json",)), "ZAAL")
        self.assertEqual(len(told), 1)
        self.assertIn("[error loop T5] the loop is down for this test", told[0])
        self.assertEqual(self.back(self.go(NOW + 3 * H, skip=("T5.json",)), "ZAAL"), [])

    def test_level_5_error_with_no_test_shows_as_failing_no_test(self):
        covered = BY_ID["T4"]["error_rows"][0]
        lines = self.go(errors=[(ROW_A, "7"), (covered, "10"), (ROW_B, "10")])
        self.assertIn("FAILING: no test | %s | level 10" % ROW_B, lines)
        self.assertIn("FAILING: no test | %s | level 7" % ROW_A, lines)
        self.assertFalse([l for l in lines if l.startswith("FAILING: no test | " + covered)])
        self.assertIn("SUMMARY | pass 5 | fail 0 | not read 0 | no test 2", lines)
        self.assertEqual(len([l for l in self.back(lines, "CHECK-FIELD") if "FAILING: no test" in l]), 2)

    def test_no_test_is_written_back_once_per_row_and_five_a_run_but_always_shown(self):
        errors = [("%032x" % i, "6") for i in range(1, 9)]
        first = self.go(errors=errors)
        self.assertEqual(len([l for l in first if l.startswith("FAILING: no test | ")]), 8)
        self.assertEqual(len([l for l in self.back(first, "CHECK-FIELD") if "no test" in l]), 5)
        second = self.go(NOW + H, errors=errors)
        self.assertEqual(len([l for l in second if l.startswith("FAILING: no test | ")]), 8)
        self.assertEqual(len([l for l in self.back(second, "CHECK-FIELD") if "no test" in l]), 3)
        third = self.go(NOW + 2 * H, errors=errors)
        self.assertEqual(len([l for l in self.back(third, "CHECK-FIELD") if "no test" in l]), 0)

    def test_an_unread_error_list_says_not_read_and_never_zero(self):
        lines = self.go(skip=("errors.json",))
        self.assertIn("SUMMARY | pass 5 | fail 0 | not read 0 | no test NOT READ", lines)

    def test_history_is_one_line_per_test_per_run_and_a_bad_line_is_skipped(self):
        self.go()
        with open(runner.history_path(self.state), "a") as fh:
            fh.write("not json\n")
        lines = self.go(NOW + H)
        self.assertTrue(any("1 history lines could not be read" in l for l in lines))
        items, bad = runner.read_history(self.state)
        self.assertEqual(bad, 1)
        self.assertEqual(len([i for i in items if i.get("test")]), 12)
        self.assertEqual([i["run"] for i in items if i.get("kind") == "run"], [1, 2])

    def test_state_folder_inside_a_git_repo_is_refused(self):
        with self.assertRaises(runner.CannotRun):
            runner.run(SPEC, self.answers, os.path.join(HERE, "state"), NOW, self.orca(), lambda s: None)
        self.assertFalse(os.path.exists(os.path.join(HERE, "state")))
        self.assertEqual(runner.main(["run", "--answers", self.answers, "--state", os.path.join(HERE, "state")]), 2)


class Watchdog(Base):
    def dog(self, now):
        lines = []
        return runner.watchdog(SPEC, self.state, now, lines.append), " ".join(lines)

    def test_no_history_is_down(self):
        code, text = self.dog(NOW)
        self.assertEqual(code, 2)
        self.assertIn("the loop is down", text)

    def test_fresh_result_with_the_made_up_test_failing_is_fine(self):
        self.go()
        self.assertEqual(self.dog(NOW + H)[0], 0)
        self.assertEqual(self.dog(NOW + 2 * H)[0], 0)

    def test_no_result_for_2_hours_is_down(self):
        self.go()
        code, text = self.dog(NOW + 2 * H + dt.timedelta(minutes=1))
        self.assertEqual(code, 2)
        self.assertIn("the loop is down: no result for 2.0 hours", text)

    def test_made_up_test_not_failing_is_down(self):
        self.go(canary=0)
        self.assertEqual(self.dog(NOW + H)[0], 2)
        self.go(NOW + H, skip=("CANARY.json",))
        self.assertEqual(self.dog(NOW + H)[0], 2)
        self.go(NOW + 2 * H)
        self.assertEqual(self.dog(NOW + 2 * H)[0], 0)

    def test_watchdog_from_the_command_line(self):
        self.go()
        self.assertEqual(runner.main(["watchdog", "--state", self.state, "--now", runner.stamp(NOW + H)]), 0)
        self.assertEqual(runner.main(["watchdog", "--state", self.state, "--now", runner.stamp(NOW + 9 * H)]), 2)


if __name__ == "__main__":
    unittest.main()
