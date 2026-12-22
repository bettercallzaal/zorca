#!/usr/bin/env python3
"""Tests for scripts/factory/capacity_check.py. No network.

Run: python3 scripts/factory/test_capacity_check.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import capacity_check as cc  # noqa: E402

GOOD = {
    "subscription": "codex", "window": "seven_day", "used_pct": 93, "remaining_pct": 7,
    "resets_at": "2026-12-22T16:10:00Z", "source": "codex pane status line",
    "observedAt": "2026-12-18T15:35:00Z", "state": "measured",
}


class FromRaw(unittest.TestCase):
    def test_left_means_remaining(self):
        self.assertEqual(cc.from_raw("weekly limit: 7% left"), (93, 7))

    def test_statusline_week_means_used(self):
        self.assertEqual(cc.from_raw("week 6%"), (6, 94))

    def test_explicit_used(self):
        self.assertEqual(cc.from_raw("6% used"), (6, 94))

    def test_bare_number_is_refused(self):
        with self.assertRaises(ValueError):
            cc.from_raw("7%")

    def test_out_of_range_is_refused(self):
        with self.assertRaises(ValueError):
            cc.from_raw("140% left")


class Validate(unittest.TestCase):
    def test_good_entry(self):
        self.assertEqual(cc.validate(GOOD), [])

    def test_sum_must_be_100(self):
        self.assertIn("used_pct plus remaining_pct must be 100",
                      cc.validate(dict(GOOD, remaining_pct=93)))

    def test_measured_needs_both(self):
        e = dict(GOOD)
        del e["remaining_pct"]
        self.assertIn("measured entry needs both used_pct and remaining_pct", cc.validate(e))

    def test_unchecked_carries_no_numbers(self):
        e = {"subscription": "gemini", "window": "other", "source": "not read",
             "observedAt": "2026-12-18T15:35:00Z", "state": "UNCHECKED", "used_pct": 10}
        self.assertIn("UNCHECKED entry must not carry percentages", cc.validate(e))

    def test_unchecked_without_numbers_is_valid(self):
        e = {"subscription": "gemini", "window": "other", "source": "not read",
             "observedAt": "2026-12-18T15:35:00Z", "state": "UNCHECKED"}
        self.assertEqual(cc.validate(e), [])

    def test_bad_state_and_time(self):
        problems = cc.validate(dict(GOOD, state="green", observedAt="yesterday"))
        self.assertTrue(any("state must be" in p for p in problems))
        self.assertTrue(any("observedAt is not ISO-8601" in p for p in problems))

    def test_out_of_range_is_refused_even_when_sum_is_100(self):
        for used, left in ((130, -30), (-30, 130), (101, -1)):
            problems = cc.validate(dict(GOOD, used_pct=used, remaining_pct=left))
            self.assertTrue(any("must be a whole number 0 to 100" in p for p in problems), (used, left))

    def test_bool_is_not_a_percentage(self):
        self.assertTrue(cc.validate(dict(GOOD, used_pct=True, remaining_pct=False)))


class Label(unittest.TestCase):
    def test_label_says_both(self):
        text = cc.label(GOOD)
        self.assertIn("93% used, 7% remaining", text)

    def test_unchecked_label(self):
        self.assertEqual(cc.label({"subscription": "gemini", "state": "UNCHECKED"}), "gemini: UNCHECKED")


class Cli(unittest.TestCase):
    def run_cli(self, payload):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump(payload, fh)
        try:
            return subprocess.run([sys.executable, os.path.join(HERE, "capacity_check.py"), fh.name],
                                  capture_output=True, text=True)
        finally:
            os.unlink(fh.name)

    def test_example_file_passes(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "capacity_check.py"),
                            os.path.join(HERE, "capacity.example.json")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_bad_entry_fails(self):
        r = self.run_cli({"capacity": [dict(GOOD, remaining_pct=50)]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL codex", r.stdout)

    def test_malformed_file_fails(self):
        for payload in ({}, [], {"capacty": [1]}, {"capacity": {}}, {"capacity": ""}, {"capacity": []}, None):
            r = self.run_cli(payload)
            self.assertEqual(r.returncode, 1, payload)
            self.assertIn("FAIL file", r.stdout, payload)



class ContractAlignment(unittest.TestCase):
    """Matches the agreed contract (ORD-2465): camelCase time, no extra fields."""

    def test_snake_case_time_is_refused(self):
        entry = dict(GOOD)
        entry["observed_at"] = entry.pop("observedAt")
        problems = cc.validate(entry)
        self.assertIn("missing observedAt", problems)
        self.assertIn("field not allowed: observed_at", problems)

    def test_unknown_field_is_refused(self):
        self.assertIn("field not allowed: note", cc.validate(dict(GOOD, note="x")))

    def test_subscription_must_be_logical(self):
        self.assertIn("subscription must be a logical name", cc.validate(dict(GOOD, subscription="Codex Pro")))

    def test_source_length_cap(self):
        self.assertIn("source must be 1 to 120 characters", cc.validate(dict(GOOD, source="x" * 121)))


class ReviewFixes(unittest.TestCase):
    """Neon review of 64c93589 (ORD-2466)."""

    def test_trailing_newline_in_subscription_is_refused(self):
        self.assertIn("subscription must be a logical name", cc.validate(dict(GOOD, subscription="codex\n")))

    def test_date_without_time_is_refused(self):
        for v in ("2000-01-01", "20000101"):
            self.assertTrue(any("observedAt is not ISO-8601" in p for p in cc.validate(dict(GOOD, observedAt=v))), v)

    def test_sum_error_shows_beside_other_errors(self):
        problems = cc.validate(dict(GOOD, used_pct=50, remaining_pct=10, window="daily"))
        self.assertIn("used_pct plus remaining_pct must be 100", problems)

    def test_raw_numbers_need_a_clean_start(self):
        for text in ("1000% left", "-5% used", "1.5% used"):
            with self.assertRaises(ValueError, msg=text):
                cc.from_raw(text)

if __name__ == "__main__":
    unittest.main()
