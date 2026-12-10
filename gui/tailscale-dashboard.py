#!/usr/bin/env python3
"""ZAO Tailscale Command Dashboard — read-only live fleet view on any device.

Serves a mobile-first HTML dashboard + JSON API over Tailscale (defaults to the
local Tailscale IPv4 from `tailscale ip -4`, falling back to 127.0.0.1).
Pure Python 3 standard library. Strictly read-only: no mutations, no secrets,
no private finance numbers.

Endpoints:
  GET /           Mobile-first dark dashboard (auto-refreshes every 30s)
  GET /api/state  Live JSON snapshot (Mac + Desktop Orca, automations, SSD,
                  ZOE status, auto-orders inbox/done, cached GitHub PR board)
  GET /health     {"ok": true, ...}

Usage:
  gui/tailscale-dashboard.py [--host IP] [--port 8787] [--no-gh] [--render-once OUT]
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_PORT = 8787
GH_CACHE_TTL = 90
ORCA_FALLBACK = "/Applications/Orca.app/Contents/Resources/bin/orca"
STATE_RE = re.compile(r"\[([A-Z][A-Z ]+)\][^\n]*?ctx (\d+)%")
WEEK_RE = re.compile(r"week (\d+)%")
VERDICT_RE = re.compile(r"\b(CLEAN|NEEDS_WORK|BLOCKED|SUPERSEDED)\b")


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
            list(args), capture_output=True, text=True, timeout=timeout, env=env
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
        if ln.startswith("[") or ln.startswith("load ") or "auto mode" in ln or "zao-numbers" in ln:
            continue
        snippet = ln[:120]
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
        return {"reachable": False, "error": (err or out or f"exit {code}").strip()[:140], "panes": [], "automations": []}
    try:
        data = json.loads(out)
        terms = (data.get("result") or {}).get("terminals") or []
    except Exception as parse_err:
        return {"reachable": False, "error": str(parse_err)[:140], "panes": [], "automations": []}
    panes = [parse_pane(t) for t in terms]

    acode, aout, _ = run([orca, "automations", "list", "--json"], env=env, timeout=10)
    autos = []
    if acode == 0:
        try:
            adata = json.loads(aout)
            for a in (adata.get("result") or {}).get("automations") or []:
                pre = (a.get("precheck") or {}).get("command") or ""
                autos.append({
                    "name": a.get("name") or "",
                    "enabled": bool(a.get("enabled")),
                    "reuse": bool(a.get("reuseSession")),
                    "precheck": "pane-reset" if "pane-reset" in pre else ("reap-stale-tabs" if "reap-stale-tabs" in pre else ("custom" if pre else "none")),
                    "rrule": a.get("rrule") or "",
                })
        except Exception:
            pass
    return {"reachable": True, "error": None, "panes": panes, "automations": autos}


def collect_disk_and_status(home=None, run=run_cmd):
    home_path = Path(home) if home else Path.home()
    status_file = home_path / ".zao" / "status.json"
    status = {}
    if status_file.exists():
        try:
            status = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            status = {}

    ssd = {"avail": "?", "size": "?", "pct": "?"}
    code, out, _ = run(["df", "-h", "/"], timeout=5)
    if code == 0:
        lines = out.splitlines()
        if len(lines) >= 2:
            parts = lines[1].split()
            if len(parts) >= 5:
                ssd = {"size": parts[1], "avail": parts[3], "pct": parts[4]}

    load_str = "?"
    try:
        la = os.getloadavg()
        load_str = f"{la[0]:.1f}"
    except Exception:
        pass

    inbox_dir = home_path / ".zao" / "auto-orders" / "inbox"
    done_dir = home_path / ".zao" / "auto-orders" / "done"
    inbox_files = sorted([p.name for p in inbox_dir.glob("*.md")]) if inbox_dir.exists() else []
    done_files = sorted([p.name for p in done_dir.glob("*.md")], reverse=True)[:8] if done_dir.exists() else []

    return {
        "zoe": status.get("zoe", "unknown"),
        "err_vps": status.get("err_vps", 0),
        "open_prs_cached": status.get("open_prs", "?"),
        "ci": status.get("ci", "?"),
        "ci_repo": status.get("ci_repo", ""),
        "ssd": ssd,
        "load": load_str,
        "auto_orders": {"inbox": inbox_files, "done": done_files},
    }


def collect_github_prs(run=run_cmd):
    gh = which_bin("gh")
    prs = []
    for owner in ("bettercallzaal", "ZAODEVZ"):
        code, out, _ = run(
            [gh, "search", "prs", "--owner", owner, "--state", "open", "--limit", "60",
             "--json", "repository,number,title,updatedAt,url"],
            timeout=15,
        )
        if code == 0:
            try:
                prs.extend(json.loads(out))
            except Exception:
                pass
    # Inspect up to 16 most-recently-updated PRs for live verdict/SHA/CI
    prs.sort(key=lambda x: x.get("updatedAt") or "", reverse=True)
    ready = []
    needs_work = []
    for item in prs[:16]:
        repo = (item.get("repository") or {}).get("nameWithOwner") or ""
        num = item.get("number")
        if not repo or not num:
            continue
        code, out, _ = run(
            [gh, "pr", "view", str(num), "--repo", repo, "--json",
             "headRefOid,mergeable,isDraft,statusCheckRollup,comments"],
            timeout=12,
        )
        if code != 0:
            continue
        try:
            d = json.loads(out)
        except Exception:
            continue
        checks = d.get("statusCheckRollup") or []
        bad = [c.get("name") or c.get("context") for c in checks
               if (c.get("conclusion") or c.get("state")) not in ("SUCCESS", "NEUTRAL", "SKIPPED")]
        ci = "GREEN" if (checks and not bad) else ("NO-CI" if not checks else f"RED({bad[0]})")
        verdict = "UNGRADED"
        for c in reversed(d.get("comments") or []):
            m = VERDICT_RE.search(c.get("body") or "")
            if m:
                verdict = m.group(1)
                break
        row = {
            "repo": repo,
            "number": num,
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "head": d.get("headRefOid") or "",
            "mergeable": d.get("mergeable") or "UNKNOWN",
            "ci": ci,
            "verdict": verdict,
            "merge_cmd": f"zao-merge {repo} {num} --head {d.get('headRefOid') or ''}",
        }
        is_hold = "HOLD" in row["title"].upper() or (repo == "bettercallzaal/CoCConcertZ" and num == 109)
        if verdict == "CLEAN" and row["mergeable"] != "CONFLICTING" and not ci.startswith("RED") and not is_hold and not d.get("isDraft"):
            ready.append(row)
        else:
            needs_work.append(row)
    return {
        "total_open": len(prs),
        "inspected": min(len(prs), 16),
        "ready": ready,
        "attention": needs_work[:10],
        "fetched_at": datetime.datetime.now().strftime("%H:%M:%S"),
    }


class StateCache:
    def __init__(self, enable_gh=True, run=run_cmd):
        self.enable_gh = enable_gh
        self.run = run
        self._lock = threading.Lock()
        self._gh_data = {"total_open": "?", "inspected": 0, "ready": [], "attention": [], "fetched_at": "loading..."}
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

    def get_gh(self, sync=False):
        if not self.enable_gh:
            return {"total_open": "disabled", "inspected": 0, "ready": [], "attention": [], "fetched_at": "off"}
        now = time.time()
        need = False
        with self._lock:
            if now - self._gh_ts > GH_CACHE_TTL and not self._gh_loading:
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

    def snapshot(self, sync_gh=False, now=None):
        now = now or datetime.datetime.now()
        mac = collect_orca_host(None, self.run)
        desktop = collect_orca_host("desktop", self.run)
        sys_info = collect_disk_and_status(run=self.run)
        gh_info = self.get_gh(sync=sync_gh)

        weeks = [p["week"] for p in (mac["panes"] + desktop["panes"]) if p.get("week") is not None]
        week_pct = max(weeks) if weeks else None

        today = now.date()
        days_gainesville = (datetime.date(2026, 12, 13) - today).days
        days_singapore = (datetime.date(2026, 12, 24) - today).days

        return {
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "week_pct": week_pct,
            "system": sys_info,
            "mac": mac,
            "desktop": desktop,
            "prs": gh_info,
            "countdown": {
                "gainesville_days": days_gainesville,
                "singapore_days": days_singapore,
            },
        }


def render_html(state, ts_ip="100.81.77.87"):
    e = html.escape
    sys_info = state["system"]
    week = f"{state['week_pct']}%" if state["week_pct"] is not None else "?"
    zoe = sys_info["zoe"]
    zoe_cls = "ok" if zoe == "active" else "bad"
    ssd = sys_info["ssd"]
    prs = state["prs"]
    cd = state["countdown"]

    def render_panes(host_label, host_data):
        if not host_data["reachable"]:
            return f'<div class="card warn"><h3>{e(host_label)}</h3><p class="muted">Offline / unreachable: {e(host_data["error"] or "")}</p></div>'
        if not host_data["panes"]:
            return f'<div class="card"><h3>{e(host_label)} (0 panes)</h3><p class="muted">No open terminals.</p></div>'
        items = []
        for p in host_data["panes"]:
            st = p["state"]
            st_cls = "work" if st == "WORKING" else ("codex" if st == "CODEX" else ("shell" if st == "SHELL" else "idle"))
            ctx = p["ctx"]
            if ctx is None:
                ctx_html = '<span class="pill shell">—</span>'
            else:
                bar_cls = "bad" if ctx >= 18 else ("warn" if ctx >= 14 else "ok")
                ctx_html = f'<span class="pill {bar_cls}">ctx {ctx}%</span>'
            cold_html = '<span class="pill warn">COLD</span>' if p["cold"] else ""
            snip = f'<div class="snip">{e(p["snippet"])}</div>' if p["snippet"] else ""
            items.append(
                f'<div class="pane">'
                f'<div class="pane-top"><span class="ptitle">{e(p["title"])}</span>'
                f'<span class="badges"><span class="pill {st_cls}">{e(st)}</span>{ctx_html}{cold_html}</span></div>'
                f'{snip}</div>'
            )
        autos_html = ""
        enabled_autos = [a for a in host_data["automations"] if a["enabled"]]
        if enabled_autos:
            alines = [
                f'<span class="auto-chip"><b>{e(a["name"][:34])}</b> · {e(a["precheck"])}</span>'
                for a in enabled_autos
            ]
            autos_html = '<div class="autos">' + "".join(alines) + "</div>"
        return (
            f'<div class="card"><h3>{e(host_label)} <span class="cnt">{len(host_data["panes"])} panes</span></h3>'
            + "".join(items) + autos_html + "</div>"
        )

    ready_rows = []
    for r in prs["ready"]:
        cmd_attr = e(r["merge_cmd"], quote=True)
        ready_rows.append(
            f'<div class="pr-row">'
            f'<div><a href="{e(r["url"])}" target="_blank" rel="noopener"><b>{e(r["repo"])}#{r["number"]}</b></a> '
            f'<span class="pill ok">CLEAN</span> <span class="pill shell">{e(r["ci"])}</span>'
            f'<div class="pr-title">{e(r["title"][:95])}</div></div>'
            f'<button class="copy-btn" data-cmd="{cmd_attr}" onclick="copyCmd(this)">Copy merge</button>'
            f'</div>'
        )
    ready_html = "".join(ready_rows) if ready_rows else '<p class="muted">No CLEAN unblocked PRs in the latest 16 updated PRs (refreshing in background if just started).</p>'

    att_rows = []
    for r in prs["attention"]:
        vcls = "ok" if r["verdict"] == "CLEAN" else ("bad" if r["verdict"] == "NEEDS_WORK" else "warn")
        att_rows.append(
            f'<div class="pr-row compact">'
            f'<div><a href="{e(r["url"])}" target="_blank" rel="noopener"><b>{e(r["repo"])}#{r["number"]}</b></a> '
            f'<span class="pill {vcls}">{e(r["verdict"])}</span> <span class="pill shell">{e(r["ci"])}</span> '
            f'<span class="muted">{e(r["title"][:80])}</span></div></div>'
        )
    att_html = "".join(att_rows) if att_rows else '<p class="muted">Loading PR board...</p>'

    ao = sys_info["auto_orders"]
    inbox_html = "".join(f'<li><code>{e(f)}</code></li>' for f in ao["inbox"]) or '<li class="muted">Empty (all synced to Notion)</li>'
    done_html = "".join(f'<li><code>{e(f)}</code></li>' for f in ao["done"]) or '<li class="muted">None yet</li>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>ZAO Command Dashboard</title>
<style>
:root{{--bg:#0b0f17;--card:#131a27;--line:#222d42;--fg:#e6edf7;--muted:#8fa0bd;--ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--acc:#38bdf8;--purp:#a78bfa;}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding:14px;max-width:1280px;margin-inline:auto}}
a{{color:var(--acc);text-decoration:none}}a:hover{{text-decoration:underline}}
.top{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px}}
.brand{{font-size:19px;font-weight:700;letter-spacing:.2px}}.sub{{color:var(--muted);font-size:12px}}
.links{{display:flex;gap:8px;flex-wrap:wrap}}
.btn,button{{background:#1b2538;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:6px 11px;font-size:12px;cursor:pointer}}
.btn:hover,button:hover{{border-color:var(--acc)}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px;margin-bottom:14px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}}
.kpi .lab{{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px}}
.kpi .val{{font-size:20px;font-weight:700;margin-top:2px}}
.ok-txt{{color:var(--ok)}}.bad-txt{{color:var(--bad)}}.warn-txt{{color:var(--warn)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px;margin-bottom:12px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}}
.card.warn{{border-color:var(--warn)}}
h3{{margin:0 0 10px;font-size:14px;display:flex;justify-content:space-between;align-items:center}}
.cnt{{font-size:11px;color:var(--muted);font-weight:500}}
.pane{{border-top:1px solid var(--line);padding:8px 0}}.pane:first-of-type{{border-top:none;padding-top:2px}}
.pane-top{{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}}
.ptitle{{font-weight:600;font-size:13px}}.badges{{display:flex;gap:5px;flex-wrap:wrap}}
.snip{{color:var(--muted);font-size:12px;margin-top:3px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-word}}
.pill{{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600}}
.pill.ok,.pill.work{{background:rgba(34,197,94,.16);color:#4ade80}}
.pill.warn{{background:rgba(245,158,11,.16);color:#fbbf24}}
.pill.bad{{background:rgba(239,68,68,.18);color:#f87171}}
.pill.idle,.pill.shell{{background:rgba(143,160,189,.15);color:#cbd5e1}}
.pill.codex{{background:rgba(167,139,250,.18);color:#c4b5fd}}
.autos{{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;padding-top:8px;border-top:1px dashed var(--line)}}
.auto-chip{{background:#0f1522;border:1px solid var(--line);border-radius:6px;padding:3px 7px;font-size:11px;color:var(--muted)}}
.pr-row{{display:flex;justify-content:space-between;align-items:center;gap:10px;border-top:1px solid var(--line);padding:8px 0}}
.pr-row:first-of-type{{border-top:none;padding-top:2px}}
.pr-title{{font-size:12px;color:var(--muted);margin-top:2px}}
.copy-btn{{white-space:nowrap;background:rgba(56,189,248,.14);border-color:rgba(56,189,248,.4);color:#7dd3fc}}
.muted{{color:var(--muted);font-size:12px}}
ul.flist{{margin:4px 0 0;padding-left:16px;font-size:12px}}
.trip{{background:linear-gradient(90deg,rgba(56,189,248,.12),rgba(167,139,250,.12));border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin-bottom:12px;display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;font-size:13px}}
</style>
</head>
<body>
<div class="top">
  <div>
    <div class="brand">ZAO Fleet Command <span class="pill ok">Tailscale</span></div>
    <div class="sub">Updated {e(state["generated_at"])} · Auto-refresh 30s · Host {e(ts_ip)}</div>
  </div>
  <div class="links">
    <a class="btn" href="http://{e(ts_ip)}:3030" target="_blank">Vault UI :3030</a>
    <a class="btn" href="http://{e(ts_ip)}:7478" target="_blank">Load :7478</a>
    <a class="btn" href="/api/state" target="_blank">JSON</a>
    <button onclick="location.reload()">Refresh</button>
  </div>
</div>

<div class="trip">
  <div><b>Singapore WZC 2026:</b> {cd["singapore_days"]}d to flight (Thu Dec 24) · <b>Gainesville:</b> {cd["gainesville_days"]}d (Sun Dec 13)</div>
  <div class="muted">Reminders: Dec 24 insurance gap · Sat Dec 26 hotel/bag drop · SG Arrival Card Dec 24 · dagli + Gala outfit</div>
</div>

<div class="kpis">
  <div class="kpi"><div class="lab">Weekly Claude</div><div class="val ok-txt">{e(week)}</div></div>
  <div class="kpi"><div class="lab">ZOE VPS</div><div class="val {zoe_cls}-txt">{e(zoe)}</div></div>
  <div class="kpi"><div class="lab">Mac SSD Free</div><div class="val">{e(ssd["avail"])}</div></div>
  <div class="kpi"><div class="lab">Mac Load</div><div class="val">{e(sys_info["load"])}</div></div>
  <div class="kpi"><div class="lab">Open PRs</div><div class="val">{e(str(prs["total_open"]))}</div></div>
  <div class="kpi"><div class="lab">Ready to Merge</div><div class="val ok-txt">{len(prs["ready"])}</div></div>
</div>

<div class="grid">
  {render_panes("MacBook Air (Mac)", state["mac"])}
  {render_panes("Windows Desktop", state["desktop"])}
</div>

<div class="grid">
  <div class="card">
    <h3>Ready to Merge (CLEAN) <span class="cnt">GitHub checked {e(prs["fetched_at"])}</span></h3>
    {ready_html}
  </div>
  <div class="card">
    <h3>Active PRs Needing Attention <span class="cnt">Latest {prs["inspected"]} of {e(str(prs["total_open"]))}</span></h3>
    {att_html}
  </div>
</div>

<div class="grid">
  <div class="card">
    <h3>Auto-Orders Inbox <span class="cnt">{len(ao["inbox"])} pending</span></h3>
    <p class="muted">Drop <code>.md</code> files into <code>~/.zao/auto-orders/inbox/</code> — Mac hourly tick syncs them to Notion automatically.</p>
    <ul class="flist">{inbox_html}</ul>
  </div>
  <div class="card">
    <h3>Auto-Orders Processed <span class="cnt">recent done/</span></h3>
    <ul class="flist">{done_html}</ul>
  </div>
</div>

<script>
function copyCmd(btn){{
  const cmd = btn.getAttribute("data-cmd");
  navigator.clipboard.writeText(cmd).then(()=>{{
    const old = btn.textContent; btn.textContent = "Copied!";
    setTimeout(()=>btn.textContent = old, 1400);
  }});
}}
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
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send(200, "application/json", json.dumps({"ok": True, "ts_ip": ts_ip}))
                return
            if path == "/api/state":
                snap = cache.snapshot(sync_gh=False)
                self._send(200, "application/json", json.dumps(snap))
                return
            if path in ("/", "/index.html"):
                snap = cache.snapshot(sync_gh=False)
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
    args = parser.parse_args(argv)

    ts_ip = args.host or detect_tailscale_ip()
    cache = StateCache(enable_gh=not args.no_gh)

    if args.render_once:
        snap = cache.snapshot(sync_gh=not args.no_gh)
        Path(args.render_once).write_text(render_html(snap, ts_ip=ts_ip), encoding="utf-8")
        print(f"Rendered dashboard to {args.render_once}")
        return 0

    # Kick off initial GitHub cache warm in background so first page load is instant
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
