#!/usr/bin/env python3
"""Offline unit tests for scripts/watcher/vps-fleet-watchdog.

Supports `--against FILE` for red-control verification.
"""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "vps-fleet-watchdog")


def load_mod(path):
    loader = importlib.machinery.SourceFileLoader("vps_fleet_watchdog_ut", path)
    spec = importlib.util.spec_from_loader("vps_fleet_watchdog_ut", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


wd = None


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

        # Snapshot refreshes -> recovery notice sent once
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

    def test_ready_pr_stalled_over_2h_alerts_and_clears_when_merged(self):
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

        # Merged (ready list empty) -> clears tracking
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

    def test_send_telegram_error_never_leaks_bot_token(self):
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tf:
            tf.write('ZOE_BOT_TOKEN="123456:FAKE_SECRET_TOKEN_XYZ"\nZAAL_TELEGRAM_ID="99999"\n')
            env_path = tf.name
        try:
            def broken_opener(req, timeout=15):
                raise RuntimeError("boom with url " + req.full_url)

            ok, note = wd.send_telegram("hello", env_path=env_path, opener=broken_opener)
            self.assertFalse(ok)
            self.assertNotIn("FAKE_SECRET_TOKEN_XYZ", note)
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
