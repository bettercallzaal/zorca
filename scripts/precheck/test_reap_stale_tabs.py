#!/usr/bin/env python3
"""Tests for scripts/precheck/reap-stale-tabs. No orca call: runner is injected.

Supports `--against PATH` so red controls can run this suite against another copy
of the script.

Run: python3 scripts/precheck/test_reap_stale_tabs.py [--against FILE]
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "reap-stale-tabs")


def load_module(path):
    loader = importlib.machinery.SourceFileLoader("reap_stale_tabs_under_test", path)
    spec = importlib.util.spec_from_loader("reap_stale_tabs_under_test", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


rst = None


def claude_pane(handle, title, state="WAITING FOR YOU", ctx=41, footer="\u273b Brewed for 2m 0s \u00b7 done 5:12 AM",
                extra="", path="/w/zorca", created_at=None):
    preview = "\n".join(filter(None, [
        footer,
        extra,
        "  [%s] Desktop  tick  ctx %d%%  week 0%%" % (state, ctx),
        "  auto mode on",
    ]))
    row = {"handle": handle, "title": title, "worktreePath": path, "preview": preview}
    if created_at is not None:
        row["createdAt"] = created_at
    return row


class FakeOrca:
    def __init__(self, terminals, list_code=0, close_code=0):
        self.terminals = list(terminals)
        self.list_code = list_code
        self.close_code = close_code
        self.closes = []

    def __call__(self, args):
        if args[:2] == ["terminal", "list"]:
            return self.list_code, json.dumps({"result": {"terminals": self.terminals}})
        if args[:2] == ["terminal", "close"]:
            self.closes.append(args)
            return self.close_code, "{}"
        raise AssertionError("unexpected orca call: %r" % (args,))


def run_cli(orca, argv_tail):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = rst.main(["reap-stale-tabs"] + list(argv_tail), run=orca)
    return code, buf.getvalue()


class ReapStaleTabsTests(unittest.TestCase):
    def test_run_orca_decodes_utf8_on_every_host(self):
        # ORD-2084: on Windows the default decode is cp1252 and crashed on UTF-8 titles.
        seen = {}

        class Proc:
            returncode = 0
            stdout = "{}"

        def fake_run(argv, **kwargs):
            seen.update(kwargs)
            return Proc()

        real = rst.subprocess.run
        rst.subprocess.run = fake_run
        try:
            self.assertEqual(rst.run_orca(["terminal", "list", "--json"]), (0, "{}"))
        finally:
            rst.subprocess.run = real
        self.assertEqual(seen.get("encoding"), "utf-8")
        self.assertEqual(seen.get("errors"), "replace")

    def test_requires_explicit_title_filter(self):
        orca = FakeOrca([])
        code, out = run_cli(orca, [])
        self.assertEqual(code, 2)
        self.assertIn("usage:", out)
        self.assertEqual(orca.closes, [])

    def test_closes_finished_matching_automation_panes_only(self):
        panes = [
            claude_pane("term_1", "Zorca coordinator hourly tick", ctx=42,
                        footer="\u273b Saut\u00e9ed for 6m \u00b7 done 3:16 AM"),
            claude_pane("term_2", "Coordinator.md hourly tick", ctx=31,
                        footer="\u273b Brewed for 2m \u00b7 done 5:12 AM"),
            claude_pane("term_3", "Desktop coordinator session resume", ctx=41,
                        footer="\u273b Done \u00b7 done 4:50 AM"),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, [
            "--title-prefix", "Zorca coordinator",
            "--title", "Coordinator.md hourly tick",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.closes), 2)
        self.assertEqual(orca.closes[0], ["terminal", "close", "--terminal", "term_1", "--json"])
        self.assertEqual(orca.closes[1], ["terminal", "close", "--terminal", "term_2", "--json"])
        self.assertIn("closed 2", out)

    def test_closes_cache_cold_finished_pane(self):
        panes = [
            {
                "handle": "term_cold",
                "title": "Nightly day prep ORD-1792",
                "worktreePath": "/w/zorca",
                "preview": "[WAITING FOR YOU] Mac  Nightly day pre-  ctx 16%  cache COLD: 155k rewrite",
            }
        ]
        orca = FakeOrca(panes)
        code, _ = run_cli(orca, ["--title-prefix", "Nightly day prep"])
        self.assertEqual(code, 0)
        self.assertEqual(len(orca.closes), 1)

    def test_never_closes_working_pane(self):
        panes = [
            claude_pane("term_busy", "Zorca coordinator hourly tick", state="WORKING", ctx=40),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertIn("skipped 1", out)

    def test_never_closes_idle_without_finished_marker(self):
        panes = [
            claude_pane("term_fresh", "Zorca coordinator hourly tick", state="WAITING FOR YOU",
                        ctx=12, footer="Ready for your prompt"),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertIn("skipped 1", out)

    def test_never_closes_pane_with_permission_prompt(self):
        panes = [
            claude_pane("term_prompt", "Zorca coordinator hourly tick", state="WAITING FOR YOU",
                        ctx=40, extra="Do you want to proceed? Allow once / Allow always"),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertIn("skipped 1", out)

    def test_never_closes_codex_pane_even_if_title_matches(self):
        panes = [
            {
                "handle": "term_codex",
                "title": "Zorca coordinator grader",
                "worktreePath": "/w/zorca",
                "preview": "Worked for 32s\n> Ask Codex to do anything",
            }
        ]
        orca = FakeOrca(panes)
        code, _ = run_cli(orca, ["--title-prefix", "Zorca coordinator"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])

    def test_keep_newest_preserves_most_recent_pane(self):
        panes = [
            claude_pane("term_old", "Zorca coordinator hourly tick", created_at=100),
            claude_pane("term_new", "Zorca coordinator hourly tick", created_at=200),
            claude_pane("term_mid", "Zorca coordinator hourly tick", created_at=150),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator", "--keep-newest", "1"])
        self.assertEqual(code, 0)
        closed_handles = [c[3] for c in orca.closes]
        self.assertEqual(closed_handles, ["term_old", "term_mid"])
        self.assertIn("kept 1", out)

    def test_keep_newest_refuses_when_created_at_incomplete(self):
        panes = [
            claude_pane("term_a", "Zorca coordinator hourly tick", created_at=200),
            claude_pane("term_b", "Zorca coordinator hourly tick"),
            claude_pane("term_c", "Zorca coordinator hourly tick", created_at=100),
        ]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator", "--keep-newest", "1"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertIn("requires createdAt", out)
        self.assertIn("closed 0", out)

    def test_dry_run_closes_nothing(self):
        panes = [claude_pane("term_1", "Zorca coordinator hourly tick")]
        orca = FakeOrca(panes)
        code, out = run_cli(orca, ["--title-prefix", "Zorca coordinator", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(orca.closes, [])
        self.assertIn("would close term_1", out)

    def test_include_exited_shell_is_opt_in(self):
        panes = [
            {
                "handle": "term_sh",
                "title": "Nightly day prep",
                "worktreePath": "/w/zorca",
                "preview": "Resume this session with:\nclaude --resume abc\nzaal@Mac %",
            }
        ]
        orca1 = FakeOrca(panes)
        code1, _ = run_cli(orca1, ["--title", "Nightly day prep"])
        self.assertEqual(code1, 0)
        self.assertEqual(orca1.closes, [])

        orca2 = FakeOrca(panes)
        code2, _ = run_cli(orca2, ["--title", "Nightly day prep", "--include-exited-shell"])
        self.assertEqual(code2, 0)
        self.assertEqual(len(orca2.closes), 1)

    def test_path_filter_normalizes_windows_slashes(self):
        panes = [
            claude_pane("term_win", "Zorca coordinator hourly tick",
                        path=r"C:\Users\zaalp\orca\workspaces\zorca\zorca-desktop"),
            claude_pane("term_other", "Zorca coordinator hourly tick",
                        path=r"C:\Users\zaalp\orca\workspaces\other"),
        ]
        orca = FakeOrca(panes)
        code, _ = run_cli(orca, [
            "--title-prefix", "Zorca coordinator",
            "--path", "C:/Users/zaalp/orca/workspaces/zorca/zorca-desktop",
        ])
        self.assertEqual(code, 0)
        self.assertEqual([c[3] for c in orca.closes], ["term_win"])

    def test_orca_failure_still_exits_zero(self):
        orca = FakeOrca([], list_code=1)
        code, out = run_cli(orca, ["--title", "Nightly day prep"])
        self.assertEqual(code, 0)
        self.assertIn("could not run", out)


if __name__ == "__main__":
    argv = list(sys.argv[1:])
    target = TARGET
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--against" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    rst = load_module(target)
    unittest.main(argv=[sys.argv[0]] + rest)
