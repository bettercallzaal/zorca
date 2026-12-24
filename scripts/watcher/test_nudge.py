#!/usr/bin/env python3
"""Tests for scripts/watcher/nudge. Standard library only.

Run from the repo root:  python3 -B scripts/watcher/test_nudge.py

No test types into a pane, opens the network, or runs the real detector or
orca: sends go to a fake sender that records them, and every command goes
through a fake runner that refuses anything it does not know.
"""
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")


def _load():
    loader = importlib.machinery.SourceFileLoader("nudge", os.path.join(HERE, "nudge"))
    spec = importlib.util.spec_from_loader("nudge", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


G = _load()
NOW = 1_800_000_000.0
MIN = 60.0
ORCA = "/fake/bin/orca"
FROM = "term_watcher"
ENV = {"ZORCA_WATCHER_FROM": FROM}
SECRET = "SECRET-SCREEN-TEXT-4711"

# The "## Loop" sections as they stand in roles/ on main (61be374), word for word.
ORCH_TICK = ("Every hour at :27: the full tick. Claim Open rows (Claimed, then Doing), work the most important "
             "first, set Needs check with a one-line Result. A quiet hour still moves one real thing. One line "
             "on today's day page only when something changed.")
COORD_TICK = ("Every hour: the full tick. Your Open rows first, then the Mac's Needs check rows, then cleanup "
              "of old Urgent rows (close, re-file or un-flag, one line each).")
ORCH_MD = """# Role: orchestrator (Mac)

The 4 basics come first every tick: build 8, the DJ ZAO drop.

## Start

1. Reply with one line.

## Loop

- Every 10 minutes: one SQL query for your Open rows with Urgent checked. None: print nothing.
- %s
- Hourly is the slowest allowed. The heartbeat must survive a restart.
- Older Urgent rows belong to the coordinator's board cleanup. Leave them.

## Rules

- Antigravity gets briefs as files in `briefs/`; check for its output one tick later.
- Never wait on a prompt or a question.
""" % ORCH_TICK
COORD_MD = """# Role: coordinator (Desktop)

## Loop

- Every 10 minutes: one SQL query for your Open Urgent rows from the last 24 hours. None: print nothing.
- %s
- Hourly is the slowest allowed, and the heartbeat must survive a restart.

## Rules

- Never force-push, never push to main.
""" % COORD_TICK


def fixture_lines(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        tail = json.load(f)["result"]["terminal"]["tail"]
    return tail.split("\n") if isinstance(tail, str) else tail


CLAUDE_IDLE = fixture_lines("screen_claude_idle.json")
CLAUDE_WORKING = fixture_lines("screen_claude_working.json")
CLAUDE_QUESTION = fixture_lines("screen_claude_question.json")
CODEX_IDLE = fixture_lines("screen_codex_idle.json")
CODEX_TRUST = fixture_lines("screen_codex_trust.json")
RULE = "─" * 60
CLAUDE_DRAFT = [RULE, "❯ half a message someone is typing", RULE, "  ctx 29%"]
CLAUDE_PERMISSION = ["Bash command", "  rm -r build", "Do you want to proceed?", "❯ 1. Yes", "  2. No"]
YES_NO = ["Overwrite the file? (y/n)"]
SHELL = ["user@mac repo % "]


def stamp(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def send_argv(pane_id, text, sender=FROM):
    return [ORCA, "orchestration", "send", "--from", sender, "--to", pane_id, "--type", "handoff",
            "--subject", text, "--body", text, "--json"]


def flag(name="NO_OUTPUT", pane="term_o", title="orchestrator (Mac)", what="claude pane, screen unchanged",
         minutes=80.0, **extra):
    f = {"flag": name, "pane_id": pane, "title": title, "what": what, "minutes": minutes}
    f.update(extra)
    return f


def pane(pane_id="term_o", title="orchestrator (Mac)", agent="claude", read=True, prompt=None, **extra):
    p = {"pane_id": pane_id, "title": title, "cwd": "/Users/someone/private-folder/" + pane_id, "agent": agent,
         "orphaned": False, "connected": True, "read": read, "unchanged_min": 80.0 if read else None,
         "prompt": prompt, "prompt_min": None, "context_pct": 30}
    p.update(extra)
    return p


class FakeSender:
    """Records every (pane, text). `outcomes` scripts the answers in order;
    the last one repeats. Nothing leaves the process."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [G.SENT]
        self.calls = []

    def __call__(self, pane_id, text):
        self.calls.append((pane_id, text))
        return self.outcomes[min(len(self.calls) - 1, len(self.outcomes) - 1)]


class FakeRun:
    """Stands in for every command. Knows the detector, `orca terminal read`
    and `orca orchestration send`; anything else fails the test."""

    def __init__(self, screens=None, detect=None, send=(0, '{"ok": true, "result": {}}')):
        self.screens = dict(screens or {})
        self.detect, self.send = detect, send
        self.argvs = []
        self.read_handle = {}

    def __call__(self, argv, timeout):
        self.argvs.append(list(argv))
        if argv[1:2] == [G.N.detect_path()]:
            if self.detect is None:
                raise AssertionError("the detector was run")
            return self.detect
        if argv[:3] == [ORCA, "terminal", "read"]:
            assert argv[3] == "--terminal" and argv[5:] == ["--screen", "--json"], argv
            got = self.screens.get(argv[4])
            if got is None:
                return 1, ""
            if isinstance(got, Exception):
                raise got
            lines, source = got if isinstance(got, tuple) else (got, "screen")
            return 0, json.dumps({"ok": True, "result": {"terminal": {"handle": self.read_handle.get(argv[4], argv[4]), "tail": lines,
                                                                               "source": source}}})
        if argv[:3] == [ORCA, "orchestration", "send"]:
            if isinstance(self.send, Exception):
                raise self.send
            return self.send
        raise AssertionError("unexpected command: %r" % (argv,))

    def sends(self):
        return [a for a in self.argvs if a[:3] == [ORCA, "orchestration", "send"]]

    def reads(self):
        return [a[4] for a in self.argvs if a[:3] == [ORCA, "terminal", "read"]]


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = os.path.join(self.tmp.name, "zorca-watcher")
        self.state = os.path.join(self.state_dir, "nudge-state.json")
        self.roles = os.path.join(self.tmp.name, "roles")
        os.makedirs(self.roles)
        self.write_role("orchestrator.md", ORCH_MD)
        self.write_role("coordinator.md", COORD_MD)
        self.panes = os.path.join(self.tmp.name, "standing-panes.json")
        with open(self.panes, "w", encoding="utf-8") as f:
            json.dump({"term_o": "orchestrator", "term_c": "coordinator"}, f)

    def write_role(self, name, text):
        with open(os.path.join(self.roles, name), "w", encoding="utf-8") as f:
            f.write(text)

    def doc(self, flags=(), panes=(), status=None, age_min=1.0, **extra):
        flags = list(flags)
        status = status or ("flags" if flags else "ok")
        d = {"tool": "zorca-watcher-detect", "version": 1, "platform": "darwin", "status": status,
             "checked_at": stamp(NOW - age_min * MIN), "exit_code": {"ok": 0, "flags": 1, "unknown": 2}[status],
             "state_file": os.path.join(self.state_dir, "state.json"),
             "errors": ["orca terminal list: exit 1"] if status == "unknown" else [],
             "flags": flags, "panes": list(panes)}
        d.update(extra)
        return d

    def go(self, doc, screens=None, send=False, sender=None, now=NOW, args=(), run=None, which=None, text=None,
           env=ENV):
        """One run on a detector doc from stdin. -> (rc, out, err, sender, run)."""
        self.assertFalse(send and sender is None and run is None, "a --send test must name its sender or runner")
        run = run or FakeRun(screens)
        out, err = io.StringIO(), io.StringIO()
        if send:
            payload = json.dumps(doc) if text is None else text
            run.detect = (1 if isinstance(doc, dict) and doc.get("flags") else 0, payload)
        argv = ([] if send else ["--stdin"]) + (["--send"] if send else []) + ["--panes", self.panes] + list(args)
        rc = G.main(argv, sender=sender, run=run, which=which or (lambda name: ORCA), now=lambda: now,
                    stdin=io.StringIO(json.dumps(doc) if text is None else text), out=out, err=err,
                    roles=self.roles, env=env)
        return rc, out.getvalue(), err.getvalue(), sender, run

    def idle_orchestrator(self, **extra):
        return self.doc([flag()], [pane()], **extra), {"term_o": CLAUDE_IDLE}

    def saved(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)["nudged"]


# ------------------------------------------------------------------ rule 1

class DryRunIsTheDefault(Harness):
    def test_without_send_nothing_is_sent_and_nothing_is_written(self):
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, out, err, _, run = self.go(doc, screens, sender=sender)
        self.assertEqual(rc, 0)
        self.assertEqual(sender.calls, [])
        self.assertEqual(run.sends(), [])
        self.assertFalse(os.path.exists(self.state_dir))
        self.assertIn("DRY RUN: nothing sent.", out)

    def test_dry_run_says_what_it_would_send_and_to_which_pane(self):
        doc, screens = self.idle_orchestrator()
        rc, out, _, _, _ = self.go(doc, screens)
        self.assertIn("would nudge: 'orchestrator (Mac)' NO_OUTPUT, text: %s\n" % ORCH_TICK, out)

    def test_dry_run_labels_a_handle_that_send_would_refuse(self):
        doc = self.doc([flag(pane="term_worker")], [pane("term_worker")])
        _, out, _, _, _ = self.go(doc, {"term_worker": CLAUDE_IDLE})
        self.assertIn("send would refuse: handle is not allowlisted", out)

    def test_dry_run_with_no_sender_given_still_runs_no_send_command(self):
        doc, screens = self.idle_orchestrator()
        _, _, _, _, run = self.go(doc, screens, sender=None)
        self.assertEqual(run.sends(), [])
        self.assertEqual(run.reads(), ["term_o"])

    def test_dry_run_does_not_use_up_the_hour(self):
        doc, screens = self.idle_orchestrator()
        self.go(doc, screens)
        sender = FakeSender()
        self.go(doc, screens, send=True, sender=sender)
        self.assertEqual(len(sender.calls), 1)


# ------------------------------------------------------------------ rule 2

class OnlyAnIdleAgentPane(Harness):
    def assert_not_nudged(self, doc, screens, why=None):
        sender = FakeSender()
        rc, out, err, _, run = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual(sender.calls, [], out)
        self.assertEqual(run.sends(), [])
        self.assertNotIn("nudged: ", out.replace("nudged in the last", ""))
        if why:
            self.assertIn(why, out)
        return rc, out, err

    def test_the_idle_standing_pane_is_nudged(self):
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, out, _, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual(rc, 0)
        self.assertEqual(sender.calls, [("term_o", ORCH_TICK)])
        self.assertEqual(out, "nudged: 'orchestrator (Mac)' NO_OUTPUT\n")

    def test_never_a_pane_flagged_with_an_approval_prompt(self):
        doc = self.doc([flag(), flag("APPROVAL_WAIT", what="claude_permission: Do you want to proceed?")], [pane()])
        self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE}, "a prompt is waiting")

    def test_never_a_pane_flagged_with_a_question_prompt(self):
        doc = self.doc([flag(), flag("APPROVAL_WAIT", what="claude_question: Should the probe continue?")], [pane()])
        self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE}, "a prompt is waiting")

    def test_never_a_pane_whose_prompt_is_too_young_to_be_flagged(self):
        doc = self.doc([flag()], [pane(prompt="claude_permission", prompt_min=1.0)])
        self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE}, "a prompt is waiting")

    def test_never_a_pane_whose_read_failed(self):
        doc = self.doc([flag()], [pane(read=False)], status="unknown")
        self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE}, "screen not read")

    def test_never_a_pane_the_detector_did_not_list(self):
        self.assert_not_nudged(self.doc([flag()], []), {"term_o": CLAUDE_IDLE}, "screen not read")

    def test_never_a_shell_pane_even_with_a_role_title(self):
        doc = self.doc([flag(what="shell pane, screen unchanged")], [pane(agent=None)])
        self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE}, "shell pane")

    def test_never_an_orphaned_or_disconnected_pane(self):
        for extra in ({"orphaned": True}, {"connected": False}):
            self.assert_not_nudged(self.doc([flag()], [pane(**extra)]), {"term_o": CLAUDE_IDLE}, "pane not live")

    def test_never_a_pane_that_is_not_flagged_no_output(self):
        # the detector saw its screen change, so to the detector it is working
        for flags in ([], [flag("CONTEXT_HIGH", what="context at 91 percent")]):
            doc = self.doc(flags, [pane(unchanged_min=0.0)])
            _, out, _ = self.assert_not_nudged(doc, {"term_o": CLAUDE_IDLE})
            self.assertIn("nothing to nudge (0 pane(s) flagged NO_OUTPUT)", out)

    def test_never_a_pane_with_another_flag_beside_no_output(self):
        for other in (flag("CONTEXT_HIGH", what="context at 91 percent"),
                      flag("OLD_CHILD", what="1 background shell running 3h"),
                      flag("DUPLICATE_JOB", pane="term_x", title="x", other_panes=["term_o"])):
            self.assert_not_nudged(self.doc([flag(), other], [pane()]), {"term_o": CLAUDE_IDLE}, "other flags on it")

    def test_live_screen_must_be_readable(self):
        doc = self.doc([flag()], [pane()])
        self.assert_not_nudged(doc, {}, "screen not read")
        self.assert_not_nudged(doc, {"term_o": subprocess.TimeoutExpired("orca", 30)}, "screen not read")

    def test_live_screen_from_the_output_stream_is_unknown_not_idle(self):
        doc = self.doc([flag()], [pane()])
        for source in ("output", "unknown", None):
            self.assert_not_nudged(doc, {"term_o": (CLAUDE_IDLE, source)}, "screen not read")

    def test_live_screen_showing_a_prompt_is_never_nudged(self):
        doc = self.doc([flag()], [pane()])
        for screen in (CLAUDE_QUESTION, CODEX_TRUST, CLAUDE_PERMISSION, YES_NO):
            self.assert_not_nudged(doc, {"term_o": screen}, "a prompt is waiting")

    def test_live_screen_of_a_working_agent_is_never_nudged(self):
        self.assert_not_nudged(self.doc([flag()], [pane()]), {"term_o": CLAUDE_WORKING}, "not at an idle agent prompt")

    def test_live_screen_with_a_draft_in_the_input_box_is_never_nudged(self):
        self.assert_not_nudged(self.doc([flag()], [pane()]), {"term_o": CLAUDE_DRAFT}, "not at an idle agent prompt")

    def test_live_screen_of_a_shell_or_a_blank_screen_is_never_nudged(self):
        for screen in (SHELL, [], ["", ""]):
            self.assert_not_nudged(self.doc([flag()], [pane()]), {"term_o": screen}, "not at an idle agent prompt")


class IdlePromptReader(unittest.TestCase):
    def test_fixtures(self):
        self.assertTrue(G.is_idle_prompt(CLAUDE_IDLE))
        self.assertTrue(G.is_idle_prompt(CODEX_IDLE))
        for name in ("screen_claude_working.json", "screen_claude_question.json",
                     "screen_codex_working.json", "screen_codex_trust.json"):
            self.assertFalse(G.is_idle_prompt(fixture_lines(name)), name)

    def test_no_box_no_idle(self):
        for screen in ([], SHELL, CLAUDE_DRAFT, CLAUDE_PERMISSION, YES_NO, ["just some output"]):
            self.assertFalse(G.is_idle_prompt(screen), screen)


# ------------------------------------------------------------------ rule 3

class OnlyATickLineFromTheAllowlist(Harness):
    def test_tick_line_is_read_from_the_loop_section(self):
        self.assertEqual(G.tick_line(ORCH_MD), ORCH_TICK)
        self.assertEqual(G.tick_line(COORD_MD), COORD_TICK)
        self.assertEqual(G.load_ticks(self.roles), {"orchestrator": ORCH_TICK, "coordinator": COORD_TICK})

    def test_a_role_file_with_no_or_two_tick_lines_gives_none(self):
        self.assertIsNone(G.tick_line(""))
        self.assertIsNone(G.tick_line("## Loop\n\n- Every 10 minutes: one query.\n"))
        self.assertIsNone(G.tick_line("## Loop\n- A: the full tick. Do the rows.\n- B: the full tick. Do them twice.\n"))
        self.assertIsNone(G.tick_line("## Rules\n- Every hour: the full tick. Outside the loop section.\n"))
        self.assertIsNone(G.tick_line("## Loop\n- the full tick\n"))                 # too short to be a sentence
        self.assertIsNone(G.tick_line("## Loop\n- Hourly: the full tick. " + "x" * 400 + "\n"))

    def test_a_retired_role_has_no_tick_line_even_beside_a_full_tick_bullet(self):
        retired = "- No loop, no hourly tick, no heartbeat (Zaal, 17 Dec 2026). One bounded job.\n"
        for text in ("## Loop\n" + retired, "## Loop\n" + retired + "- " + ORCH_TICK + "\n"):
            self.assertTrue(G.is_retired(text))
            self.assertIsNone(G.tick_line(text))
        for text in ("## Rules\n" + retired, "## Loop\n- Do a job.\n", ORCH_MD):
            self.assertFalse(G.is_retired(text))

    def test_the_real_role_files_when_this_checkout_has_them(self):
        folder = G.roles_dir()
        if not os.path.isdir(folder):
            self.skipTest("this checkout has no roles/ folder: the role files live on main and arrive when "
                          "main is merged in after PR 15; the same wording is tested above from copies")
        # Both roles retired their tick (Zaal, 17 Dec 2026): nothing can be sent.
        self.assertEqual(sorted(G.load_retired(folder)), sorted(G.ROLE_FILES))
        self.assertEqual(G.load_ticks(folder), {})

    def test_ok_text_refuses_every_answer_shaped_text(self):
        for bad in ("", " ", "\n", "\r", "y", "Y", "yes", "Yes", "n", "no", "allow", "Allow", "1", "2", "3", "42",
                    "yes\n", "1\n", None, 1, b"y", "y" * 30, "the full tick",
                    "Every hour: the full tick.\ny", "Every hour: the full tick.\x1b[A", "\x03",
                    " Every hour: the full tick. Padded.", "-y Every hour: the full tick."):
            self.assertFalse(G.ok_text(bad), repr(bad))
        self.assertTrue(G.ok_text(ORCH_TICK))
        self.assertTrue(G.ok_text(COORD_TICK))

    def test_the_sender_runs_nothing_for_text_off_the_allowlist(self):
        run = FakeRun()
        send = G.orca_sender(ORCA, run, 30, [ORCH_TICK, COORD_TICK, "y", "", "1"], FROM)
        for bad in ("", "y", "yes", "allow", "1", "\n", "\r", ORCH_TICK + " and more", ORCH_TICK.lower(),
                    "Every hour: the full tick. A line that is in no role file.", None):
            self.assertEqual(send("term_o", bad), G.FAILED, repr(bad))
        self.assertEqual(run.argvs, [])
        self.assertEqual(send("term_o", ORCH_TICK), G.SENT)
        self.assertEqual(len(run.sends()), 1)

    def test_the_sender_refuses_a_handle_that_could_be_read_as_a_flag(self):
        run = FakeRun()
        send = G.orca_sender(ORCA, run, 30, [ORCH_TICK], FROM)
        for bad in ("", "--interrupt", "-x", "term o", "@all", None, 7):
            self.assertEqual(send(bad, ORCH_TICK), G.FAILED, repr(bad))
            self.assertEqual(G.orca_sender(ORCA, run, 30, [ORCH_TICK], bad)("term_o", ORCH_TICK), G.FAILED, repr(bad))
        self.assertEqual(run.argvs, [])

    def test_every_send_in_a_real_run_is_a_tick_line_of_the_panes_own_role(self):
        doc = self.doc([flag(), flag(pane="term_c", title="coordinator (PC)")],
                       [pane(), pane("term_c", "coordinator (PC)")])
        sender = FakeSender()
        self.go(doc, {"term_o": CLAUDE_IDLE, "term_c": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual(sorted(sender.calls), [("term_c", COORD_TICK), ("term_o", ORCH_TICK)])

    def test_a_pane_with_no_mapping_is_not_nudged(self):
        for title in ("grader for orchestrator", "grader for Mac orchestrator", "orchestrator3", "orchestrator 2",
                      "Mac orchestrator3", "Mac orchestrators", "my Mac orchestrator", "Mac  grader orchestrator",
                      "Send task status | orchestrator3", "Route task to coordinator | ord-1777-embed-resolv...",
                      "Desktop coordinators", "check the Desktop coordinator rows", "coordinator helper",
                      "the orchestrator", "watcher (Mac)", "finance (Mac)", "Terminal 2", ""):
            doc = self.doc([flag(title=title)], [pane(title=title)])
            sender = FakeSender()
            _, out, _, _, run = self.go(doc, {"term_o": CLAUDE_IDLE}, send=True, sender=sender)
            self.assertEqual(sender.calls, [], title)
            self.assertEqual(run.reads(), [], title)
            self.assertIn("not a standing role", out)

    def test_built_in_titles_map_by_whole_title_or_listed_opening(self):
        for title, role in (("orchestrator", "orchestrator"), ("orchestrator (Mac)", "orchestrator"),
                            ("\u2819 Orchestrator  (Mac)", "orchestrator"), ("ORCHESTRATOR", "orchestrator"),
                            ("Mac orchestrator", "orchestrator"), ("mac ORCHESTRATOR and more", "orchestrator"),
                            ("Mac orchestrator schedules and ORD-1776 resume", "orchestrator"),
                            ("coordinator", "coordinator"), ("coordinator (PC)", "coordinator"),
                            ("coordinator (Desktop)", "coordinator"), ("Desktop coordinator", "coordinator"),
                            ("desktop Coordinator board cleanup", "coordinator"),
                            ("Mac: LEAD", "orchestrator"), ("Desktop: LEAD", "coordinator"),
                            ("Mac: LEAD, idle", "orchestrator"), ("Mac: LEAD, done", "orchestrator"),
                            ("Desktop: LEAD, idle", "coordinator"), ("Desktop: LEAD, done", "coordinator")):
            self.assertEqual(G.role_for(title, G.TITLE_ROLES, G.TITLE_STARTS), role, title)
        self.assertEqual(set(G.TITLE_ROLES.values()), set(G.ROLE_FILES))
        self.assertEqual(G.TITLE_STARTS, (("mac orchestrator", "orchestrator"), ("desktop coordinator", "coordinator")))

    def test_a_role_word_in_the_middle_of_a_worker_title_does_not_match(self):
        for title in ("grader for orchestrator", "grader for Mac orchestrator", "ORD-1 fix for Desktop coordinator",
                      "Send task status | orchestrator3", "Mac: leads list", "Mac: LEAD notes",
                      "Mac: grade the LEAD, done"):
            self.assertIsNone(G.role_for(title, G.TITLE_ROLES, G.TITLE_STARTS), title)

    def test_the_live_mac_orchestrator_title_is_nudged(self):
        title = "Mac orchestrator schedules and ORD-1776 resume"
        sender = FakeSender()
        self.go(self.doc([flag(title=title)], [pane(title=title)]), {"term_o": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual(sender.calls, [("term_o", ORCH_TICK)])

    def test_map_adds_one_exact_title(self):
        title = "Night shift lead"
        doc = self.doc([flag(title=title)], [pane(title=title)])
        sender = FakeSender()
        self.go(doc, {"term_o": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual(sender.calls, [])
        rc, out, _, _, _ = self.go(doc, {"term_o": CLAUDE_IDLE}, send=True, sender=sender,
                                   args=["--map", title + "=orchestrator"])
        self.assertEqual((rc, sender.calls), (0, []))
        self.assertIn("not a standing role", out)

    def test_worker_with_role_like_title_is_refused_under_send(self):
        doc = self.doc([flag(pane="term_worker", title="Mac orchestrator helper")],
                       [pane("term_worker", "Mac orchestrator helper")])
        sender = FakeSender()
        rc, out, _, _, run = self.go(doc, {"term_worker": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual((rc, sender.calls, run.sends()), (0, [], []))
        self.assertIn("not allowlisted", out)

    def test_fresh_read_must_report_the_allowlisted_handle(self):
        doc, screens = self.idle_orchestrator()
        run = FakeRun(screens)
        run.read_handle["term_o"] = "term_other"
        run.detect = (1, json.dumps(doc))
        sender = FakeSender()
        rc, out, _, _, _ = self.go(doc, send=True, sender=sender, run=run)
        self.assertEqual((rc, sender.calls, run.sends()), (0, [], []))
        self.assertIn("fresh pane handle does not match", out)

    def test_map_cannot_add_destination_under_send(self):
        title = "Night shift lead"
        doc = self.doc([flag(pane="term_worker", title=title)], [pane("term_worker", title)])
        sender = FakeSender()
        rc, out, _, _, run = self.go(doc, {"term_worker": CLAUDE_IDLE}, send=True, sender=sender,
                                     args=["--map", title + "=orchestrator"])
        self.assertEqual((rc, sender.calls, run.sends()), (0, [], []))
        self.assertIn("not a standing role", out)

    def test_send_rejects_stdin_fabricated_metadata(self):
        doc, screens = self.idle_orchestrator()
        out, err = io.StringIO(), io.StringIO()
        sender, run = FakeSender(), FakeRun(screens)
        rc = G.main(["--stdin", "--send", "--panes", self.panes, "--from", FROM], sender=sender,
                    run=run, which=lambda name: ORCA, now=lambda: NOW, stdin=io.StringIO(json.dumps(doc)),
                    out=out, err=err, roles=self.roles, env=ENV)
        self.assertEqual((rc, sender.calls, run.argvs, out.getvalue()), (2, [], [], ""))
        self.assertIn("--stdin is for dry runs only", err.getvalue())

    def test_missing_or_empty_allowlist_sends_nothing(self):
        doc, screens = self.idle_orchestrator()
        for contents in (None, "{}"):
            path = os.path.join(self.tmp.name, "missing-panes.json")
            if contents is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(contents)
            sender, run = FakeSender(), FakeRun(screens)
            run.detect = (1, json.dumps(doc))
            out, err = io.StringIO(), io.StringIO()
            rc = G.main(["--send", "--panes", path, "--from", FROM], sender=sender, run=run,
                        which=lambda name: ORCA, now=lambda: NOW, out=out, err=err, roles=self.roles, env=ENV)
            self.assertEqual((rc, sender.calls, run.sends(), out.getvalue()), (2, [], [], ""))
            self.assertIn("allowlist", err.getvalue())

    def test_map_cannot_name_a_role_with_no_role_file(self):
        doc, screens = self.idle_orchestrator()
        for bad in ("x=worker", "x=", "=orchestrator", "orchestrator", "x=grader"):
            sender = FakeSender()
            with self.assertRaises(SystemExit) as stop, _quiet_stderr():
                self.go(doc, screens, send=True, sender=sender, args=["--map", bad])
            self.assertEqual(stop.exception.code, 2)
            self.assertEqual(sender.calls, [])

    def test_a_missing_role_file_means_no_nudge_and_exit_2(self):
        os.remove(os.path.join(self.roles, "orchestrator.md"))
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, out, err, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, sender.calls), (2, []))
        self.assertIn("no tick line for its role", out)
        self.assertIn("role file roles/orchestrator.md is missing from this checkout", err)
        self.assertNotIn("coordinator.md", err)

    def test_a_role_file_whose_tick_line_was_reworded_into_two_means_no_nudge(self):
        self.write_role("orchestrator.md", "## Loop\n- Hourly: the full tick. One.\n- Nightly: the full tick. Two.\n")
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, _, _, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, sender.calls), (2, []))

    def test_two_panes_claiming_one_role_are_both_left_alone(self):
        doc = self.doc([flag(), flag(pane="term_p", title="orchestrator")], [pane(), pane("term_p", "orchestrator")])
        sender = FakeSender()
        _, out, _, _, _ = self.go(doc, {"term_o": CLAUDE_IDLE, "term_p": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual(sender.calls, [])
        self.assertEqual(out.count("two panes claim its role"), 2)


# ------------------------------------------------------------------ rule 4

class AFinishedWorkerIsNotNudged(Harness):
    def test_finished_codex_worker_flagged_no_output_for_80_minutes(self):
        titles = ["Complete dispatched worker task | ord-1778-rate-limit-s...", "Send task status | orchestrator3",
                  "Route task to coordinator | ord-1777-embed-resolv...", "Day audit ORD-1426 Mac half"]
        flags = [flag(pane="term_%d" % i, title=t, what="codex pane, screen unchanged", minutes=80.0)
                 for i, t in enumerate(titles)]
        panes = [pane("term_%d" % i, t, agent="codex") for i, t in enumerate(titles)]
        sender = FakeSender()
        rc, out, _, _, run = self.go(self.doc(flags, panes), {"term_%d" % i: CODEX_IDLE for i in range(4)},
                                     send=True, sender=sender)
        self.assertEqual((rc, sender.calls, run.sends(), run.reads()), (0, [], [], []))
        self.assertEqual(out.count("left for the phone: "), 4)
        self.assertEqual(out.count("(not a standing role)"), 4)

    def test_only_the_standing_pane_among_workers_is_nudged(self):
        flags = [flag(), flag(pane="term_w", title="Send task status | orchestrator3", what="codex pane")]
        panes = [pane(), pane("term_w", "Send task status | orchestrator3", agent="codex")]
        sender = FakeSender()
        self.go(self.doc(flags, panes), {"term_o": CLAUDE_IDLE, "term_w": CODEX_IDLE}, send=True, sender=sender)
        self.assertEqual(sender.calls, [("term_o", ORCH_TICK)])


# ------------------------------------------------------------------ rule 5

class OncePerHourAndThreePerRun(Harness):
    def test_state_lives_beside_the_detectors_state(self):
        doc, screens = self.idle_orchestrator()
        self.go(doc, screens, send=True, sender=FakeSender())
        self.assertEqual(self.saved(), {"term_o": NOW})
        self.assertEqual(G.STATE_NAME, "nudge-state.json")
        self.assertNotEqual(G.STATE_NAME, G.N.STATE_NAME)

    def test_same_pane_is_not_nudged_again_within_60_minutes(self):
        doc, screens = self.idle_orchestrator()
        self.go(doc, screens, send=True, sender=FakeSender())
        for later in (1, 30, 59, 60):
            sender = FakeSender()
            now = NOW + later * MIN
            doc, _ = self.idle_orchestrator(checked_at=stamp(now))
            rc, out, _, _, run = self.go(doc, screens, send=True, sender=sender, now=now)
            self.assertEqual((rc, sender.calls, run.reads()), (0, [], []), later)
            self.assertIn("nudged in the last 60 min", out)
            self.assertEqual(self.saved(), {"term_o": NOW})

    def test_same_pane_is_nudged_again_after_60_minutes(self):
        doc, screens = self.idle_orchestrator()
        self.go(doc, screens, send=True, sender=FakeSender())
        now = NOW + 60 * MIN + 1
        doc, _ = self.idle_orchestrator(checked_at=stamp(now))
        sender = FakeSender()
        self.go(doc, screens, send=True, sender=sender, now=now)
        self.assertEqual(sender.calls, [("term_o", ORCH_TICK)])
        self.assertEqual(self.saved(), {"term_o": now})

    def test_a_failed_send_is_not_recorded_and_is_tried_again(self):
        doc, screens = self.idle_orchestrator()
        rc, out, _, _, _ = self.go(doc, screens, send=True, sender=FakeSender(G.FAILED))
        self.assertEqual(rc, 1)
        self.assertEqual(self.saved(), {})
        self.assertIn("FAILED, not recorded", out)
        sender = FakeSender()
        rc, _, _, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, sender.calls), (0, [("term_o", ORCH_TICK)]))

    def test_after_a_failed_send_the_rest_of_the_run_waits(self):
        doc = self.doc([flag(), flag(pane="term_c", title="coordinator")], [pane(), pane("term_c", "coordinator")])
        sender = FakeSender(G.FAILED)
        rc, out, _, _, _ = self.go(doc, {"term_o": CLAUDE_IDLE, "term_c": CLAUDE_IDLE}, send=True, sender=sender)
        self.assertEqual((rc, len(sender.calls)), (1, 1))
        self.assertIn("an earlier send failed", out)
        self.assertEqual(self.saved(), {})

    def many_roles(self, n):
        """n standing roles, each with a role file and one idle pane."""
        names = ["role%d" % i for i in range(n)]
        files, titles = dict(G.ROLE_FILES), dict(G.TITLE_ROLES)
        self.addCleanup(setattr, G, "ROLE_FILES", G.ROLE_FILES)
        self.addCleanup(setattr, G, "TITLE_ROLES", G.TITLE_ROLES)
        for name in names:
            files[name], titles[name] = name + ".md", name
            self.write_role(name + ".md", "## Loop\n- Every hour: the full tick. Rows for %s.\n" % name)
        G.ROLE_FILES, G.TITLE_ROLES = files, titles
        flags = [flag(pane="term_%s" % x, title=x) for x in names]
        panes = [pane("term_%s" % x, x) for x in names]
        with open(self.panes, "w", encoding="utf-8") as f:
            json.dump({"term_%s" % x: x for x in names}, f)
        return self.doc(flags, panes), {"term_%s" % x: CLAUDE_IDLE for x in names}

    def test_at_most_three_nudges_per_run(self):
        doc, screens = self.many_roles(5)
        sender = FakeSender()
        rc, out, _, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual(G.CAP, 3)
        self.assertEqual((rc, len(sender.calls)), (0, 3))
        self.assertEqual(out.count("over the cap of 3 a run"), 2)
        self.assertEqual(len(self.saved()), 3)

    def test_the_cap_holds_in_a_dry_run_too(self):
        doc, screens = self.many_roles(5)
        _, out, _, _, _ = self.go(doc, screens)
        self.assertEqual(out.count("would nudge: "), 3)

    def test_unreadable_state_sends_nothing(self):
        doc, screens = self.idle_orchestrator()
        os.makedirs(self.state_dir)
        for text in ("{not json", '{"version": 9, "nudged": {}}', '{"version": 1, "nudged": {"term_o": "soon"}}',
                     '{"version": 1, "nudged": {"term_o": true}}', "[]"):
            with open(self.state, "w", encoding="utf-8") as f:
                f.write(text)
            sender = FakeSender()
            rc, _, err, _, _ = self.go(doc, screens, send=True, sender=sender)
            self.assertEqual((rc, sender.calls), (2, []), text)
            self.assertIn("nothing sent", err)

    def test_state_inside_the_repo_is_refused(self):
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, _, err, _, _ = self.go(doc, screens, send=True, sender=sender,
                                   args=["--state", os.path.join(HERE, "nudge-state.json")])
        self.assertEqual((rc, sender.calls), (2, []))
        self.assertIn("inside the repo", err)
        self.assertFalse(os.path.exists(os.path.join(HERE, "nudge-state.json")))

    def test_old_entries_are_dropped_from_the_state_file(self):
        os.makedirs(self.state_dir)
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "nudged": {"term_gone": NOW - 300 * MIN, "term_recent": NOW - 5 * MIN}}, f)
        doc, screens = self.idle_orchestrator()
        self.go(doc, screens, send=True, sender=FakeSender())
        self.assertEqual(self.saved(), {"term_recent": NOW - 5 * MIN, "term_o": NOW})


# ------------------------------------------------------------------ rule 6

class TheOneSendFunction(Harness):
    def test_the_exact_orca_command(self):
        run = FakeRun()
        send = G.orca_sender(ORCA, run, 30, [ORCH_TICK], "term_watcher-01")
        self.assertEqual(send("term_ebcc1e03-e03c", ORCH_TICK), G.SENT)
        self.assertEqual(run.argvs, [[ORCA, "orchestration", "send", "--from", "term_watcher-01",
                                      "--to", "term_ebcc1e03-e03c", "--type", "handoff",
                                      "--subject", ORCH_TICK, "--body", ORCH_TICK, "--json"]])

    def test_subject_and_body_are_the_tick_line_and_nothing_else(self):
        doc = self.doc([flag(), flag(pane="term_c", title="Desktop coordinator")],
                       [pane(), pane("term_c", "Desktop coordinator")])
        run = FakeRun({"term_o": CLAUDE_IDLE, "term_c": CLAUDE_IDLE})
        self.go(doc, send=True, run=run)
        self.assertEqual(len(run.sends()), 2)
        for argv in run.sends():
            subject, body = argv[argv.index("--subject") + 1], argv[argv.index("--body") + 1]
            self.assertEqual(subject, body)
            self.assertIn(subject, (ORCH_TICK, COORD_TICK))
            self.assertEqual(argv, send_argv(argv[argv.index("--to") + 1], subject))

    def test_send_without_a_sender_identity_is_exit_2_and_sends_nothing(self):
        doc, screens = self.idle_orchestrator()
        for env, args in (({}, []), ({"ZORCA_WATCHER_FROM": ""}, []), ({"ZORCA_WATCHER_FROM": "--interrupt"}, []),
                          ({}, ["--from", ""]), ({}, ["--from", "two words"]), ({}, ["--from", "@all"])):
            run, sender = FakeRun(screens), FakeSender()
            rc, out, err, _, _ = self.go(doc, send=True, run=run, sender=sender, env=env, args=args)
            self.assertEqual((rc, run.argvs, sender.calls, out), (2, [], [], ""), (env, args))
            self.assertIn("needs a sender identity", err)
            self.assertFalse(os.path.exists(self.state_dir))

    def test_sender_identity_from_the_flag_or_the_environment(self):
        doc, screens = self.idle_orchestrator()
        run = FakeRun(screens)
        self.go(doc, send=True, run=run, env={}, args=["--from", "term_flag"])
        self.assertEqual(run.sends(), [send_argv("term_o", ORCH_TICK, "term_flag")])
        os.remove(self.state)
        run = FakeRun(screens)
        self.go(doc, send=True, run=run, env={"ZORCA_WATCHER_FROM": "term_env"})
        self.assertEqual(run.sends(), [send_argv("term_o", ORCH_TICK, "term_env")])
        os.remove(self.state)
        run = FakeRun(screens)
        self.go(doc, send=True, run=run, env={"ZORCA_WATCHER_FROM": "term_env"}, args=["--from", "term_flag"])
        self.assertEqual(run.sends(), [send_argv("term_o", ORCH_TICK, "term_flag")])

    def test_a_dry_run_needs_no_sender_identity(self):
        doc, screens = self.idle_orchestrator()
        rc, out, _, _, run = self.go(doc, screens, env={})
        self.assertEqual((rc, run.sends()), (0, []))
        self.assertIn("would nudge: ", out)

    def test_a_send_that_orca_did_not_confirm_is_failed(self):
        for answer in ((1, '{"ok": true}'), (0, ""), (0, "not json"), (0, '{"ok": false}'), (0, '{"ok": "true"}'),
                       (0, "[]"), subprocess.TimeoutExpired("orca", 30), OSError("gone")):
            send = G.orca_sender(ORCA, FakeRun(send=answer), 30, [ORCH_TICK], FROM)
            self.assertEqual(send("term_o", ORCH_TICK), G.FAILED, answer)

    def test_a_full_send_run_uses_only_read_and_send_on_orca(self):
        doc, screens = self.idle_orchestrator()
        run = FakeRun(screens)
        rc, out, _, _, _ = self.go(doc, send=True, run=run)
        self.assertEqual(rc, 0)
        self.assertEqual(run.argvs, [
            [sys.executable, G.N.detect_path()],
            [ORCA, "terminal", "read", "--terminal", "term_o", "--screen", "--json"],
            send_argv("term_o", ORCH_TICK)])
        self.assertEqual(out, "nudged: 'orchestrator (Mac)' NO_OUTPUT\n")
        self.assertEqual(self.saved(), {"term_o": NOW})

    def test_a_failed_orca_send_exits_1_and_records_nothing(self):
        doc, screens = self.idle_orchestrator()
        rc, _, _, _, run = self.go(doc, send=True, run=FakeRun(screens, send=(1, "")))
        self.assertEqual((rc, len(run.sends()), self.saved()), (1, 1, {}))

    def test_no_command_ever_types_closes_creates_renames_or_interrupts(self):
        doc = self.doc([flag(), flag(pane="term_c", title="coordinator"), flag(pane="term_w", title="worker")],
                       [pane(), pane("term_c", "coordinator"), pane("term_w", "worker", agent="codex")])
        run = FakeRun({"term_o": CLAUDE_IDLE, "term_c": CLAUDE_QUESTION, "term_w": CODEX_IDLE})
        self.go(doc, send=True, run=run)
        for argv in run.argvs:
            self.assertTrue(argv[1:3] in (["terminal", "read"], ["orchestration", "send"]) or
                            argv[:2] == [sys.executable, G.N.detect_path()])
            for word in ("close", "create", "split", "rename", "set-pane-title", "--interrupt", "kill",
                         "--text", "--enter", "--terminal-input", "reply", "dispatch", "worker-stop", "deny"):
                self.assertNotIn(word, argv)
        self.assertEqual(len(run.sends()), 1)

    def test_the_source_has_one_send_and_it_is_mail_not_typing(self):
        with open(os.path.join(HERE, "nudge"), encoding="utf-8") as f:
            code = f.read().split('"""', 2)[2]
        self.assertEqual(code.count('"send"'), 1)
        self.assertEqual(code.count('"orchestration", "send"'), 1)
        for word in ('"close"', '"create"', '"rename"', '"split"', "--interrupt", "socket", "urllib", "http",
                     '"--text"', '"--enter"', '"terminal", "send"'):
            self.assertNotIn(word, code)

    def test_without_orca_on_the_path_nothing_is_sent(self):
        doc, screens = self.idle_orchestrator()
        rc, _, err, _, run = self.go(doc, send=True, run=FakeRun(screens), which=lambda name: None)
        self.assertEqual((rc, run.argvs), (2, [[sys.executable, G.N.detect_path()]]))
        self.assertIn("orca CLI not found", err)

    def test_it_can_run_the_detector_itself(self):
        doc, screens = self.idle_orchestrator()
        run = FakeRun(screens, detect=(1, json.dumps(doc)))
        out = io.StringIO()
        rc = G.main([], run=run, which=lambda name: ORCA, now=lambda: NOW, out=out, err=io.StringIO(),
                    roles=self.roles, env={})
        self.assertEqual(rc, 0)
        self.assertEqual(run.argvs[0][1], G.N.detect_path())
        self.assertEqual(run.sends(), [])
        self.assertIn("would nudge: 'orchestrator (Mac)' NO_OUTPUT", out.getvalue())


# ------------------------------------------------------------------ rule 7

class OutputCarriesTitleAndFlagOnly(Harness):
    def test_no_screen_text_prompt_wording_or_folder_path(self):
        flags = [flag(what=SECRET + " row text"),
                 flag(pane="term_q", title="coordinator", what=SECRET),
                 flag("APPROVAL_WAIT", pane="term_q", title="coordinator",
                      what="claude_permission: Do you want to " + SECRET + "?"),
                 flag(pane="term_w", title="ORD-1 worker", what=SECRET),
                 flag(pane="term_d", title="orchestrator", what=SECRET)]
        panes = [pane(), pane("term_q", "coordinator", prompt="claude_permission"),
                 pane("term_w", "ORD-1 worker", agent="codex"), pane("term_d", "orchestrator", read=False)]
        doc = self.doc(flags, panes, errors=["pane term_d: " + SECRET], status="unknown")
        screens = {"term_o": [SECRET + " on the screen"] + CLAUDE_IDLE}
        for send in (False, True):
            rc, out, err, _, _ = self.go(doc, screens, send=send, sender=FakeSender())
            text = out + err
            for private in (SECRET, "private-folder", "/Users/", "Do you want to", "WAITING FOR YOU", "ctx 29%",
                            "term_o", "term_q", "row text"):
                self.assertNotIn(private, text)
            self.assertIn("'coordinator' NO_OUTPUT (a prompt is waiting)", out)
            self.assertIn("'ORD-1 worker' NO_OUTPUT (not a standing role)", out)

    def test_every_output_line_has_a_known_shape(self):
        doc = self.doc([flag(), flag(pane="term_w", title="ORD-1 worker")],
                       [pane(), pane("term_w", "ORD-1 worker", agent="codex")])
        _, out, _, _, _ = self.go(doc, {"term_o": CLAUDE_IDLE}, send=True, sender=FakeSender())
        self.assertEqual(out, "nudged: 'orchestrator (Mac)' NO_OUTPUT\n"
                              "left for the phone: 'ORD-1 worker' NO_OUTPUT (not a standing role)\n")

    def test_titles_are_cleaned_and_cut(self):
        title = "⠙ ORD-9 \U0001F680 worker — " + "x" * 100
        doc = self.doc([flag(title=title)], [pane(title=title)])
        _, out, _, _, _ = self.go(doc, {})
        line = [l for l in out.splitlines() if l.startswith("left for the phone")][0]
        self.assertNotIn("\U0001F680", line)
        self.assertNotIn("—", line)
        self.assertIn("ORD-9 worker - xxx", line)
        self.assertLess(len(line), 120)

    def test_a_pane_with_no_title_is_named_by_its_handle_only(self):
        doc = self.doc([flag(title="")], [pane(title="")])
        _, out, _, _, _ = self.go(doc, {})
        self.assertIn("left for the phone: pane term_o NO_OUTPUT (not a standing role)", out)


# ------------------------------------------------------------------ exit codes and input

class ExitCodesAndInput(Harness):
    def test_nothing_flagged_is_exit_0(self):
        rc, out, _, _, _ = self.go(self.doc(), send=True, sender=FakeSender())
        self.assertEqual(rc, 0)
        self.assertIn("nothing to nudge", out)

    def test_a_retired_role_is_left_alone_and_is_not_an_error(self):
        retired = "## Loop\n\n- No loop, no hourly tick, no heartbeat (Zaal, 17 Dec 2026). One bounded job.\n"
        self.write_role("orchestrator.md", retired)
        doc, screens = self.idle_orchestrator()
        sender = FakeSender()
        rc, out, err, _, run = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, sender.calls), (0, []))
        self.assertFalse(run.sends())
        self.assertIn("its role has no tick any more", out)
        self.assertEqual(err, "")

    def test_bad_input_is_exit_2_and_sends_nothing(self):
        for text in ("", "not json", "{}", '{"tool": "something-else", "status": "ok", "flags": []}'):
            sender = FakeSender()
            rc, _, err, _, _ = self.go(None, send=True, sender=sender, text=text)
            self.assertEqual((rc, sender.calls), (2, []), text)
            self.assertIn("nothing sent", err)

    def test_a_stale_detector_answer_is_exit_2_and_sends_nothing(self):
        for extra in ({"age_min": 11}, {"age_min": 600}, {"age_min": -5}, {"checked_at": None},
                      {"checked_at": "yesterday"}, {"checked_at": 5}):
            doc, screens = self.idle_orchestrator(**extra)
            sender = FakeSender()
            rc, _, err, _, run = self.go(doc, screens, send=True, sender=sender)
            self.assertEqual((rc, sender.calls), (2, []), extra)
            self.assertFalse(run.sends())
            self.assertIn("nothing sent", err)

    def test_a_fresh_enough_answer_is_used(self):
        doc, screens = self.idle_orchestrator(age_min=10)
        sender = FakeSender()
        rc, _, _, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, len(sender.calls)), (0, 1))

    def test_detector_exit_2_is_never_an_all_clear(self):
        # the pane that was read is still nudged, but the run reports exit 2
        doc, screens = self.idle_orchestrator(status="unknown")
        sender = FakeSender()
        rc, _, err, _, _ = self.go(doc, screens, send=True, sender=sender)
        self.assertEqual((rc, len(sender.calls)), (2, 1))
        self.assertIn("not an all clear", err)

    def test_the_detector_not_running_is_exit_2(self):
        for answer in ((3, ""), (0, "garbage"), subprocess.TimeoutExpired("detect", 300)):
            def run(argv, timeout, answer=answer):
                if isinstance(answer, Exception):
                    raise answer
                return answer
            err = io.StringIO()
            rc = G.main(["--send"], sender=FakeSender(), run=run, which=lambda name: ORCA, now=lambda: NOW,
                        out=io.StringIO(), err=err, roles=self.roles, env=ENV)
            self.assertEqual(rc, 2)
            self.assertIn("nothing sent", err.getvalue())
            self.assertIn("detector", err.getvalue())

    def test_a_state_file_that_cannot_be_written_is_exit_2(self):
        doc, screens = self.idle_orchestrator()
        with open(self.state_dir, "w", encoding="utf-8") as f:      # a file where the folder should be
            f.write("x")
        rc, _, err, _, _ = self.go(doc, screens, send=True, sender=FakeSender())
        self.assertEqual(rc, 2)
        self.assertIn("could not write state file", err)

    def test_siblings_are_untouched_by_loading(self):
        self.assertEqual(G.D.STATE_VERSION, 1)
        self.assertEqual(G.CannotRun, G.N.CannotRun)


class _quiet_stderr:
    def __enter__(self):
        self.keep, sys.stderr = sys.stderr, io.StringIO()

    def __exit__(self, *exc):
        sys.stderr = self.keep
        return False


if __name__ == "__main__":
    unittest.main(verbosity=1)
