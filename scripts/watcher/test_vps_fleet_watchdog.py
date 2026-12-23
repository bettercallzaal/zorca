#!/usr/bin/env python3
"""Offline unit tests for scripts/watcher/vps-fleet-watchdog.

Supports `--against FILE` for red-control verification.
"""
import importlib.machinery
import json
import shutil
import time
import importlib.util
import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "vps-fleet-watchdog")


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("vps_fleet_watchdog_ut", path)
    spec = importlib.util.spec_from_loader("vps_fleet_watchdog_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# Loaded on import, so test discovery works. --against reloads it below.
wd = load_mod(TARGET)


def healthy_snapshot():
    return {
        "generated_at": "04:59:56",
        "generated_date": "Fri Dec 11",
        "week_pct": 12,
        "total_working": 1,
        "system": {"zoe": "active", "ssd": {"size": "460G", "avail": "43G", "pct_free": 9}},
        "mac": {"reachable": True, "working_count": 1},
        "desktop": {"reachable": True, "working_count": 0},
        "prs": {"total_open": 10, "ready": [], "attention": []},
    }


class VpsFleetWatchdogTests(unittest.TestCase):
    def test_healthy_snapshot_emits_zero_alerts(self):
        now = 1_700_000_000.0
        alerts, state = wd.evaluate_snapshot(healthy_snapshot(), now - 60, {}, now)
        self.assertEqual(alerts, [])
        self.assertEqual(state["desktop_offline_streak"], 0)

    def test_stale_bridge_alerts_respects_cooldown_and_recovers(self):
        now = 1_700_000_000.0
        # 20 min old -> fires once
        alerts1, st1 = wd.evaluate_snapshot(healthy_snapshot(), now - 1200, {}, now, stale_seconds=900, cooldown_seconds=3600)
        self.assertEqual([a["key"] for a in alerts1], ["bridge_stale"])

        # 5 min later still stale -> suppressed by cooldown
        alerts2, st2 = wd.evaluate_snapshot(healthy_snapshot(), now - 1200, st1, now + 300, stale_seconds=900, cooldown_seconds=3600)
        self.assertEqual(alerts2, [])

        # Snapshot refreshes -> recovery notice queued once
        alerts3, st3 = wd.evaluate_snapshot(healthy_snapshot(), now + 580, st2, now + 600, stale_seconds=900, cooldown_seconds=3600)
        self.assertEqual([a["key"] for a in alerts3], ["bridge_stale_recovered"])

        # Next healthy check -> silent
        alerts4, _ = wd.evaluate_snapshot(healthy_snapshot(), now + 880, st3, now + 900, stale_seconds=900, cooldown_seconds=3600)
        self.assertEqual(alerts4, [])

    def test_desktop_offline_requires_consecutive_threshold_and_recovers(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["desktop"]["reachable"] = False

        # Miss 1: no alert yet
        a1, s1 = wd.evaluate_snapshot(snap, now - 30, {}, now, desktop_miss_threshold=2)
        self.assertEqual(a1, [])
        self.assertEqual(s1["desktop_offline_streak"], 1)

        # Miss 2: alerts
        a2, s2 = wd.evaluate_snapshot(snap, now + 270, s1, now + 300, desktop_miss_threshold=2)
        self.assertEqual([a["key"] for a in a2], ["desktop_offline"])

        # Desktop recovers
        snap["desktop"]["reachable"] = True
        a3, s3 = wd.evaluate_snapshot(snap, now + 570, s2, now + 600, desktop_miss_threshold=2)
        self.assertEqual([a["key"] for a in a3], ["desktop_offline_recovered"])
        self.assertEqual(s3["desktop_offline_streak"], 0)

    def test_low_ssd_and_quota_thresholds(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["system"]["ssd"]["avail"] = "16.5G"
        snap["week_pct"] = 92
        alerts, _ = wd.evaluate_snapshot(snap, now - 20, {}, now, min_ssd_gb=20.0, quota_warn_pct=80, quota_crit_pct=90)
        keys = {a["key"] for a in alerts}
        self.assertEqual(keys, {"mac_ssd_low", "quota_crit"})

    def test_ready_pr_stalled_2h_or_more_alerts_and_clears_when_it_leaves_the_ready_list(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/poidhz", "number": 274, "head": "c880ed9359ba"}]

        # First seen -> no alert yet
        a1, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now, pr_stall_seconds=7200)
        self.assertEqual(a1, [])

        # 2h + 1m later -> fires
        a2, s2 = wd.evaluate_snapshot(snap, now + 7250, s1, now + 7260, pr_stall_seconds=7200)
        self.assertEqual([a["key"] for a in a2], ["ready_pr_stalled"])
        self.assertIn("bettercallzaal/poidhz#274", a2[0]["message"])

        # Left the ready list (now listed under attention) -> clears tracking
        snap["prs"]["attention"] = snap["prs"]["ready"]
        snap["prs"]["ready"] = []
        a3, s3 = wd.evaluate_snapshot(snap, now + 7550, s2, now + 7560, pr_stall_seconds=7200)
        self.assertEqual(a3, [])
        self.assertEqual(s3["ready_first_seen"], {})

    def test_failed_recovery_send_keeps_recovery_pending(self):
        stale = None
        now = 1_000_000.0
        _, st = wd.evaluate_snapshot(stale, None, {}, now)
        self.assertTrue(st["active"]["bridge_stale"])
        # healthy snapshot: recovery notice is produced
        alerts, st2 = wd.evaluate_snapshot(healthy_snapshot(), now + 100, st, now + 100)
        rec = [a for a in alerts if a["key"] == "bridge_stale_recovered"]
        self.assertEqual(len(rec), 1)
        self.assertFalse(st2["active"]["bridge_stale"])
        # send failed: restore, so the next healthy check emits it again
        wd.restore_failed_delivery("bridge_stale_recovered", st2, st)
        self.assertTrue(st2["active"]["bridge_stale"])
        alerts2, st3 = wd.evaluate_snapshot(healthy_snapshot(), now + 200, st2, now + 200)
        self.assertEqual(len([a for a in alerts2 if a["key"] == "bridge_stale_recovered"]), 1)
        # delivered this time: no third notice
        alerts3, _ = wd.evaluate_snapshot(healthy_snapshot(), now + 300, st3, now + 300)
        self.assertEqual([a for a in alerts3 if a["key"] == "bridge_stale_recovered"], [])

    def test_second_pr_stalling_inside_first_pr_cooldown_is_reported(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        a_pr = {"repo": "bettercallzaal/zorca", "number": 1, "head": "aaaaaaaa11"}
        b_pr = {"repo": "bettercallzaal/zorca", "number": 2, "head": "bbbbbbbb22"}
        snap["prs"]["ready"] = [a_pr]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        # PR 1 stalls and is reported.
        a2, s2 = wd.evaluate_snapshot(snap, now + 7250, s1, now + 7260)
        self.assertEqual([a["key"] for a in a2], ["ready_pr_stalled"])
        # PR 2 appears while PR 1's cooldown runs.
        snap["prs"]["ready"] = [a_pr, b_pr]
        a3, s3 = wd.evaluate_snapshot(snap, now + 7550, s2, now + 7560)
        self.assertEqual(a3, [])
        # PR 2 crosses two hours, still inside PR 1's four-hour cooldown: it is reported, PR 1 is not repeated.
        a4, s4 = wd.evaluate_snapshot(snap, now + 14800, s3, now + 14810)
        self.assertEqual([a["key"] for a in a4], ["ready_pr_stalled"])
        self.assertIn("bettercallzaal/zorca#2", a4[0]["message"])
        self.assertNotIn("bettercallzaal/zorca#1 ", a4[0]["message"])
        # Both left the ready list: their keys leave the state.
        snap["prs"]["attention"] = [a_pr, b_pr]
        snap["prs"]["ready"] = []
        _, s5 = wd.evaluate_snapshot(snap, now + 15000, s4, now + 15010)
        self.assertEqual([k for k in s5["last_sent"] if k.startswith("ready_pr_stalled:")], [])
        self.assertEqual([k for k in s5["active"] if k.startswith("ready_pr_stalled:")], [])

    def test_failed_stalled_pr_send_restores_each_pr_cooldown(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 3, "head": "cccccccc33"}]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        a2, s2 = wd.evaluate_snapshot(snap, now + 7250, s1, now + 7260)
        self.assertEqual(len(a2), 1)
        wd.restore_failed_delivery(a2[0]["key"], s2, s1, keys=a2[0].get("keys"))
        # The send failed, so the next check retries.
        a3, _ = wd.evaluate_snapshot(snap, now + 7550, s2, now + 7560)
        self.assertEqual([a["key"] for a in a3], ["ready_pr_stalled"])

    def test_outage_returning_inside_cooldown_does_not_alert_again(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["desktop"]["reachable"] = False
        _, s1 = wd.evaluate_snapshot(snap, now - 30, {}, now)
        a2, s2 = wd.evaluate_snapshot(snap, now + 270, s1, now + 300)
        self.assertEqual([a["key"] for a in a2], ["desktop_offline"])
        snap["desktop"]["reachable"] = True
        a3, s3 = wd.evaluate_snapshot(snap, now + 570, s2, now + 600)
        self.assertEqual([a["key"] for a in a3], ["desktop_offline_recovered"])
        # Down again one hour later, inside the four-hour cooldown: no second alert.
        snap["desktop"]["reachable"] = False
        _, s4 = wd.evaluate_snapshot(snap, now + 3870, s3, now + 3900)
        a5, s5 = wd.evaluate_snapshot(snap, now + 4170, s4, now + 4200)
        self.assertEqual(a5, [])
        # After the cooldown it alerts again.
        a6, _ = wd.evaluate_snapshot(snap, now + 14700, s5, now + 14700)
        self.assertEqual([a["key"] for a in a6], ["desktop_offline"])

    def test_missing_desktop_reachable_claims_no_recovery(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["desktop"]["reachable"] = False
        _, s1 = wd.evaluate_snapshot(snap, now - 30, {}, now)
        _, s2 = wd.evaluate_snapshot(snap, now + 270, s1, now + 300)
        self.assertTrue(s2["active"]["desktop_offline"])
        del snap["desktop"]["reachable"]
        a3, s3 = wd.evaluate_snapshot(snap, now + 570, s2, now + 600)
        self.assertEqual(a3, [])
        self.assertTrue(s3["active"]["desktop_offline"])
        self.assertEqual(s3["desktop_offline_streak"], 2)

    def test_active_desktop_alert_stays_on_for_any_non_true_reachable(self):
        now = 1_700_000_000.0
        base = healthy_snapshot()
        base["desktop"]["reachable"] = False
        _, s1 = wd.evaluate_snapshot(base, now - 30, {}, now)
        _, s2 = wd.evaluate_snapshot(base, now + 270, s1, now + 300)
        self.assertTrue(s2["active"]["desktop_offline"])
        for value in (None, "yes", "true", 0, False):
            with self.subTest(reachable=value):
                snap = healthy_snapshot()
                snap["desktop"]["reachable"] = value
                alerts, s3 = wd.evaluate_snapshot(snap, now + 570, s2, now + 600)
                self.assertEqual([a for a in alerts if a["key"] == "desktop_offline_recovered"], [])
                self.assertTrue(s3["active"]["desktop_offline"])

    def test_failed_combined_send_through_main_restores_both_pr_cooldowns(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        snap_path = os.path.join(tmp, "fleet-state.json")
        state_path = os.path.join(tmp, "watchdog-state.json")
        env_path = os.path.join(tmp, "tg.env")
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [
            {"repo": "bettercallzaal/zorca", "number": 11, "head": "1111111111"},
            {"repo": "bettercallzaal/zorca", "number": 12, "head": "2222222222"},
        ]
        now = time.time()
        k11 = "ready_pr_stalled:bettercallzaal/zorca#11@11111111"
        k12 = "ready_pr_stalled:bettercallzaal/zorca#12@22222222"
        prior = {
            "ready_first_seen": {
                "bettercallzaal/zorca#11@11111111": now - 3 * 3600,
                "bettercallzaal/zorca#12@22222222": now - 3 * 3600,
            },
            # PR 11 was alerted 5 hours ago (cooldown over); PR 12 never.
            "last_sent": {k11: now - 5 * 3600},
            "active": {},
        }
        with open(snap_path, "w", encoding="utf-8") as fh:
            json.dump(snap, fh)
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(prior, fh)
        with open(env_path, "w", encoding="utf-8") as fh:
            fh.write('ZOE_BOT_TOKEN="000000:FAKE_TEST_TOKEN_NOT_REAL"\nZAAL_TELEGRAM_ID="FAKE_TEST_CHAT_ID"\n')
        calls = []

        def broken_opener(req, timeout=15):
            calls.append(1)
            raise OSError("network down")

        rc = wd.main(["--snapshot", snap_path, "--state", state_path, "--tg-env", env_path], opener=broken_opener)
        self.assertEqual(rc, 1)
        self.assertEqual(len(calls), 1)  # one combined message for both PRs
        with open(state_path, encoding="utf-8") as fh:
            after = json.load(fh)
        sent = after.get("last_sent") or {}
        self.assertEqual(sent.get(k11), prior["last_sent"][k11])
        self.assertNotIn(k12, sent)

    def test_stalled_alert_has_no_link_without_dashboard_url(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 5, "head": "5555555555"}]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        a2, _ = wd.evaluate_snapshot(snap, now + 7250, s1, now + 7260)
        self.assertNotIn("Dashboard", a2[0]["message"])
        self.assertNotIn("100.", a2[0]["message"])
        a3, _ = wd.evaluate_snapshot(snap, now + 7250, s1, now + 7260, dashboard_url="http://dash.example")
        self.assertIn("Dashboard: http://dash.example", a3[0]["message"])

    def test_parse_size_gb_accepts_macos_df_units(self):
        for raw, want in (("18Gi", 18.0), ("18.5Gi", 18.5), ("43G", 43.0), ("43GB", 43.0), ("18GiB", 18.0), ("900Mi", 900 / 1024.0), ("1Ti", 1024.0), (12, 12.0)):
            with self.subTest(raw=raw):
                self.assertAlmostEqual(wd.parse_size_gb(raw), want)
        for raw in ("", "Gi", "18Xi", "18 G B", None):
            with self.subTest(raw=raw):
                self.assertIsNone(wd.parse_size_gb(raw))

    def test_low_ssd_alert_fires_for_macos_gi_units(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["system"]["ssd"]["avail"] = "18.5Gi"
        alerts, _ = wd.evaluate_snapshot(snap, now - 20, {}, now, min_ssd_gb=20.0)
        self.assertEqual([a["key"] for a in alerts], ["mac_ssd_low"])

    def test_pr_stall_boundary_is_two_hours_or_more(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 8, "head": "8888888888"}]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        before, _ = wd.evaluate_snapshot(snap, now + 7199, s1, now + 7199)
        self.assertEqual(before, [])
        at, _ = wd.evaluate_snapshot(snap, now + 7200, s1, now + 7200)
        self.assertEqual([a["key"] for a in at], ["ready_pr_stalled"])

    def test_combined_alert_names_five_and_counts_the_rest_but_marks_all_sent(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": n, "head": f"{n:010d}"} for n in range(1, 8)]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        alerts, s2 = wd.evaluate_snapshot(snap, now + 7200, s1, now + 7200)
        self.assertEqual(len(alerts), 1)
        msg = alerts[0]["message"]
        self.assertIn("CLEAN PR(s) on the ready list 2h or more: ", msg)
        self.assertNotIn("waiting to merge", msg)
        self.assertIn("(+2 more)", msg)
        # Exactly 5 PR labels, and they are the first 5 due PRs.
        self.assertEqual(msg.count("bettercallzaal/zorca#"), 5)
        for n in range(1, 6):
            self.assertIn(f"bettercallzaal/zorca#{n} (", msg)
        for n in (6, 7):
            self.assertNotIn(f"bettercallzaal/zorca#{n} (", msg)
        self.assertEqual(len(alerts[0]["keys"]), 7)
        self.assertEqual(len([k for k in s2["last_sent"] if k.startswith("ready_pr_stalled:")]), 7)

    def test_replayed_snapshot_is_one_desktop_reading(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["desktop"]["reachable"] = False
        _, s1 = wd.evaluate_snapshot(snap, now - 30, {}, now)
        a2, s2 = wd.evaluate_snapshot(snap, now - 30, s1, now + 60)
        self.assertEqual(a2, [])
        self.assertEqual(s2["desktop_offline_streak"], 1)
        # A check with no snapshot in between keeps the last reading's identity.
        _, s3 = wd.evaluate_snapshot(None, None, s2, now + 70)
        a4, s4 = wd.evaluate_snapshot(snap, now - 30, s3, now + 90)
        self.assertNotIn("desktop_offline", [a["key"] for a in a4])
        # A new push is a second reading.
        a5, _ = wd.evaluate_snapshot(snap, now + 100, s4, now + 120)
        self.assertEqual([a["key"] for a in a5], ["desktop_offline"])

    def test_incomplete_pr_read_keeps_stall_timers(self):
        now = 1_700_000_000.0
        pr = {"repo": "bettercallzaal/zorca", "number": 9, "head": "9999999999"}
        full = healthy_snapshot()
        full["prs"] = {"inspected": 1, "ready": [pr], "attention": []}
        for name, prs in (
            ("loading", {"inspected": 0, "ready": [], "attention": []}),
            ("failed lookup", {"inspected": 1, "ready": [], "attention": []}),
            ("no ready list", {"total_open": 1}),
        ):
            with self.subTest(name):
                gap = healthy_snapshot()
                gap["prs"] = prs
                _, s1 = wd.evaluate_snapshot(full, now - 10, {}, now)
                _, s2 = wd.evaluate_snapshot(gap, now + 3590, s1, now + 3600)
                a3, s3 = wd.evaluate_snapshot(full, now + 7290, s2, now + 7300)
                self.assertEqual([a["key"] for a in a3], ["ready_pr_stalled"])
                # A gap after the alert keeps its cooldown.
                _, s4 = wd.evaluate_snapshot(gap, now + 7390, s3, now + 7400)
                a5, s5 = wd.evaluate_snapshot(full, now + 7490, s4, now + 7500)
                self.assertEqual(a5, [])
        # A complete read without the PR still drops it.
        left = healthy_snapshot()
        left["prs"] = {"inspected": 1, "ready": [], "attention": [pr]}
        _, s6 = wd.evaluate_snapshot(left, now + 7590, s5, now + 7600)
        self.assertEqual(s6["ready_first_seen"], {})
        self.assertEqual([k for k in s6["last_sent"] if k.startswith("ready_pr_stalled:")], [])

    def test_future_snapshot_time_is_not_fresh(self):
        now = 1_700_000_000.0
        alerts, state = wd.evaluate_snapshot(healthy_snapshot(), now + 86400, {}, now)
        self.assertEqual([a["key"] for a in alerts], ["bridge_stale"])
        self.assertIn("in the future", alerts[0]["message"])
        self.assertTrue(state["active"]["bridge_stale"])
        # A file written just after the clock was read is still fresh.
        alerts, _ = wd.evaluate_snapshot(healthy_snapshot(), now + 2, {}, now)
        self.assertEqual(alerts, [])

    def test_future_state_times_do_not_hide_alerts(self):
        # The clock moved back 18 hours: stored times are now in the future.
        now = 1_700_000_000.0
        ahead = now + 18 * 3600
        pr = {"repo": "bettercallzaal/zorca", "number": 6, "head": "6666666666"}
        pkey = "bettercallzaal/zorca#6@66666666"
        state = {
            "last_sent": {"bridge_stale": ahead},
            "ready_first_seen": {pkey: ahead},
        }
        alerts, _ = wd.evaluate_snapshot(None, None, state, now)
        self.assertEqual([a["key"] for a in alerts], ["bridge_stale"])
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [pr]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, state, now)
        self.assertEqual(s1["ready_first_seen"][pkey], now)
        a2, _ = wd.evaluate_snapshot(snap, now + 7190, s1, now + 7200)
        self.assertEqual([a["key"] for a in a2], ["ready_pr_stalled"])

    def test_short_pr_list_keeps_unseen_timers_for_a_set_time(self):
        # One owner's search failed: the list is short but looks complete.
        now = 1_700_000_000.0
        mine = {"repo": "bettercallzaal/zorca", "number": 9, "head": "9999999999"}
        other = {"repo": "ZAODEVZ/zorca", "number": 4, "head": "4444444444"}
        both = healthy_snapshot()
        both["prs"] = {"inspected": 2, "ready": [mine, other], "attention": []}
        short = healthy_snapshot()
        short["prs"] = {"inspected": 1, "ready": [mine], "attention": []}
        _, s1 = wd.evaluate_snapshot(both, now - 10, {}, now)
        _, s2 = wd.evaluate_snapshot(short, now + 3590, s1, now + 3600)
        a3, s3 = wd.evaluate_snapshot(both, now + 7190, s2, now + 7200)
        self.assertIn("ZAODEVZ/zorca#4", a3[0]["message"])
        # A short read after the alert keeps that PR's cooldown.
        _, s4 = wd.evaluate_snapshot(short, now + 7290, s3, now + 7300)
        a5, s5 = wd.evaluate_snapshot(both, now + 7390, s4, now + 7400)
        self.assertEqual(a5, [])
        # Unseen for the whole keep time: the timer and the cooldown are dropped.
        gone = now + 7400 + wd.PR_UNSEEN_KEEP_SECONDS
        _, s6 = wd.evaluate_snapshot(short, gone - 1, s5, gone)
        self.assertEqual(list(s6["ready_first_seen"]), ["bettercallzaal/zorca#9@99999999"])
        self.assertEqual(list(s6["ready_last_seen"]), ["bettercallzaal/zorca#9@99999999"])
        self.assertEqual([k for k in s6["last_sent"] if "ZAODEVZ" in k], [])

    def test_new_head_drops_the_old_head_timer_at_once(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 9, "head": "1111111111"}]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 9, "head": "2222222222"}]
        _, s2 = wd.evaluate_snapshot(snap, now + 50, s1, now + 60)
        self.assertEqual(list(s2["ready_first_seen"]), ["bettercallzaal/zorca#9@22222222"])

    def test_bad_files_and_export_credentials(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        snap_path, state_path, env_path = (os.path.join(tmp, n) for n in ("fleet.json", "state.json", "tg.env"))
        with open(env_path, "w", encoding="utf-8") as fh:
            fh.write('export ZOE_BOT_TOKEN="000000:FAKE_TEST_TOKEN_NOT_REAL"\nexport ZAAL_TELEGRAM_ID=FAKE_TEST_CHAT_ID\n')
        self.assertEqual(wd.load_tg_creds(env_path), ("000000:FAKE_TEST_TOKEN_NOT_REAL", "FAKE_TEST_CHAT_ID"))
        sent = []

        def broken_opener(req, timeout=15):
            sent.append(req.data)
            raise OSError("network down")

        for body in ("[1, 2]", "{not json"):
            with self.subTest(body=body):
                for path, text in ((snap_path, body), (state_path, "{}")):
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                rc = wd.main(["--snapshot", snap_path, "--state", state_path, "--tg-env", env_path], opener=broken_opener)
                self.assertEqual(rc, 1)
                self.assertIn(b"unreadable", sent[-1])
                self.assertNotIn(b"0m+old", sent[-1])

    def test_unknown_mergeable_keeps_timer_and_cooldown(self):
        now = 1_700_000_000.0
        pr = {"repo": "bettercallzaal/zorca", "number": 9, "head": "9999999999",
              "mergeable": "MERGEABLE", "verdict": "CLEAN", "verdict_pinned": True,
              "ci": "GREEN", "draft": False, "title": "fix"}
        ready = healthy_snapshot()
        ready["prs"] = {"inspected": 1, "ready": [pr], "attention": []}
        unknown = healthy_snapshot()
        unknown["prs"] = {"inspected": 1, "ready": [], "attention": [{**pr, "mergeable": "UNKNOWN"}]}
        _, st = wd.evaluate_snapshot(ready, now - 10, {}, now)
        # Two UNKNOWN reads before two hours: the clock keeps running.
        for t in (3600, 3900):
            alerts, st = wd.evaluate_snapshot(unknown, now + t - 10, st, now + t)
            self.assertEqual(alerts, [])
        alerts, st = wd.evaluate_snapshot(ready, now + 7190, st, now + 7200)
        self.assertEqual([a["key"] for a in alerts], ["ready_pr_stalled"])
        # One UNKNOWN read after the alert keeps its cooldown.
        _, st = wd.evaluate_snapshot(unknown, now + 7490, st, now + 7500)
        alerts, st = wd.evaluate_snapshot(ready, now + 7790, st, now + 7800)
        self.assertEqual(alerts, [])
        # UNKNOWN with red CI has left the ready list for a real reason.
        red = healthy_snapshot()
        red["prs"] = {"inspected": 1, "ready": [], "attention": [{**pr, "mergeable": "UNKNOWN", "ci": "RED(t)"}]}
        _, st = wd.evaluate_snapshot(red, now + 7890, st, now + 7900)
        self.assertEqual(st["ready_first_seen"], {})

    def test_flapping_sends_one_alert_and_one_recovery(self):
        now = 1_700_000_000.0
        for name, key, bad, good in (
            ("desktop", "desktop_offline", ("desktop", {"reachable": False}), ("desktop", {"reachable": True})),
            ("ssd", "mac_ssd_low", ("system", {"ssd": {"avail": "19G"}}), ("system", {"ssd": {"avail": "20G"}})),
        ):
            with self.subTest(name):
                st, keys, t = {}, [], now
                for _ in range(6):
                    for block, value in (bad, bad, good):
                        t += 300
                        snap = healthy_snapshot()
                        snap[block] = value
                        alerts, st = wd.evaluate_snapshot(snap, t - 10, st, t)
                        keys += [a["key"] for a in alerts]
                self.assertEqual(keys, [key, f"{key}_recovered"])

    def test_alert_that_was_never_sent_gets_no_recovery(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["system"]["ssd"]["avail"] = "10G"
        alerts, st = wd.evaluate_snapshot(snap, now - 10, {}, now)
        wd.restore_failed_delivery(alerts[0]["key"], st, {})
        alerts, _ = wd.evaluate_snapshot(healthy_snapshot(), now + 290, st, now + 300)
        self.assertEqual(alerts, [])

    def test_snapshot_without_needed_fields_is_not_ok_and_claims_no_recovery(self):
        now = 1_700_000_000.0
        _, down = wd.evaluate_snapshot(None, None, {}, now)
        partial = [{}]
        for block in ("system", "desktop", "prs"):
            snap = healthy_snapshot()
            del snap[block]
            partial.append(snap)
        for snap in partial:
            with self.subTest(keys=sorted(snap)):
                alerts, _ = wd.evaluate_snapshot(snap, now - 10, {}, now)
                self.assertEqual([a["key"] for a in alerts], ["bridge_stale"])
                alerts, _ = wd.evaluate_snapshot(snap, now + 290, down, now + 300)
                self.assertEqual(alerts, [])

    def test_incomplete_read_keeps_timers_past_the_keep_time(self):
        now = 1_700_000_000.0
        pr = {"repo": "bettercallzaal/zorca", "number": 9, "head": "9999999999"}
        full = healthy_snapshot()
        full["prs"] = {"inspected": 1, "ready": [pr], "attention": []}
        _, s1 = wd.evaluate_snapshot(full, now - 10, {}, now)
        later = now + wd.PR_UNSEEN_KEEP_SECONDS + 3600
        for name, prs in (
            ("loading", {"inspected": 0, "ready": [], "attention": []}),
            ("failed lookup", {"inspected": 1, "ready": [], "attention": []}),
            ("no ready list", {"total_open": 1}),
        ):
            with self.subTest(name):
                gap = healthy_snapshot()
                gap["prs"] = prs
                _, s2 = wd.evaluate_snapshot(gap, later - 10, s1, later)
                self.assertEqual(s2["ready_first_seen"], s1["ready_first_seen"])

    def test_stale_snapshot_keeps_pr_timers(self):
        now = 1_700_000_000.0
        snap = healthy_snapshot()
        snap["prs"]["ready"] = [{"repo": "bettercallzaal/zorca", "number": 9, "head": "9999999999"}]
        _, s1 = wd.evaluate_snapshot(snap, now - 10, {}, now)
        _, s2 = wd.evaluate_snapshot(snap, now - 10, s1, now + 3600)
        self.assertEqual(s2["ready_first_seen"], s1["ready_first_seen"])
        self.assertEqual(s2["ready_last_seen"], s1["ready_last_seen"])
        alerts, _ = wd.evaluate_snapshot(snap, now + 7190, s2, now + 7200)
        self.assertIn("ready_pr_stalled", [a["key"] for a in alerts])

    def _run_main(self, state_path, tmp, fail=False):
        snap_path, env_path = os.path.join(tmp, "fleet.json"), os.path.join(tmp, "tg.env")
        snap = healthy_snapshot()
        snap["system"]["ssd"]["avail"] = "10G"
        with open(snap_path, "w", encoding="utf-8") as fh:
            json.dump(snap, fh)
        with open(env_path, "w", encoding="utf-8") as fh:
            fh.write("ZOE_BOT_TOKEN=000000:FAKE_TEST_TOKEN_NOT_REAL\nZAAL_TELEGRAM_ID=FAKE_TEST_CHAT_ID\n")
        sent = []

        class Reply:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(req, timeout=15):
            sent.append(urllib.parse.parse_qs(req.data.decode())["text"][0])
            if fail:
                raise OSError("network down")
            return Reply()

        rc = wd.main(["--snapshot", snap_path, "--state", state_path, "--tg-env", env_path], opener=opener)
        return rc, sent

    def _temp_dir(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        patcher = mock.patch.object(wd.tempfile, "gettempdir", return_value=tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        return tmp

    def test_unreadable_state_sends_one_alert_and_leaves_the_file(self):
        for body in ("{not json", "[1]", ""):
            with self.subTest(body=body):
                tmp = self._temp_dir()
                state_path = os.path.join(tmp, "state.json")
                with open(state_path, "w", encoding="utf-8") as fh:
                    fh.write(body)
                rc, sent = self._run_main(state_path, tmp)
                self.assertEqual((rc, len(sent)), (1, 1))
                self.assertIn("cannot be read", sent[0])
                rc, sent = self._run_main(state_path, tmp)
                self.assertEqual((rc, sent), (1, []))
                with open(state_path, encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), body)

    def test_unsavable_state_sends_one_alert_and_nothing_else(self):
        tmp = self._temp_dir()
        # The parent of the state path is a file, so no save can succeed.
        blocker = os.path.join(tmp, "blocker")
        with open(blocker, "w", encoding="utf-8") as fh:
            fh.write("x")
        state_path = os.path.join(blocker, "state.json")
        with mock.patch.object(wd, "load_state", return_value=({}, None)):
            rc, sent = self._run_main(state_path, tmp)
            self.assertEqual((rc, len(sent)), (1, 1))
            self.assertIn("cannot be saved", sent[0])
            self.assertNotIn("SSD", sent[0])
            rc, sent = self._run_main(state_path, tmp)
            self.assertEqual((rc, sent), (1, []))

    def test_failed_state_alert_is_tried_again(self):
        tmp = self._temp_dir()
        state_path = os.path.join(tmp, "state.json")
        with open(state_path, "w", encoding="utf-8") as fh:
            fh.write("[]")
        for _ in range(2):
            rc, sent = self._run_main(state_path, tmp, fail=True)
            self.assertEqual((rc, len(sent)), (1, 1))

    def test_send_telegram_error_never_leaks_bot_token(self):
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tf:
            tf.write('ZOE_BOT_TOKEN="000000:FAKE_TEST_TOKEN_NOT_REAL"\nZAAL_TELEGRAM_ID="FAKE_TEST_CHAT_ID"\n')
            env_path = tf.name
        try:
            def broken_opener(req, timeout=15):
                raise RuntimeError("boom with url " + req.full_url)

            ok, note = wd.send_telegram("hello", env_path=env_path, opener=broken_opener)
            self.assertFalse(ok)
            self.assertNotIn("FAKE_TEST_TOKEN_NOT_REAL", note)
        finally:
            os.unlink(env_path)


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
    wd = load_mod(target)
    unittest.main(argv=[sys.argv[0]] + rest)
