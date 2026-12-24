#!/usr/bin/env python3
"""Tests for scripts/iman-filer-check (ORD-2180). Standard library only. Ids are synthetic.

Run from the repo root:  python3 -m unittest scripts/test_iman_filer_check.py -v
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FILER = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"


class FilerCheck(unittest.TestCase):
    def check(self, setting, *contributors):
        """Run the script with a temporary home. setting: the file's bytes, or None for no file."""
        with tempfile.TemporaryDirectory() as home:
            if setting is not None:
                os.mkdir(os.path.join(home, ".zao"))
                with open(os.path.join(home, ".zao", "iman-lane-filer"), "wb") as f:
                    f.write(setting)
            r = subprocess.run([sys.executable, os.path.join(HERE, "iman-filer-check"), *contributors],
                               env=dict(os.environ, HOME=home, USERPROFILE=home),
                               capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        for value in (FILER, OTHER):
            self.assertNotIn(value, r.stdout)
        return r.returncode, r.stdout

    def assertFails(self, reason, setting, *contributors):
        code, out = self.check(setting, *contributors)
        self.assertEqual(code, 1)
        self.assertIn(reason, out)

    def test_allowed_filer_passes(self):
        for setting in (FILER.encode(), FILER.encode() + b"\r\n", b"\xef\xbb\xbf" + FILER.encode()):
            self.assertEqual(self.check(setting, "user://" + FILER, "user://" + FILER)[0], 0)

    def test_missing_setting_fails_closed(self):
        self.assertFails("is missing", None, "user://" + FILER)

    def test_unusable_setting_fails_closed(self):
        two = (FILER + "\n" + OTHER).encode()
        for setting in (b"", b"\n", b"<id>", two, FILER.encode("utf-16")):
            self.assertFails("is missing", setting, "user://" + FILER)

    def test_empty_setting_does_not_match_an_empty_contributor(self):
        self.assertFails("is missing", b"", "user://")

    def test_other_or_unreadable_contributor_fails(self):
        for bad in ("user://" + OTHER, FILER, "user://", ""):
            self.assertFails("not the allowed filer", FILER.encode(), "user://" + FILER, bad)

    def test_no_contributors_fails(self):
        self.assertFails("no contributors", FILER.encode())


class NoIdInRoleFile(unittest.TestCase):
    def test_role_file_holds_no_user_id(self):
        with open(os.path.join(HERE, "..", "roles", "iman-lanes.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("scripts/iman-filer-check", text)
        self.assertIsNone(re.search(r"user://[0-9a-f]{8}", text, re.IGNORECASE))


if __name__ == "__main__":
    unittest.main()
