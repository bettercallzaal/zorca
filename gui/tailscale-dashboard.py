#!/usr/bin/env python3
"""ZAO Tailscale Command Dashboard — read-only live fleet view on any device.

Serves a mobile-first, PWA-ready HTML dashboard + live JSON API over Tailscale
(defaults to the local Tailscale IPv4 from `tailscale ip -4`, falling back to
127.0.0.1). Pure Python 3 standard library. Strictly read-only: no mutations,
no secrets, no private finance numbers.

Endpoints:
  GET /             Mobile-first dark Mission Control UI (15s live JSON poll)
  GET /api/state    Live JSON snapshot (?refresh=1 triggers fresh GitHub pull)
  GET /health       {"ok": true, "ts_ip": "..."}

Usage:
  gui/tailscale-dashboard.py [--host IP] [--port 8787] [--no-gh] [--render-once OUT] [--local mac|desktop]

Run on the Mac (default), it lists local panes as the Mac and reaches the Desktop
through ORCA_ENVIRONMENT=desktop. Run on the Desktop with --local desktop, it lists
local panes as the Desktop and reaches the Mac through ORCA_ENVIRONMENT=mac.
"""
import argparse
import datetime
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DEFAULT_PORT = 8787
GH_CACHE_TTL = 90
GH_INSPECT_LIMIT = 24
ORCA_FALLBACK = "/Applications/Orca.app/Contents/Resources/bin/orca"
STATE_RE = re.compile(r"\[([A-Z][A-Z ]+)\][^\n]*?ctx (\d+)%")
WEEK_RE = re.compile(r"week (\d+)%")
VERDICT_RE = re.compile(r"\b(CLEAN|NEEDS_WORK|BLOCKED|SUPERSEDED)\b")


def parse_pinned_verdict(comments, head):
    """Return (verdict, pinned) from comments.

    Only a verdict whose first non-empty line carries the full 40-character
    current PR head SHA counts as a fresh pinned verdict (per the seat verdict
    convention). Short SHA prefixes and stale CLEAN comments on older commits
    return ('STALE_GRADE', False) so changed code never shows Ready.
    """
    head_l = (head or "").strip().lower()
    valid_full = len(head_l) == 40 and all(ch in "0123456789abcdef" for ch in head_l)
    for c in reversed(comments or []):
        body = c.get("body") or ""
        first_line = ""
        for ln in body.splitlines():
            if ln.strip():
                first_line = ln.strip()
                break
        m = VERDICT_RE.search(first_line)
        if not m:
            continue
        verdict = m.group(1)
        fl_lower = first_line.lower()
        pinned = bool(valid_full and head_l in fl_lower)
        if pinned:
            return verdict, True
        return ("STALE_GRADE" if verdict == "CLEAN" else verdict), False
    return "UNGRADED", False


def is_pr_strictly_ready(row):
    """Strict Ready-to-Merge gate: pinned CLEAN + MERGEABLE + GREEN CI + not draft/HOLD."""
    is_hold = (
        "HOLD" in (row.get("title") or "").upper()
        or (row.get("repo") == "bettercallzaal/CoCConcertZ" and row.get("number") == 109)
    )
    return (
        row.get("verdict") == "CLEAN"
        and bool(row.get("verdict_pinned"))
        and row.get("mergeable") == "MERGEABLE"
        and row.get("ci") == "GREEN"
        and not row.get("draft")
        and not is_hold
    )


def which_bin(name, fallback=None):
    found = shutil.which(name)
    if found:
        return found
    if fallback and os.path.exists(fallback):
        return fallback
    return name


def run_cmd(args, env=None, timeout=12):
    try:
        proc = subprocess.run(
            list(args), capture_output=True, text=True, timeout=timeout, env=env,
            encoding="utf-8", errors="replace",
        )
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as err:
        return 1, "", str(err)


def detect_tailscale_ip(run=run_cmd):
    code, out, _ = run([which_bin("tailscale"), "ip", "-4"], timeout=5)
    if code == 0:
        for line in out.splitlines():
            ip = line.strip()
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                return ip
    return "127.0.0.1"


def parse_pane(term):
    preview = term.get("preview") or ""
    matches = STATE_RE.findall(preview)
    state, ctx = (matches[-1][0].strip(), int(matches[-1][1])) if matches else (None, None)
    week_m = WEEK_RE.findall(preview)
    week = int(week_m[-1]) if week_m else None
    is_codex = "Ask Codex" in preview or "GPT-" in preview
    cold = "cache COLD" in preview
    if state is None:
        state = "CODEX" if is_codex else "SHELL"
    tail_lines = [ln.strip() for ln in preview.splitlines() if ln.strip()]
    snippet = ""
    for ln in reversed(tail_lines):
        if (
            ln.startswith("[")
            or ln.startswith("load ")
            or "auto mode" in ln
            or "manual mode" in ln
            or "zao-numbers" in ln
            or ln.startswith("──")
            or ln == "❯"
            or ln.startswith("? for shortcuts")
        ):
            continue
        snippet = ln[:140]
        break
    return {
        "handle": term.get("handle") or "",
        "title": term.get("title") or "(untitled)",
        "state": state,
        "ctx": ctx,
        "week": week,
        "cold": cold,
        "snippet": snippet,
    }


