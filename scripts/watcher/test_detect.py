#!/usr/bin/env python3
"""Tests for scripts/watcher/detect. Standard library only.

Run from the repo root:  python3 scripts/watcher/test_detect.py

No test calls the real orca, pmset or the network: every command goes through
a fake runner, and screens come from fixtures/ (real captures, redacted) or
from the synthetic samples below, which are labelled as synthetic.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")


def _load():
    loader = importlib.machinery.SourceFileLoader("detect", os.path.join(HERE, "detect"))
    spec = importlib.util.spec_from_loader("detect", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


D = _load()
NOW = 1_800_000_000.0
TH = dict(D.DEFAULTS)


def fixture_text(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def screen(name):
    return D.parse_screen(fixture_text(name))[0]


# SYNTHETIC, not captured from a live pane: written from the known wording of
# the Claude Code permission dialog and the Codex command approval dialog.
SYN_CLAUDE_PERMISSION = [
    "⏺ Bash(rm -r build)",
    "────────────────────────────────────────────────────────────",
    " Bash command",
    "   rm -r build",
    "   Remove the build folder",
    " Do you want to proceed?",
    " ❯ 1. Yes",
    "   2. Yes, and don't ask again for rm commands in this folder",
    "   3. No, and tell Claude what to do differently (esc)",
]
SYN_CODEX_APPROVAL = [
    "• I need to create the file.",
    "  Would you like to run the following command?",
    "  $ touch probe-b.txt",
    "› 1. Yes, proceed (y)",
    "  2. Yes, and don't ask again for this command (a)",
    "  3. No, and tell Codex what to do differently (esc)",
    "  Press enter to confirm or esc to cancel",
]
SYN_YES_NO = ["$ ./deploy.sh", "This will overwrite the build folder.", "Continue? [y/N] "]
IDLE = ["$ make test", "ok 12 tests", "user@host repo %"]


def pane(pid="term_a", title="job a", cwd="/w/a", agent="claude", lines=None, **kw):
    p = {"id": pid, "title": title, "cwd": cwd, "agent": agent, "orphaned": False,
         "connected": True, "screen": list(IDLE if lines is None else lines)}
    p.update(kw)
    return p


def run_eval(panes, prev=None, battery="AC", now=NOW, th=None):
    return D.evaluate(panes, prev or {}, now, th or TH, battery)


def kinds(flags):
    return sorted(f["flag"] for f in flags)


def state_after(panes, at, battery="AC"):
    """The state a run at time `at` leaves behind, starting from no state."""
    return run_eval(panes, None, battery, now=at)[1]


class ParseTests(unittest.TestCase):
    def test_list_fixture(self):
        panes, omitted = D.parse_list(fixture_text("terminal_list.json"))
        self.assertEqual(len(panes), 5)
        first = panes[0]
        self.assertTrue(first["id"].startswith("term_"))
        self.assertEqual(first["title"], "Mac orchestrator schedules and ORD-1776 resume")
        self.assertEqual(first["cwd"], "/Users/user/orca/workspaces/zorca/zorca")
        self.assertEqual(first["agent"], "claude")
        self.assertEqual([p["agent"] for p in panes].count(None), 1)
        self.assertEqual(sum(1 for p in panes if p["orphaned"]), 1)
        self.assertEqual(omitted, ["--environment desktop"])

    def test_list_unreadable(self):
        for bad in ("", "not json", "[]", '{"ok": false, "error": "x"}',
                    '{"ok": true, "result": {}}',
                    '{"ok": true, "result": {"terminals": [{"title": "no handle"}]}}'):
            with self.assertRaises(D.CannotRun, msg=bad):
                D.parse_list(bad)

    def test_list_truncated_is_not_a_full_read(self):
        doc = json.loads(fixture_text("terminal_list.json"))
        doc["result"]["truncated"] = True
        with self.assertRaises(D.CannotRun):
            D.parse_list(json.dumps(doc))

    def test_screen_fixture(self):
        lines, source = D.parse_screen(fixture_text("screen_codex_idle.json"))
        self.assertEqual(source, "screen")
        self.assertEqual(lines[-1], "  ? for shortcuts")

    def test_screen_unreadable(self):
        for bad in ("", "nope", '{"ok": true, "result": {"terminal": {}}}', '{"ok": false}'):
            with self.assertRaises(D.CannotRun, msg=bad):
                D.parse_screen(bad)


class PromptMatcherTests(unittest.TestCase):
    def test_real_claude_question(self):
        got = D.find_prompt(screen("screen_claude_question.json"))
        self.assertIsNotNone(got)
        self.assertEqual(got["kind"], "claude_question")
        self.assertIn("Should the probe continue?", got["text"])

    def test_real_codex_trust(self):
        got = D.find_prompt(screen("screen_codex_trust.json"))
        self.assertIsNotNone(got)
        self.assertEqual(got["kind"], "codex_trust")

    def test_synthetic_claude_permission(self):
        got = D.find_prompt(SYN_CLAUDE_PERMISSION)
        self.assertEqual(got["kind"], "claude_permission")

    def test_synthetic_codex_approval(self):
        got = D.find_prompt(SYN_CODEX_APPROVAL)
        self.assertEqual(got["kind"], "codex_approval")

    def test_yes_no(self):
        self.assertEqual(D.find_prompt(SYN_YES_NO)["kind"], "yes_no")
        self.assertEqual(D.find_prompt(["Proceed (y/n)?"])["kind"], "yes_no")

    def test_real_screens_without_a_prompt(self):
        for name in ("screen_claude_working.json", "screen_claude_idle.json",
                     "screen_codex_idle.json", "screen_codex_working.json"):
            self.assertIsNone(D.find_prompt(screen(name)), name)

    def test_empty_and_plain(self):
        self.assertIsNone(D.find_prompt([]))
        self.assertIsNone(D.find_prompt(IDLE))

    def test_answered_prompt_above_an_idle_input_box_is_not_a_prompt(self):
        lines = SYN_CODEX_APPROVAL + ["• Ran touch probe-b.txt", "› Ask Codex to do anything",
                                      "  ? for shortcuts"]
        self.assertIsNone(D.find_prompt(lines))
        lines = SYN_CLAUDE_PERMISSION + screen("screen_claude_idle.json")
        self.assertIsNone(D.find_prompt(lines))

    def test_numbered_list_in_prose_is_not_a_prompt(self):
        lines = ["⏺ The plan:", "  1. Read the file", "  2. Change it", "  3. Run the tests",
                 "Does that look right?"] + screen("screen_claude_idle.json")
        self.assertIsNone(D.find_prompt(lines))

    def test_y_n_mentioned_mid_screen_is_not_a_prompt(self):
        self.assertIsNone(D.find_prompt(["Continue? [y/N] y", "done", "user@host repo %"]))


class ApprovalWaitTests(unittest.TestCase):
    def setUp(self):
        self.panes = [pane(lines=screen("screen_claude_question.json"))]

    def test_first_run_reports_zero_and_no_flag(self):
        flags, _, summ = run_eval(self.panes)
        self.assertEqual(flags, [])
        self.assertEqual(summ[0]["prompt"], "claude_question")
        self.assertEqual(summ[0]["prompt_min"], 0)

    def test_exactly_five_minutes_is_not_over(self):
        prev = state_after(self.panes, NOW - 300)
        self.assertEqual(run_eval(self.panes, prev)[0], [])

    def test_just_over_five_minutes_flags(self):
        prev = state_after(self.panes, NOW - 301)
        flags = run_eval(self.panes, prev)[0]
        self.assertEqual(kinds(flags), ["APPROVAL_WAIT"])
        f = flags[0]
        self.assertEqual((f["pane_id"], f["title"]), ("term_a", "job a"))
        self.assertAlmostEqual(f["minutes"], 5.0, places=1)
        self.assertIn("claude_question", f["what"])

    def test_no_prompt_no_flag_however_old(self):
        panes = [pane(lines=screen("screen_codex_idle.json"))]
        prev = state_after(panes, NOW - 3600)
        self.assertNotIn("APPROVAL_WAIT", kinds(run_eval(panes, prev)[0]))

    def test_a_different_prompt_restarts_the_clock(self):
        prev = state_after(self.panes, NOW - 3600)
        other = [pane(lines=SYN_CLAUDE_PERMISSION)]
        self.assertEqual(run_eval(other, prev)[0], [])

    def test_threshold_is_a_setting(self):
        prev = state_after(self.panes, NOW - 120)
        th = dict(TH, approval_min=1)
        self.assertEqual(kinds(run_eval(self.panes, prev, th=th)[0]), ["APPROVAL_WAIT"])


class NoOutputTests(unittest.TestCase):
    def setUp(self):
        self.panes = [pane(lines=screen("screen_codex_idle.json"), agent="codex")]

    def test_first_run_reports_zero_and_no_flag(self):
        flags, state, summ = run_eval(self.panes)
        self.assertEqual(flags, [])
        self.assertEqual(summ[0]["unchanged_min"], 0)
        self.assertEqual(state["panes"]["term_a"]["since"], NOW)

    def test_exactly_seventy_minutes_is_not_over(self):
        prev = state_after(self.panes, NOW - 70 * 60)
        self.assertEqual(run_eval(self.panes, prev)[0], [])

    def test_just_over_seventy_minutes_flags(self):
        prev = state_after(self.panes, NOW - 70 * 60 - 1)
        flags = run_eval(self.panes, prev)[0]
        self.assertEqual(kinds(flags), ["NO_OUTPUT"])
        self.assertAlmostEqual(flags[0]["minutes"], 70.0, places=1)

    def test_a_changed_screen_restarts_the_clock(self):
        prev = state_after(self.panes, NOW - 9000)
        changed = [pane(lines=screen("screen_codex_working.json"), agent="codex")]
        flags, state, _ = run_eval(changed, prev)
        self.assertEqual(flags, [])
        self.assertEqual(state["panes"]["term_a"]["since"], NOW)

    def test_claude_status_line_repaint_is_not_output(self):
        idle = screen("screen_claude_idle.json")
        prev = state_after([pane(lines=idle)], NOW - 9000)
        repainted = [l.replace("load 3.2 ok | 4 idle", "load 5.9 ok | 1 idle") for l in idle]
        self.assertNotEqual(repainted, idle)
        self.assertEqual(kinds(run_eval([pane(lines=repainted)], prev)[0]), ["NO_OUTPUT"])

    def test_a_pane_first_seen_later_starts_at_zero(self):
        prev = state_after(self.panes, NOW - 9000)
        both = self.panes + [pane("term_new", "new job", "/w/new")]
        flags, _, summ = run_eval(both, prev)
        self.assertEqual([f["pane_id"] for f in flags], ["term_a"])
        self.assertEqual(summ[1]["unchanged_min"], 0)

    def test_closed_panes_leave_the_state(self):
        prev = state_after(self.panes + [pane("term_gone")], NOW - 60)
        self.assertEqual(sorted(run_eval(self.panes, prev)[1]["panes"]), ["term_a"])


class OldChildTests(unittest.TestCase):
    # SYNTHETIC rows: no live pane showed a child older than two hours at capture time.
    def test_old_background_shell_flags(self):
        lines = IDLE + ["  background shell: npm run dev (running 2h 1m)"]
        flags = run_eval([pane(lines=lines)])[0]
        self.assertEqual(kinds(flags), ["OLD_CHILD"])
        self.assertEqual(flags[0]["minutes"], 121)

    def test_old_subagent_flags_on_a_first_run(self):
        lines = IDLE + ["  ⏺ Agent(review the diff) running · 3h 12m"]
        self.assertEqual(kinds(run_eval([pane(lines=lines)])[0]), ["OLD_CHILD"])

    def test_exactly_two_hours_is_not_over(self):
        lines = IDLE + ["  background shell: npm run dev (running 2h 0m)"]
        self.assertEqual(run_eval([pane(lines=lines)])[0], [])

    def test_young_child_and_turn_timers_do_not_flag(self):
        lines = IDLE + ["  background shell: npm run dev (running 14m 2s)"]
        self.assertEqual(run_eval([pane(lines=lines)])[0], [])
        for name in ("screen_codex_working.json", "screen_claude_working.json"):
            self.assertEqual(D.old_children(screen(name), 0), [], name)

    def test_prose_about_hours_does_not_flag(self):
        lines = ["⏺ The migration took 3h 20m last time, so plan for it."] + IDLE
        self.assertEqual(run_eval([pane(lines=lines)])[0], [])


class DuplicateJobTests(unittest.TestCase):
    def test_same_folder_flags_once_for_the_group(self):
        panes = [pane("term_a", "job a", "/w/x"), pane("term_b", "job b", "/w/x", agent="codex")]
        flags = run_eval(panes)[0]
        self.assertEqual(kinds(flags), ["DUPLICATE_JOB"])
        self.assertEqual(flags[0]["pane_id"], "term_a")
        self.assertEqual(flags[0]["other_panes"], ["term_b"])
        self.assertIn("/w/x", flags[0]["what"])
        self.assertEqual(flags[0]["minutes"], 0)

    def test_same_title_flags_ignoring_the_spinner(self):
        panes = [pane("term_a", "⠇ Send task status | lane", "/w/x"),
                 pane("term_b", "Send task status | lane", "/w/y")]
        flags = run_eval(panes)[0]
        self.assertEqual(kinds(flags), ["DUPLICATE_JOB"])
        self.assertIn("title", flags[0]["what"])

    def test_duration_grows_across_runs(self):
        panes = [pane("term_a", "job a", "/w/x"), pane("term_b", "job b", "/w/x")]
        prev = state_after(panes, NOW - 600)
        self.assertEqual(run_eval(panes, prev)[0][0]["minutes"], 10)

    def test_different_folders_and_titles_do_not_flag(self):
        panes = [pane("term_a", "job a", "/w/x"), pane("term_b", "job b", "/w/y")]
        self.assertEqual(run_eval(panes)[0], [])

    def test_an_agent_and_a_plain_shell_in_one_folder_do_not_flag(self):
        panes = [pane("term_a", "job a", "/w/x"), pane("term_b", "zsh", "/w/x", agent=None)]
        self.assertEqual(run_eval(panes)[0], [])

    def test_orphaned_panes_are_not_counted(self):
        panes = [pane("term_a", "job a", "/w/x"), pane("term_b", "job b", "/w/x", orphaned=True)]
        self.assertEqual(run_eval(panes)[0], [])

    def test_the_real_list_has_no_duplicates(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        for p in panes:
            p["screen"] = list(IDLE)
        self.assertEqual(run_eval(panes)[0], [])


class ContextHighTests(unittest.TestCase):
    def test_real_status_line_is_read(self):
        self.assertEqual(D.context_pct(screen("screen_claude_idle.json")), 29)
        self.assertEqual(D.context_pct(screen("screen_claude_working.json")), 35)

    def test_over_eighty_flags(self):
        lines = [l.replace("ctx 29%", "ctx 81%") for l in screen("screen_claude_idle.json")]
        flags = run_eval([pane(lines=lines)])[0]
        self.assertEqual(kinds(flags), ["CONTEXT_HIGH"])
        self.assertIn("81", flags[0]["what"])

    def test_exactly_eighty_is_not_over(self):
        lines = [l.replace("ctx 29%", "ctx 80%") for l in screen("screen_claude_idle.json")]
        self.assertEqual(run_eval([pane(lines=lines)])[0], [])

    def test_context_left_wording_is_inverted(self):
        # SYNTHETIC wording, not captured live.
        self.assertEqual(D.context_pct(IDLE + ["  gpt · 15% context left"]), 85)
        self.assertEqual(D.context_pct(IDLE + ["Context left until auto-compact: 8%"]), 92)

    def test_no_status_line_is_unknown_not_zero(self):
        self.assertIsNone(D.context_pct(screen("screen_codex_idle.json")))
        self.assertIsNone(run_eval([pane()])[2][0]["context_pct"])

    def test_text_higher_up_the_screen_is_ignored(self):
        lines = ["⏺ the other pane showed ctx 95% an hour ago"] + ["line %d" % i for i in range(12)]
        self.assertIsNone(D.context_pct(lines))


class BatteryTests(unittest.TestCase):
    AC = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t99%; charged; 0:00 remaining present: true\n"
    BATT = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t71%; discharging; 3:10 remaining present: true\n"

    def test_parse(self):
        self.assertEqual(D.parse_battery(self.AC), "AC")
        self.assertEqual(D.parse_battery(self.BATT), "BATTERY")
        self.assertEqual(D.parse_battery(""), "UNKNOWN")
        self.assertEqual(D.parse_battery("something else"), "UNKNOWN")

    def test_other_systems_are_unknown_and_do_not_call_pmset(self):
        calls = []
        def run(argv, timeout):
            calls.append(argv)
            return 0, self.AC
        self.assertEqual(D.battery_state(run, "win32"), "UNKNOWN")
        self.assertEqual(D.battery_state(run, "linux"), "UNKNOWN")
        self.assertEqual(calls, [])

    def test_mac_reads_pmset_and_a_failure_is_unknown(self):
        self.assertEqual(D.battery_state(lambda a, timeout: (0, self.BATT), "darwin"), "BATTERY")
        self.assertEqual(D.battery_state(lambda a, timeout: (1, ""), "darwin"), "UNKNOWN")
        def boom(argv, timeout):
            raise OSError("no pmset")
        self.assertEqual(D.battery_state(boom, "darwin"), "UNKNOWN")

    def test_on_battery_flags(self):
        flags = run_eval([pane()], battery="BATTERY")[0]
        self.assertEqual(kinds(flags), ["ON_BATTERY"])
        self.assertIsNone(flags[0]["pane_id"])
        self.assertEqual(flags[0]["minutes"], 0)

    def test_on_battery_duration_grows(self):
        prev = state_after([pane()], NOW - 900, battery="BATTERY")
        self.assertEqual(run_eval([pane()], prev, battery="BATTERY")[0][0]["minutes"], 15)

    def test_ac_and_unknown_do_not_flag(self):
        self.assertEqual(run_eval([pane()], battery="AC")[0], [])
        self.assertEqual(run_eval([pane()], battery="UNKNOWN")[0], [])


class FakeOrca:
    """Stands in for the command runner. Records every command it is asked to run."""

    def __init__(self, list_out=None, screens=None, list_rc=0, read_rc=0, battery=BatteryTests.AC):
        self.list_out = fixture_text("terminal_list.json") if list_out is None else list_out
        self.screens = screens or {}
        self.default_screen = fixture_text("screen_codex_idle.json")
        self.list_rc, self.read_rc, self.battery = list_rc, read_rc, battery
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        if argv[0] == "pmset":
            return 0, self.battery
        if argv[1:3] == ["terminal", "list"]:
            return self.list_rc, self.list_out
        if argv[1:3] == ["terminal", "read"]:
            handle = argv[argv.index("--terminal") + 1]
            return self.read_rc, self.screens.get(handle, self.default_screen)
        raise AssertionError("unexpected command: %r" % (argv,))


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "nested", "state.json")

    def main(self, fake, extra=(), now=NOW, which=lambda n: "/fake/bin/" + n, platform="darwin"):
        out = io.StringIO()
        rc = D.main(["--state", self.state] + list(extra), run=fake, which=which,
                    now=lambda: now, platform=platform, out=out)
        return rc, out.getvalue()

    def test_clean_run_exits_zero_and_prints_one_json_document(self):
        rc, text = self.main(FakeOrca())
        doc = json.loads(text)
        self.assertEqual(rc, 0)
        self.assertEqual(doc["status"], "ok")
        self.assertEqual(doc["flags"], [])
        self.assertEqual(len(doc["panes"]), 5)
        self.assertEqual(doc["battery"], "AC")
        self.assertTrue(os.path.exists(self.state))

    def test_second_run_flags_and_exits_one(self):
        fake = FakeOrca()
        self.main(fake, now=NOW - 71 * 60)
        rc, text = self.main(fake)
        doc = json.loads(text)
        self.assertEqual(rc, 1)
        self.assertEqual(doc["status"], "flags")
        self.assertEqual({f["flag"] for f in doc["flags"]}, {"NO_OUTPUT"})
        self.assertEqual(len(doc["flags"]), 5)

    def test_orca_missing_exits_two(self):
        rc, text = self.main(FakeOrca(), which=lambda n: None)
        doc = json.loads(text)
        self.assertEqual(rc, 2)
        self.assertEqual(doc["status"], "unknown")
        self.assertTrue(doc["errors"])
        self.assertFalse(os.path.exists(self.state))

    def test_orca_failing_to_start_exits_two(self):
        def boom(argv, timeout):
            raise OSError("exec failed")
        rc, text = self.main(boom)
        self.assertEqual((rc, json.loads(text)["status"]), (2, "unknown"))

    def test_unreadable_list_output_exits_two(self):
        for fake in (FakeOrca(list_out="<html>not json"), FakeOrca(list_out=""),
                     FakeOrca(list_rc=1), FakeOrca(list_out='{"ok": false}')):
            rc, text = self.main(fake)
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(text)["status"], "unknown")

    def test_one_unreadable_screen_exits_two_and_keeps_found_flags(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        fake = FakeOrca(screens={panes[0]["id"]: "garbage"}, battery=BatteryTests.BATT)
        rc, text = self.main(fake)
        doc = json.loads(text)
        self.assertEqual(rc, 2)
        self.assertEqual(doc["status"], "unknown")
        self.assertIn(panes[0]["id"], doc["errors"][0])
        self.assertEqual([f["flag"] for f in doc["flags"]], ["ON_BATTERY"])

    def _stream_fallback(self, source):
        """A valid read of an idle pane whose source is not the rendered screen."""
        doc = json.loads(fixture_text("screen_codex_idle.json"))
        if source is None:
            del doc["result"]["terminal"]["source"]
        else:
            doc["result"]["terminal"]["source"] = source
        return json.dumps(doc)

    def test_output_stream_fallback_is_not_an_all_clear(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        target = panes[2]["id"]
        for source in ("screen-unavailable", "stream"):
            rc, text = self.main(FakeOrca(screens={target: self._stream_fallback(source)}))
            doc = json.loads(text)
            self.assertEqual(rc, 2, source)
            self.assertEqual(doc["status"], "unknown", source)
            self.assertEqual(len(doc["errors"]), 1, source)
            self.assertIn(target, doc["errors"][0])
            self.assertIn(source, doc["errors"][0])
            by_id = {p["pane_id"]: p for p in doc["panes"]}
            self.assertFalse(by_id[target]["read"], source)
            self.assertIsNone(by_id[target]["unchanged_min"], source)
            self.assertEqual(sum(1 for p in doc["panes"] if p["read"]), 4, source)

    def test_a_read_that_does_not_say_it_is_a_screen_is_not_an_all_clear(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        rc, text = self.main(FakeOrca(screens={panes[0]["id"]: self._stream_fallback(None)}))
        doc = json.loads(text)
        self.assertEqual((rc, doc["status"]), (2, "unknown"))
        self.assertIn(panes[0]["id"], doc["errors"][0])

    def test_output_stream_fallback_table_says_unknown(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        fake = FakeOrca(screens={panes[2]["id"]: self._stream_fallback("screen-unavailable")})
        rc, text = self.main(fake, extra=["--table"])
        self.assertEqual(rc, 2)
        self.assertIn("UNKNOWN", text)
        self.assertNotIn("no flags", text)
        self.assertIn("4 panes read", text)

    def test_output_stream_fallback_raises_no_screen_flag_and_keeps_the_clock(self):
        panes, _ = D.parse_list(fixture_text("terminal_list.json"))
        target = panes[2]["id"]
        self.main(FakeOrca(), now=NOW - 71 * 60)
        with open(self.state) as f:
            before = json.load(f)["panes"][target]
        # the stream text ends in a y/n question; read as a screen it would be a prompt
        doc = json.loads(self._stream_fallback("screen-unavailable"))
        doc["result"]["terminal"]["tail"] = ["Continue? [y/N] "]
        rc, text = self.main(FakeOrca(screens={target: json.dumps(doc)}))
        out = json.loads(text)
        self.assertEqual(rc, 2)
        self.assertEqual([f["pane_id"] for f in out["flags"] if f["pane_id"] == target], [])
        self.assertEqual(len(out["flags"]), 4)
        with open(self.state) as f:
            self.assertEqual(json.load(f)["panes"][target], before)

    def test_empty_pane_list_is_a_clean_read(self):
        doc = json.loads(fixture_text("terminal_list.json"))
        doc["result"]["terminals"] = []
        rc, text = self.main(FakeOrca(list_out=json.dumps(doc)))
        self.assertEqual((rc, json.loads(text)["status"]), (0, "ok"))

    def test_corrupt_state_exits_two_once_then_recovers(self):
        os.makedirs(os.path.dirname(self.state))
        with open(self.state, "w") as f:
            f.write("{not json")
        rc, text = self.main(FakeOrca())
        self.assertEqual(rc, 2)
        self.assertIn("state", json.loads(text)["errors"][0])
        self.assertEqual(self.main(FakeOrca())[0], 0)

    def test_state_inside_the_repo_is_refused(self):
        inside = os.path.join(HERE, "state.json")
        out = io.StringIO()
        rc = D.main(["--state", inside], run=FakeOrca(), which=lambda n: n,
                    now=lambda: NOW, platform="darwin", out=out)
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(inside))

    def test_table_output(self):
        fake = FakeOrca(battery=BatteryTests.BATT)
        rc, text = self.main(fake, extra=["--table"])
        self.assertEqual(rc, 1)
        self.assertIn("ON_BATTERY", text)
        self.assertIn("5 panes read", text)
        with self.assertRaises(ValueError):
            json.loads(text)

    def test_table_never_says_clear_when_it_could_not_read(self):
        rc, text = self.main(FakeOrca(list_out="junk"), extra=["--table"])
        self.assertEqual(rc, 2)
        self.assertIn("UNKNOWN", text)
        self.assertNotIn("no flags", text)

    def test_table_clean(self):
        rc, text = self.main(FakeOrca(), extra=["--table"])
        self.assertEqual(rc, 0)
        self.assertIn("no flags", text)

    def test_thresholds_are_flags(self):
        fake = FakeOrca()
        self.main(fake, now=NOW - 120)
        rc, text = self.main(fake, extra=["--no-output-min", "1"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(text)["thresholds"]["no_output_min"], 1)

    def test_other_systems_report_battery_unknown(self):
        rc, text = self.main(FakeOrca(), platform="win32")
        self.assertEqual(json.loads(text)["battery"], "UNKNOWN")
        self.assertEqual(rc, 0)

    def test_read_only_commands_only(self):
        fake = FakeOrca()
        self.main(fake)
        self.main(fake, extra=["--table"])
        self.assertTrue(fake.calls)
        for argv in fake.calls:
            if argv[0] == "pmset":
                self.assertEqual(argv, ["pmset", "-g", "batt"])
            else:
                self.assertIn(argv[1:3], (["terminal", "list"], ["terminal", "read"]), argv)

    def test_source_names_no_writing_orca_command(self):
        with open(os.path.join(HERE, "detect"), encoding="utf-8") as f:
            src = f.read()
        for word in ('"send"', '"close"', '"create"', '"split"', '"rename"', '"reply"',
                     "urllib", "http.client", "socket", "requests"):
            self.assertNotIn(word, src, word)


if __name__ == "__main__":
    unittest.main()