def collect_orca_host(env_name=None, run=run_cmd):
    orca = which_bin("orca", ORCA_FALLBACK)
    env = os.environ.copy()
    if env_name:
        env["ORCA_ENVIRONMENT"] = env_name
    code, out, err = run([orca, "terminal", "list", "--json"], env=env, timeout=10)
    if code != 0:
        return {
            "reachable": False,
            "error": (err or out or f"exit {code}").strip()[:140],
            "panes": [],
            "automations": [],
            "working_count": 0,
        }
    try:
        data = json.loads(out)
        terms = (data.get("result") or {}).get("terminals") or []
    except Exception as parse_err:
        return {
            "reachable": False,
            "error": str(parse_err)[:140],
            "panes": [],
            "automations": [],
            "working_count": 0,
        }
    panes = [parse_pane(t) for t in terms]
    # Sort WORKING first, then CODEX, then WAITING FOR YOU by ctx desc, then SHELL
    order = {"WORKING": 0, "CODEX": 1, "WAITING FOR YOU": 2, "SHELL": 3}
    panes.sort(key=lambda p: (order.get(p["state"], 4), -(p["ctx"] or -1), p["title"].lower()))
    working_count = sum(1 for p in panes if p["state"] == "WORKING")

    acode, aout, _ = run([orca, "automations", "list", "--json"], env=env, timeout=10)
    autos = []
    if acode == 0:
        try:
            adata = json.loads(aout)
            for a in (adata.get("result") or {}).get("automations") or []:
                pre = (a.get("precheck") or {}).get("command") or ""
                if "pane-reset" in pre:
                    pre_tag = "pane-reset"
                elif "reap-stale-tabs" in pre:
                    pre_tag = "reap-stale-tabs"
                elif pre:
                    pre_tag = "custom"
                else:
                    pre_tag = "none"
                autos.append({
                    "name": a.get("name") or "",
                    "enabled": bool(a.get("enabled")),
                    "reuse": bool(a.get("reuseSession")),
                    "precheck": pre_tag,
                    "rrule": a.get("rrule") or "",
                })
        except Exception:
            pass
    return {
        "reachable": True,
        "error": None,
        "panes": panes,
        "automations": autos,
        "working_count": working_count,
    }


def _read_preview_md(path, max_lines=32, max_chars=2400):
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        lines = raw.splitlines()[:max_lines]
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n..."
        return text
    except Exception:
        return ""


def collect_disk_and_status(home=None, run=run_cmd):
    home_path = Path(home) if home else Path.home()
    status_file = home_path / ".zao" / "status.json"
    status = {}
    if status_file.exists():
        try:
            status = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            status = {}

    ssd = {"avail": "?", "size": "?", "pct_free": None, "avail_gb": None, "size_gb": None}
    code, out, _ = run(["df", "-k", "/"], timeout=5)
    if code == 0:
        lines = out.splitlines()
        if len(lines) >= 2:
            parts = lines[1].split()
            if len(parts) >= 4:
                try:
                    size_gb = round(int(parts[1]) / (1024 * 1024), 1)
                    avail_gb = round(int(parts[3]) / (1024 * 1024), 1)
                    pct_free = round((avail_gb / size_gb) * 100) if size_gb > 0 else None
                    ssd = {
                        "size": f"{int(round(size_gb))}G",
                        "avail": f"{int(round(avail_gb))}G",
                        "size_gb": size_gb,
                        "avail_gb": avail_gb,
                        "pct_free": pct_free,
                    }
                except ValueError:
                    pass

    load_str = "?"
    try:
        la = os.getloadavg()
        load_str = f"{la[0]:.1f}"
    except Exception:
        pass

    inbox_dir = home_path / ".zao" / "auto-orders" / "inbox"
    done_dir = home_path / ".zao" / "auto-orders" / "done"
    inbox_items = []
    if inbox_dir.exists():
        for p in sorted(inbox_dir.glob("*.md"), reverse=True)[:10]:
            inbox_items.append({"name": p.name, "preview": _read_preview_md(p)})
    done_items = []
    if done_dir.exists():
        for p in sorted(done_dir.glob("*.md"), reverse=True)[:8]:
            done_items.append({"name": p.name, "preview": _read_preview_md(p)})

    return {
        "has_status": status_file.exists(),
        "zoe": status.get("zoe", "unknown"),
        "err_vps": status.get("err_vps", 0),
        "grill_queued": status.get("grill_queued", "?"),
        "open_prs_cached": status.get("open_prs", "?"),
        "ci": status.get("ci", "?"),
        "ci_repo": status.get("ci_repo", ""),
        "ssd": ssd,
        "load": load_str,
        "auto_orders": {"inbox": inbox_items, "done": done_items},
    }


def collect_github_prs(run=run_cmd):
    gh = which_bin("gh")
    prs = []
    for owner in ("bettercallzaal", "ZAODEVZ"):
        code, out, _ = run(
            [
                gh, "search", "prs", "--owner", owner, "--state", "open", "--limit", "80",
                "--json", "repository,number,title,updatedAt,url",
            ],
            timeout=15,
        )
        if code == 0:
            try:
                prs.extend(json.loads(out))
            except Exception:
                pass
    prs.sort(key=lambda x: x.get("updatedAt") or "", reverse=True)
    subset = prs[:GH_INSPECT_LIMIT]

    def inspect_one(item):
        repo = (item.get("repository") or {}).get("nameWithOwner") or ""
        num = item.get("number")
        if not repo or not num:
            return None
        code, out, _ = run(
            [
                gh, "pr", "view", str(num), "--repo", repo, "--json",
                "headRefOid,mergeable,isDraft,statusCheckRollup,comments",
            ],
            timeout=12,
        )
        if code != 0:
            return None
        try:
            d = json.loads(out)
        except Exception:
            return None
        checks = d.get("statusCheckRollup") or []
        bad = [
            c.get("name") or c.get("context")
            for c in checks
            if (c.get("conclusion") or c.get("state")) not in ("SUCCESS", "NEUTRAL", "SKIPPED")
        ]
        ci = "GREEN" if (checks and not bad) else ("NO-CI" if not checks else f"RED({bad[0]})")
        head = d.get("headRefOid") or ""
        verdict, verdict_pinned = parse_pinned_verdict(d.get("comments") or [], head)
        return {
            "repo": repo,
            "number": num,
            "title": item.get("title") or "",
            "updated": (item.get("updatedAt") or "")[:10],
            "url": item.get("url") or "",
            "head": head,
            "mergeable": d.get("mergeable") or "UNKNOWN",
            "draft": bool(d.get("isDraft")),
            "ci": ci,
            "verdict": verdict,
            "verdict_pinned": verdict_pinned,
            "merge_cmd": f"zao-merge {repo} {num} --head {head}",
        }

    ready = []
    attention = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for row in ex.map(inspect_one, subset):
            if row is None:
                continue
            if is_pr_strictly_ready(row):
                ready.append(row)
            else:
                attention.append(row)

    batch_cmd = ""
    if ready:
        batch_cmd = "cd ~\n" + "\n".join(r["merge_cmd"] for r in ready)

    return {
        "total_open": len(prs),
        "inspected": len(subset),
        "ready": ready,
        "attention": attention,
        "batch_merge_cmd": batch_cmd,
        "fetched_at": datetime.datetime.now().strftime("%H:%M:%S"),
    }


def compute_alerts(mac, desktop, sys_info, prs, local="mac"):
    # sys_info (disk, load, status file) always describes the machine serving the page.
    alerts = []
    no_status = local == "desktop" and not sys_info.get("has_status")
    if sys_info.get("zoe") != "active" and not no_status:
        alerts.append({"level": "bad", "text": f"ZOE VPS status: {sys_info.get('zoe')}"})
    if local == "desktop" and not mac.get("reachable"):
        alerts.append({"level": "warn", "text": "Mac Orca unreachable"})
    if not desktop.get("reachable"):
        alerts.append({"level": "warn", "text": "Windows Desktop Orca unreachable"})
    for host_name, host in (("Mac", mac), ("Desktop", desktop)):
        for p in host.get("panes") or []:
            if p.get("ctx") is not None and p["ctx"] >= 18 and p["state"] != "SHELL":
                alerts.append({
                    "level": "warn",
                    "text": f"{host_name} pane near/over 18% ctx ({p['ctx']}%): {p['title'][:40]}",
                })
    avail_gb = (sys_info.get("ssd") or {}).get("avail_gb")
    if avail_gb is not None and avail_gb < 50:
        free = int(round(avail_gb))
        if local == "desktop":
            text = f"Desktop SSD low: {free}G free"
        else:
            text = f"Mac SSD low: {free}G free (~16.8G reclaimable in merged worktrees)"
        alerts.append({"level": "warn", "text": text})
    if prs.get("ready"):
        alerts.append({"level": "ok", "text": f"{len(prs['ready'])} CLEAN PR(s) ready to merge right now"})
    return alerts


class StateCache:
    def __init__(self, enable_gh=True, run=run_cmd, local="mac"):
        if local not in ("mac", "desktop"):
            raise ValueError("local must be mac or desktop")
        self.local = local
        self.enable_gh = enable_gh
        self.run = run
        self._lock = threading.Lock()
        self._gh_data = {
            "total_open": "?",
            "inspected": 0,
            "ready": [],
            "attention": [],
            "batch_merge_cmd": "",
            "fetched_at": "loading...",
        }
        self._gh_ts = 0.0
        self._gh_loading = False

    def _refresh_gh(self):
        try:
            data = collect_github_prs(self.run)
            with self._lock:
                self._gh_data = data
                self._gh_ts = time.time()
        finally:
            with self._lock:
                self._gh_loading = False

    def get_gh(self, sync=False, force=False):
        if not self.enable_gh:
            return {
                "total_open": "off",
                "inspected": 0,
                "ready": [],
                "attention": [],
                "batch_merge_cmd": "",
                "fetched_at": "off",
            }
        now = time.time()
        need = False
        with self._lock:
            if (force or (now - self._gh_ts > GH_CACHE_TTL)) and not self._gh_loading:
                self._gh_loading = True
                need = True
            snap = dict(self._gh_data)
        if need:
            if sync:
                self._refresh_gh()
                with self._lock:
                    return dict(self._gh_data)
            threading.Thread(target=self._refresh_gh, daemon=True).start()
        return snap

    def snapshot(self, sync_gh=False, force_gh=False, now=None):
        now = now or datetime.datetime.now()
        if self.local == "desktop":
            mac = collect_orca_host("mac", self.run)
            desktop = collect_orca_host(None, self.run)
        else:
            mac = collect_orca_host(None, self.run)
            desktop = collect_orca_host("desktop", self.run)
        sys_info = collect_disk_and_status(run=self.run)
        gh_info = self.get_gh(sync=sync_gh, force=force_gh)

        weeks = [
            p["week"]
            for p in (mac["panes"] + desktop["panes"])
            if p.get("week") is not None
        ]
        week_pct = max(weeks) if weeks else None
        today = now.date()
        alerts = compute_alerts(mac, desktop, sys_info, gh_info, self.local)

        return {
            "generated_at": now.strftime("%H:%M:%S"),
            "generated_date": now.strftime("%a %b %d"),
            "local": self.local,
            "week_pct": week_pct,
            "total_working": mac["working_count"] + desktop["working_count"],
            "system": sys_info,
            "mac": mac,
            "desktop": desktop,
            "prs": gh_info,
            "alerts": alerts,
            "countdown": {
                "gainesville_days": (datetime.date(2026, 12, 13) - today).days,
                "singapore_days": (datetime.date(2026, 12, 24) - today).days,
            },
        }


def safe_json_for_script(obj):
    return json.dumps(obj).replace("</", "<\\/")


def render_html(state, ts_ip="100.81.77.87"):
    e = html.escape
    boot_json = safe_json_for_script(state)
    # Also embed a clean escaped noscript / static summary for accessibility & tests
    static_titles = " ".join(
        e(p["title"]) for p in (state["mac"]["panes"] + state["desktop"]["panes"])
    )
    desk_offline_note = "" if state["desktop"]["reachable"] else "Offline / unreachable"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="ZAO Command">
<meta name="theme-color" content="#070b12">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='16' fill='%230b1220'/%3E%3Cpath d='M34 8L16 36h14l-4 20 22-30H34z' fill='%2338bdf8'/%3E%3C/svg%3E">
<title>ZAO Fleet Command</title>
<style>
:root{{
  --bg:#070b12;--bg2:#0e1523;--card:#121b2c;--card2:#172236;--line:#22304a;
  --fg:#edf3fc;--muted:#8a9cb8;--ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;
  --acc:#38bdf8;--purp:#a78bfa;--radius:16px;
}}
*{{box-sizing:border-box;-webkit-tap-highlight-color:transparent}}
html,body{{margin:0;padding:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Display","Segoe UI",Roboto,sans-serif;min-height:100%}}
body{{padding:max(14px,env(safe-area-inset-top)) 14px calc(86px + env(safe-area-inset-bottom));max-width:1180px;margin:0 auto}}
a{{color:var(--acc);text-decoration:none}}
button{{font:inherit;cursor:pointer;border:none;outline:none}}

/* Top bar */
.header{{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:14px}}
.brand-wrap{{display:flex;align-items:center;gap:10px}}
.logo{{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#0ea5e9,#6366f1);display:grid;place-items:center;font-weight:800;font-size:16px;box-shadow:0 4px 16px rgba(56,189,248,.25)}}
.brand{{font-size:17px;font-weight:750;letter-spacing:-.2px;display:flex;align-items:center;gap:7px}}
.live-dot{{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 0 rgba(34,197,94,.7);animation:pulse 2s infinite}}
@keyframes pulse{{0%{{box-shadow:0 0 0 0 rgba(34,197,94,.7)}}70%{{box-shadow:0 0 0 8px rgba(34,197,94,0)}}100%{{box-shadow:0 0 0 0 rgba(34,197,94,0)}}}}
.sub{{font-size:11.5px;color:var(--muted)}}
.hdr-btns{{display:flex;gap:7px;align-items:center}}
.icon-btn{{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:10px;padding:7px 11px;font-size:12px;font-weight:600;display:inline-flex;align-items:center;gap:5px}}
.icon-btn:active{{transform:scale(.97)}}
.spin{{animation:rot .8s linear infinite}}
@keyframes rot{{to{{transform:rotate(360deg)}}}}

/* Desktop top tabs (hidden on narrow mobile, shown >=760px) */
.desk-tabs{{display:none;gap:6px;margin-bottom:14px;background:var(--bg2);padding:5px;border-radius:12px;border:1px solid var(--line);width:fit-content}}
.desk-tabs button{{background:transparent;color:var(--muted);padding:7px 14px;border-radius:9px;font-size:13px;font-weight:600;display:flex;align-items:center;gap:6px}}
.desk-tabs button.active{{background:var(--card2);color:var(--fg);box-shadow:0 2px 8px rgba(0,0,0,.25)}}

/* Bottom iOS Tab Dock */
.dock{{position:fixed;left:0;right:0;bottom:0;z-index:50;background:rgba(11,16,27,.9);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border-top:1px solid var(--line);display:grid;grid-template-columns:repeat(4,1fr);padding:6px 8px calc(8px + env(safe-area-inset-bottom))}}
.dock button{{background:transparent;color:var(--muted);display:flex;flex-direction:column;align-items:center;gap:2px;padding:5px 4px;border-radius:10px;font-size:10.5px;font-weight:600;position:relative}}
.dock button.active{{color:var(--acc)}}
.dock .ic{{font-size:18px;line-height:1}}
.dock .badge,.desk-tabs .badge{{background:var(--acc);color:#06131f;border-radius:999px;padding:0 5px;font-size:10px;font-weight:800;line-height:16px;min-width:16px;text-align:center}}
.dock .badge{{position:absolute;top:1px;right:calc(50% - 22px)}}
.dock .badge.ok,.desk-tabs .badge.ok{{background:var(--ok)}}
.dock .badge.warn,.desk-tabs .badge.warn{{background:var(--warn)}}
@media(min-width:760px){{
  body{{padding-bottom:28px}}
  .dock{{display:none}}
  .desk-tabs{{display:flex}}
}}

/* Sections & Cards */
.view{{display:none}}.view.active{{display:block}}
.hero{{display:grid;grid-template-columns:auto 1fr;gap:14px;align-items:center;background:linear-gradient(135deg,#121c30,#161f36 60%,#1b1936);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin-bottom:12px}}
.ring-wrap{{position:relative;width:82px;height:82px;display:grid;place-items:center}}
.ring-wrap svg{{width:82px;height:82px;transform:rotate(-90deg)}}
.ring-label{{position:absolute;text-align:center}}
.ring-val{{font-size:19px;font-weight:800;line-height:1}}
.ring-sub{{font-size:9.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;margin-top:2px}}
.hero-info h2{{margin:0 0 4px;font-size:16px;font-weight:750}}
.hero-meta{{display:flex;flex-wrap:wrap;gap:6px;margin-top:7px}}

.kpis{{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-bottom:12px}}
@media(min-width:640px){{.kpis{{grid-template-columns:repeat(4,1fr)}}}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:11px 13px}}
.kpi .lab{{font-size:10.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;font-weight:600}}
.kpi .val{{font-size:21px;font-weight:800;margin-top:2px;display:flex;align-items:baseline;justify-content:space-between}}
.kpi .mini{{font-size:11px;color:var(--muted);font-weight:500}}
.bar{{height:6px;background:#0a101b;border-radius:99px;overflow:hidden;margin-top:7px;position:relative}}
.bar > i{{display:block;height:100%;border-radius:99px;transition:width .35s ease}}
.bar .tick18{{position:absolute;left:18%;top:0;bottom:0;width:2px;background:rgba(255,255,255,.45)}}

.grid2{{display:grid;grid-template-columns:1fr;gap:12px;margin-bottom:12px}}
@media(min-width:820px){{.grid2{{grid-template-columns:1fr 1fr}}}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:13px 15px;margin-bottom:12px}}
.grid2 .card{{margin-bottom:0}}
.card-hdr{{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px}}
.card-hdr h3{{margin:0;font-size:14.5px;font-weight:750;display:flex;align-items:center;gap:7px}}
.cnt{{font-size:11.5px;color:var(--muted);font-weight:500}}

.pill{{display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;white-space:nowrap}}
.pill.ok,.pill.work{{background:rgba(34,197,94,.16);color:#4ade80}}
.pill.warn{{background:rgba(245,158,11,.17);color:#fbbf24}}
.pill.bad{{background:rgba(239,68,68,.18);color:#f87171}}
.pill.idle,.pill.shell{{background:rgba(138,156,184,.15);color:#cbd5e1}}
.pill.codex{{background:rgba(167,139,250,.18);color:#c4b5fd}}
.pill.acc{{background:rgba(56,189,248,.16);color:#7dd3fc}}

.alert{{display:flex;align-items:center;gap:9px;padding:9px 11px;border-radius:11px;margin-bottom:7px;font-size:12.5px;font-weight:500;border:1px solid transparent}}
.alert:last-child{{margin-bottom:0}}
.alert.ok{{background:rgba(34,197,94,.1);border-color:rgba(34,197,94,.25);color:#bbf7d0}}
.alert.warn{{background:rgba(245,158,11,.1);border-color:rgba(245,158,11,.28);color:#fde68a}}
.alert.bad{{background:rgba(239,68,68,.12);border-color:rgba(239,68,68,.3);color:#fecaca}}

/* Panes */
.pane{{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-bottom:8px}}
.pane:last-of-type{{margin-bottom:0}}
.pane.is-working{{border-color:rgba(34,197,94,.45)}}
.pane.is-hot{{border-color:rgba(239,68,68,.45)}}
.pane-top{{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}}
.ptitle{{font-weight:650;font-size:13px;word-break:break-word}}
.badges{{display:flex;gap:5px;flex-wrap:wrap}}
.snip{{margin-top:6px;font-size:11.5px;color:var(--muted);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-word;background:rgba(0,0,0,.22);padding:5px 8px;border-radius:7px}}
.autos{{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;padding-top:9px;border-top:1px dashed var(--line)}}
.auto-chip{{background:var(--bg2);border:1px solid var(--line);border-radius:8px;padding:4px 8px;font-size:11px;color:var(--muted)}}
.auto-chip b{{color:var(--fg)}}

/* PRs */
.filters{{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap;align-items:center;justify-content:space-between}}
.seg{{display:flex;gap:5px;flex-wrap:wrap}}
.seg button{{background:var(--bg2);color:var(--muted);border:1px solid var(--line);border-radius:9px;padding:6px 11px;font-size:12px;font-weight:650}}
.seg button.active{{background:rgba(56,189,248,.16);color:#7dd3fc;border-color:rgba(56,189,248,.45)}}
.copy-all{{background:linear-gradient(135deg,#0284c7,#2563eb);color:#fff;border-radius:10px;padding:7px 13px;font-size:12px;font-weight:700}}
.copy-all:active{{transform:scale(.97)}}
.pr-card{{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;gap:10px}}
.pr-card:last-child{{margin-bottom:0}}
.pr-card.ready{{border-color:rgba(34,197,94,.35)}}
.pr-main{{min-width:0;flex:1}}
.pr-repo{{font-weight:700;font-size:13px;display:flex;align-items:center;gap:6px;flex-wrap:wrap}}
.pr-title{{font-size:12px;color:var(--muted);margin-top:3px;word-break:break-word}}
.copy-btn{{flex-shrink:0;background:rgba(56,189,248,.14);border:1px solid rgba(56,189,248,.38);color:#7dd3fc;border-radius:9px;padding:7px 11px;font-size:12px;font-weight:700}}
.copy-btn:active{{transform:scale(.96)}}

/* Auto-orders accordion */
details.ao{{background:var(--bg2);border:1px solid var(--line);border-radius:11px;margin-bottom:8px;overflow:hidden}}
details.ao summary{{padding:9px 12px;cursor:pointer;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;font-weight:600;list-style:none;display:flex;justify-content:space-between;align-items:center}}
details.ao pre{{margin:0;padding:10px 12px;border-top:1px solid var(--line);font-size:11.5px;line-height:1.45;white-space:pre-wrap;word-break:break-word;color:#cbd5e1;background:#0a0f1a;max-height:260px;overflow:auto}}

/* Countdown */
.trip-grid{{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px}}
.trip-box{{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:10px 12px}}
.trip-days{{font-size:22px;font-weight:800;color:var(--acc)}}
.trip-name{{font-size:12px;font-weight:650}}
.trip-sub{{font-size:11px;color:var(--muted);margin-top:2px}}

/* Toast */
.toast{{position:fixed;left:50%;bottom:calc(82px + env(safe-area-inset-bottom));transform:translateX(-50%) translateY(20px);background:#0f172a;color:#fff;border:1px solid var(--acc);padding:8px 16px;border-radius:999px;font-size:12.5px;font-weight:700;opacity:0;pointer-events:none;transition:all .2s ease;z-index:99}}
.toast.show{{opacity:1;transform:translateX(-50%) translateY(0)}}
.muted{{color:var(--muted);font-size:12.5px}}
.sr-only{{display:none}}
</style>
</head>
<body>
<div class="sr-only">{static_titles} {desk_offline_note}</div>

<div class="header">
  <div class="brand-wrap">
    <div class="logo">⚡</div>
    <div>
      <div class="brand">ZAO Fleet Command <span class="live-dot" id="liveDot"></span></div>
      <div class="sub"><span id="hdrTime">{e(state["generated_date"])} · {e(state["generated_at"])}</span> · {e(ts_ip)}</div>
    </div>
  </div>
  <div class="hdr-btns">
    <button class="icon-btn" id="refreshBtn" onclick="pollState(true)"><span id="refIcon">↻</span> Refresh</button>
  </div>
</div>

<div class="desk-tabs" id="deskTabs">
  <button class="active" data-tab="pulse" onclick="setTab('pulse')">Pulse</button>
  <button data-tab="agents" onclick="setTab('agents')">Agents <span class="badge ok" id="dBadgeAgents">0</span></button>
  <button data-tab="prs" onclick="setTab('prs')">PRs <span class="badge" id="dBadgePrs">0</span></button>
  <button data-tab="inbox" onclick="setTab('inbox')">Inbox & Links <span class="badge warn" id="dBadgeInbox">0</span></button>
</div>

<!-- VIEW 1: PULSE -->
<section class="view active" id="view-pulse">
  <div class="hero" id="heroCard"></div>
  <div class="kpis" id="kpiGrid"></div>
  <div class="card">
    <div class="card-hdr"><h3>Attention & Ready Actions</h3><span class="cnt" id="alertCnt"></span></div>
    <div id="alertList"></div>
  </div>
  <div class="card">
    <div class="card-hdr"><h3>December Sprint Countdown</h3><span class="cnt">Private reminders only</span></div>
    <div class="trip-grid" id="tripGrid"></div>
    <div class="muted">Checklist: Dec 24 insurance gap (starts Dec 25) · Sat Dec 26 6:50 AM bag drop/hotel · SG Arrival Card Dec 24 · dagli + Gala outfit</div>
  </div>
</section>

<!-- VIEW 2: AGENTS -->
<section class="view" id="view-agents">
  <div class="grid2" id="agentGrid"></div>
</section>

<!-- VIEW 3: PRS -->
<section class="view" id="view-prs">
  <div class="card">
    <div class="filters">
      <div class="seg" id="prFilterSeg">
        <button class="active" data-f="ready" onclick="setPrFilter('ready')">Ready (<span id="fReady">0</span>)</button>
        <button data-f="attention" onclick="setPrFilter('attention')">Needs Work (<span id="fAtt">0</span>)</button>
        <button data-f="all" onclick="setPrFilter('all')">All Inspected</button>
      </div>
      <button class="copy-all" id="copyAllBtn" onclick="copyAllMerges()" style="display:none">Copy All Ready Merges</button>
    </div>
    <div class="sub" style="margin-bottom:10px" id="prMeta"></div>
    <div id="prList"></div>
  </div>
</section>

<!-- VIEW 4: INBOX & LINKS -->
<section class="view" id="view-inbox">
  <div class="card">
    <div class="card-hdr"><h3>Tailscale Services</h3><span class="cnt">Private Tailnet only</span></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <a class="icon-btn" href="http://{e(ts_ip)}:3030" target="_blank">Vault UI (:3030)</a>
      <a class="icon-btn" href="http://{e(ts_ip)}:7478" target="_blank">Load Page (:7478)</a>
      <a class="icon-btn" href="/api/state" target="_blank">Raw JSON API</a>
      <a class="icon-btn" href="/health" target="_blank">Health</a>
    </div>
  </div>
  <div class="grid2">
    <div class="card">
      <div class="card-hdr"><h3>Auto-Orders Inbox</h3><span class="cnt" id="inCnt">0 pending</span></div>
      <div class="muted" style="margin-bottom:8px">Drop <code>.md</code> files into <code>~/.zao/auto-orders/inbox/</code> — Mac tick syncs to Notion automatically.</div>
      <div id="inboxList"></div>
    </div>
    <div class="card">
      <div class="card-hdr"><h3>Processed (done/)</h3><span class="cnt" id="doneCnt">0</span></div>
      <div id="doneList"></div>
    </div>
  </div>
</section>

<nav class="dock" id="mobDock">
  <button class="active" data-tab="pulse" onclick="setTab('pulse')"><span class="ic">◉</span>Pulse</button>
  <button data-tab="agents" onclick="setTab('agents')"><span class="ic">⚡</span>Agents<span class="badge ok" id="mBadgeAgents" style="display:none">0</span></button>
  <button data-tab="prs" onclick="setTab('prs')"><span class="ic">⎇</span>PRs<span class="badge" id="mBadgePrs" style="display:none">0</span></button>
  <button data-tab="inbox" onclick="setTab('inbox')"><span class="ic">▤</span>Inbox<span class="badge warn" id="mBadgeInbox" style="display:none">0</span></button>
</nav>

<div class="toast" id="toast">Copied to clipboard</div>

<script>
let STATE = {boot_json};
let activeTab = localStorage.getItem("zao_tab") || "pulse";
let prFilter = "ready";

function esc(s){{
  return String(s ?? "").replace(/[&<>"']/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[m]));
}}

function showToast(msg){{
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(window._t);
  window._t = setTimeout(()=>t.classList.remove("show"), 1700);
}}

function copyText(text, label){{
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(()=>showToast(label || "Copied!"));
  }} else {{
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); document.body.removeChild(ta);
    showToast(label || "Copied!");
  }}
}}

function copyAllMerges(){{
  const cmd = (STATE.prs && STATE.prs.batch_merge_cmd) || "";
  if (cmd) copyText(cmd, `Copied ${{STATE.prs.ready.length}} merge commands!`);
}}

function setTab(tab){{
  activeTab = tab;
  localStorage.setItem("zao_tab", tab);
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + tab));
  document.querySelectorAll("[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
}}

function setPrFilter(f){{
  prFilter = f;
  document.querySelectorAll("#prFilterSeg button").forEach(b => b.classList.toggle("active", b.dataset.f === f));
  renderPrs();
}}

function setBadge(idDesk, idMob, count){{
  const d = document.getElementById(idDesk);
  const m = document.getElementById(idMob);
  if (d) {{ d.textContent = count; d.style.display = count > 0 ? "inline-block" : "none"; }}
  if (m) {{ m.textContent = count; m.style.display = count > 0 ? "inline-block" : "none"; }}
}}

function renderHostCard(title, host){{
  if (!host.reachable) {{
    return `<div class="card"><div class="card-hdr"><h3>${{esc(title)}}</h3><span class="pill warn">OFFLINE</span></div><p class="muted">Offline / unreachable: ${{esc(host.error || "")}}</p></div>`;
  }}
  const panesHtml = (host.panes || []).map(p => {{
    const st = p.state;
    const stCls = st === "WORKING" ? "work" : (st === "CODEX" ? "codex" : (st === "SHELL" ? "shell" : "idle"));
    const cardCls = st === "WORKING" ? "is-working" : (p.ctx !== null && p.ctx >= 18 ? "is-hot" : "");
    let ctxHtml = "";
    if (p.ctx !== null) {{
      const cCls = p.ctx >= 18 ? "bad" : (p.ctx >= 14 ? "warn" : "ok");
      const barCol = p.ctx >= 18 ? "var(--bad)" : (p.ctx >= 14 ? "var(--warn)" : "var(--ok)");
      ctxHtml = `<span class="pill ${{cCls}}">ctx ${{p.ctx}}%</span>`;
      var barBlock = `<div class="bar" title="Context % (18% reset tick)"><i style="width:${{Math.min(100,p.ctx)}}%;background:${{barCol}}"></i><span class="tick18"></span></div>`;
    }} else {{
      var barBlock = "";
    }}
    const cold = p.cold ? `<span class="pill warn">COLD</span>` : "";
    const snip = p.snippet ? `<div class="snip">${{esc(p.snippet)}}</div>` : "";
    return `<div class="pane ${{cardCls}}">
      <div class="pane-top"><span class="ptitle">${{esc(p.title)}}</span><span class="badges"><span class="pill ${{stCls}}">${{esc(st)}}</span>${{ctxHtml}}${{cold}}</span></div>
      ${{barBlock}}${{snip}}
    </div>`;
  }}).join("") || `<p class="muted">No open terminals.</p>`;

  const enabledAutos = (host.automations || []).filter(a => a.enabled);
  const autoHtml = enabledAutos.length ? `<div class="autos">${{enabledAutos.map(a => `<span class="auto-chip"><b>${{esc(a.name.slice(0,32))}}</b> · ${{esc(a.precheck)}}</span>`).join("")}}</div>` : "";
  const wPill = host.working_count > 0 ? `<span class="pill work">${{host.working_count}} working</span>` : `<span class="pill idle">idle</span>`;
  return `<div class="card"><div class="card-hdr"><h3>${{esc(title)}} ${{wPill}}</h3><span class="cnt">${{host.panes.length}} panes</span></div>${{panesHtml}}${{autoHtml}}</div>`;
}}

function renderPrs(){{
  const prs = STATE.prs || {{ready:[], attention:[], total_open:"?", inspected:0, fetched_at:""}};
  document.getElementById("fReady").textContent = prs.ready.length;
  document.getElementById("fAtt").textContent = prs.attention.length;
  document.getElementById("prMeta").textContent = `Showing latest ${{prs.inspected}} of ${{prs.total_open}} open PRs · checked ${{prs.fetched_at}}`;
  const copyAllBtn = document.getElementById("copyAllBtn");
  copyAllBtn.style.display = prs.ready.length > 0 ? "inline-flex" : "none";

  let items = [];
  if (prFilter === "ready") items = prs.ready.map(r => ({{...r, _ready:true}}));
  else if (prFilter === "attention") items = prs.attention.map(r => ({{...r, _ready:false}}));
  else items = [...prs.ready.map(r => ({{...r, _ready:true}})), ...prs.attention.map(r => ({{...r, _ready:false}}))];

  const list = document.getElementById("prList");
  if (!items.length) {{
    list.innerHTML = `<p class="muted">No PRs in this bucket right now.</p>`;
    return;
  }}
  list.innerHTML = items.map(r => {{
    const vCls = r.verdict === "CLEAN" ? "ok" : (r.verdict === "NEEDS_WORK" ? "bad" : "warn");
    const ciCls = r.ci === "GREEN" ? "ok" : (r.ci.startsWith("RED") ? "bad" : "shell");
    const btn = r._ready ? `<button class="copy-btn" onclick="copyText('${{esc(r.merge_cmd).replace(/'/g,"\\'")}}','Copied merge for #${{r.number}}!')">Copy merge</button>` : "";
    return `<div class="pr-card ${{r._ready ? 'ready' : ''}}">
      <div class="pr-main">
        <div class="pr-repo"><a href="${{esc(r.url)}}" target="_blank" rel="noopener">${{esc(r.repo)}}#${{r.number}}</a>
          <span class="pill ${{vCls}}">${{esc(r.verdict)}}</span>
          <span class="pill ${{ciCls}}">${{esc(r.ci)}}</span>
        </div>
        <div class="pr-title">${{esc(r.title)}}</div>
      </div>${{btn}}
    </div>`;
  }}).join("");
}}

function renderAll(){{
  const s = STATE;
  const sys = s.system || {{}};
  const prs = s.prs || {{ready:[], attention:[], total_open:"?"}};
  const localName = s.local === "desktop" ? "Desktop" : "Mac";
  const allClear = s.local === "desktop" && !sys.has_status ? "Mac or Desktop. ZOE status is not available here." : "Mac, Desktop, or ZOE.";
  const ao = sys.auto_orders || {{inbox:[], done:[]}};

  document.getElementById("hdrTime").textContent = `${{s.generated_date || ""}} · ${{s.generated_at || ""}}`;

  // Badges
  setBadge("dBadgeAgents", "mBadgeAgents", s.total_working || 0);
  setBadge("dBadgePrs", "mBadgePrs", prs.ready.length);
  setBadge("dBadgeInbox", "mBadgeInbox", ao.inbox.length);

  // Hero radial quota ring
  const wk = s.week_pct !== null && s.week_pct !== undefined ? s.week_pct : 0;
  const circ = 2 * Math.PI * 34;
  const offset = circ * (1 - Math.min(100, wk) / 100);
  const ringCol = wk >= 80 ? "var(--bad)" : (wk >= 55 ? "var(--warn)" : "var(--ok)");
  // Desktop mode: an unreachable machine is not zero panes, so the totals are partial.
  const macDown = s.local === "desktop" && !s.mac.reachable;
  const partial = s.local === "desktop" && !(s.mac.reachable && s.desktop.reachable);
  const partialNote = partial ? " (partial)" : "";
  const fleetHeadline = s.total_working > 0
    ? `${{s.total_working}} agent${{s.total_working > 1 ? 's' : ''}} actively working${{partialNote}}`
    : (partial ? `No working panes seen (partial)` : `Fleet standing by (all panes idle)`);
  document.getElementById("heroCard").innerHTML = `
    <div class="ring-wrap">
      <svg viewBox="0 0 80 80">
        <circle cx="40" cy="40" r="34" fill="none" stroke="#1e293b" stroke-width="7"/>
        <circle cx="40" cy="40" r="34" fill="none" stroke="${{ringCol}}" stroke-width="7" stroke-linecap="round"
          stroke-dasharray="${{circ.toFixed(1)}}" stroke-dashoffset="${{offset.toFixed(1)}}"/>
      </svg>
      <div class="ring-label"><div class="ring-val">${{s.week_pct !== null ? wk + '%' : '?'}}</div><div class="ring-sub">Claude Wk</div></div>
    </div>
    <div class="hero-info">
      <h2>${{fleetHeadline}}</h2>
      <div class="sub">Mac: ${{macDown ? 'offline' : s.mac.panes.length + ' panes (' + s.mac.working_count + ' working)'}} · Desktop: ${{s.desktop.reachable ? s.desktop.panes.length + ' panes (' + s.desktop.working_count + ' working)' : 'offline'}}</div>
      <div class="hero-meta">
        <span class="pill ${{sys.zoe === 'active' ? 'ok' : 'bad'}}">ZOE: ${{esc(sys.zoe)}}</span>
        <span class="pill acc">${{prs.ready.length}} ready to merge</span>
        <span class="pill idle">${{localName}} load ${{esc(sys.load)}}</span>
      </div>
    </div>`;

  // KPIs
  const ssd = sys.ssd || {{}};
  const usedPct = ssd.pct_free !== null && ssd.pct_free !== undefined ? (100 - ssd.pct_free) : 0;
  const ssdCol = (ssd.avail_gb !== null && ssd.avail_gb < 50) ? "var(--warn)" : "var(--ok)";
  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi" onclick="setTab('prs')" style="cursor:pointer"><div class="lab">Ready to Merge</div><div class="val" style="color:var(--ok)">${{prs.ready.length}}<span class="mini">of ${{esc(prs.total_open)}} open</span></div></div>
    <div class="kpi" onclick="setTab('agents')" style="cursor:pointer"><div class="lab">Active Panes</div><div class="val">${{s.mac.panes.length + s.desktop.panes.length}}<span class="mini">${{s.total_working}} busy${{partial ? ', partial' : ''}}</span></div></div>
    <div class="kpi"><div class="lab">${{localName}} SSD Free</div><div class="val">${{esc(ssd.avail || '?')}}<span class="mini">of ${{esc(ssd.size || '?')}}</span></div><div class="bar"><i style="width:${{usedPct}}%;background:${{ssdCol}}"></i></div></div>
    <div class="kpi" onclick="setTab('inbox')" style="cursor:pointer"><div class="lab">Auto-Orders</div><div class="val">${{ao.inbox.length}}<span class="mini">${{ao.done.length}} done</span></div></div>`;

  // Alerts
  const alerts = s.alerts || [];
  document.getElementById("alertCnt").textContent = alerts.length ? `${{alerts.length}} items` : "All clear";
  document.getElementById("alertList").innerHTML = alerts.length
    ? alerts.map(a => `<div class="alert ${{esc(a.level)}}">${{a.level === 'ok' ? '✓' : (a.level === 'bad' ? '!' : '⚠')}} <span>${{esc(a.text)}}</span></div>`).join("")
    : `<div class="alert ok">✓ <span>No urgent alerts across ${{allClear}}</span></div>`;

  // Countdown
  const cd = s.countdown || {{}};
  document.getElementById("tripGrid").innerHTML = `
    <div class="trip-box"><div class="trip-days">${{cd.gainesville_days}}d</div><div class="trip-name">Gainesville Work Trip</div><div class="trip-sub">Sun Dec 13 – Tue Dec 22</div></div>
    <div class="trip-box"><div class="trip-days" style="color:var(--purp)">${{cd.singapore_days}}d</div><div class="trip-name">Singapore WZC 2026</div><div class="trip-sub">Thu Dec 24 TK82 · #ROAR</div></div>`;

  // Agents (Mac + Windows Desktop + VPS ZOE)
  const zoePill = sys.zoe === "active" ? `<span class="pill ok">ACTIVE</span>` : `<span class="pill bad">${{esc(sys.zoe)}}</span>`;
  const zoeCard = `<div class="card"><div class="card-hdr"><h3>VPS — ZOE Concierge ${{zoePill}}</h3><span class="cnt">24/7 Telegram</span></div>
    <div class="pane"><div class="pane-top"><span class="ptitle">zoe-bot (Hermes-brain)</span><span class="badges">${{zoePill}}<span class="pill idle">grill queue: ${{esc(sys.grill_queued || '?')}}</span></span></div>
    <div class="snip">Always-on VPS bot (works when MacBook lid is closed). Runs alongside zao-bus &amp; zao-devz-stack.</div></div></div>`;
  document.getElementById("agentGrid").innerHTML = renderHostCard("MacBook Air (Mac)", s.mac) + renderHostCard("Windows Desktop", s.desktop) + zoeCard;

  // PRs
  renderPrs();

  // Auto-orders
  document.getElementById("inCnt").textContent = `${{ao.inbox.length}} pending`;
  document.getElementById("doneCnt").textContent = `${{ao.done.length}} recent`;
  document.getElementById("inboxList").innerHTML = ao.inbox.length
    ? ao.inbox.map(f => `<details class="ao"><summary><span>${{esc(f.name)}}</span><span class="pill warn">pending</span></summary><pre>${{esc(f.preview)}}</pre></details>`).join("")
    : `<p class="muted">Empty — all synced to Notion.</p>`;
  document.getElementById("doneList").innerHTML = ao.done.length
    ? ao.done.map(f => `<details class="ao"><summary><span>${{esc(f.name)}}</span><span class="pill ok">done</span></summary><pre>${{esc(f.preview)}}</pre></details>`).join("")
    : `<p class="muted">None processed yet.</p>`;
}}

async function pollState(force){{
  const ic = document.getElementById("refIcon");
  if (force && ic) ic.classList.add("spin");
  try {{
    const url = force ? "/api/state?refresh=1" : "/api/state";
    const r = await fetch(url, {{cache: "no-store"}});
    if (r.ok) {{
      STATE = await r.json();
      renderAll();
      if (force) showToast("Refreshed live!");
    }}
  }} catch (e) {{
    if (force) showToast("Refresh failed");
  }} finally {{
    if (ic) ic.classList.remove("spin");
  }}
}}

setTab(activeTab);
renderAll();
setInterval(()=>pollState(false), 15000);
</script>
</body>
</html>"""


def make_handler(cache, ts_ip):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code, ctype, body):
            raw = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            force = qs.get("refresh", ["0"])[0] == "1"
            if path == "/health":
                self._send(200, "application/json", json.dumps({"ok": True, "ts_ip": ts_ip}))
                return
            if path == "/api/state":
                snap = cache.snapshot(sync_gh=force, force_gh=force)
                self._send(200, "application/json", json.dumps(snap))
                return
            if path in ("/", "/index.html"):
                snap = cache.snapshot(sync_gh=False, force_gh=force)
                self._send(200, "text/html; charset=utf-8", render_html(snap, ts_ip=ts_ip))
                return
            self._send(404, "text/plain", "Not found")

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description="ZAO Tailscale Command Dashboard")
    parser.add_argument("--host", default=None, help="Bind IP (default: auto Tailscale IPv4)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-gh", action="store_true", help="Skip GitHub PR polling")
    parser.add_argument("--render-once", default=None, help="Render HTML to file and exit")
    parser.add_argument("--local", choices=("mac", "desktop"), default="mac",
                        help="Which machine this host is (default: mac)")
    args = parser.parse_args(argv)

    ts_ip = args.host or detect_tailscale_ip()
    cache = StateCache(enable_gh=not args.no_gh, local=args.local)

    if args.render_once:
        snap = cache.snapshot(sync_gh=not args.no_gh)
        Path(args.render_once).write_text(render_html(snap, ts_ip=ts_ip), encoding="utf-8")
        print(f"Rendered dashboard to {args.render_once}")
        return 0

    if not args.no_gh:
        cache.get_gh(sync=False)

    server = ThreadingHTTPServer((ts_ip, args.port), make_handler(cache, ts_ip))
    print(f"ZAO Tailscale Command Dashboard listening on http://{ts_ip}:{args.port} (read-only)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
