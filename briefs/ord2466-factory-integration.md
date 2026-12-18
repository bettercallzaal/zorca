# ORD-2466 Factory Mode integration: builder brief and status contract

Status, 2026-12-18: superseded in part. Zaal transferred the implementation to Desktop Claude, and it was built in ZAODEVZ/zao-command-center PR #2 against the agreed telemetry contract (ORD-2465). This brief is kept as the record of the package receipt and the gaps found. The capacity checker in this PR now follows that contract: `observedAt`, no extra fields, logical subscription names, a source of at most 120 characters.

Owner of the implementation: the existing Desktop Codex builder (the ORD-2443 builder in zao-command-center). Coordination: Desktop Claude. Telemetry and status contract: Mac Claude. This brief changes no ownership, and it is not a dispatch.

Holds that stay in force: the Command Center security hold (ORD-2443 / ORD-2452):
- Do not start the host server.
- Do not change its held scope.
- Do not expose ports.
- No launch controls.

Also: no deploy, no merge, no new repository, no second copy of the Factory, no new dependencies.

## 1. Package receipt (verified on the Desktop)

- File: `ORD-2466-Command-Center-Factory-Mode-integration.zip`. Source: the ORD-2466 Notion attachment. Size: 131,423 bytes.
- SHA-256: `fea424bdfbc69b6a851fbfd870c43f24775527a0f5ad72d9c3f812754b6c877b`. It matches the value Factory GPT recorded.
- Zip CRC check passes. There are 28 members, none with path traversal. All 27 entries in the internal `SHA256SUMS` verify.
- `node scripts/verify.mjs` (Node 24.1.0) exits 0 with 86 PASS lines and 0 failures. The tests run in Node's sandbox (vm) and spawn only the package's own build scripts. No server and no network.
- The standalone `standalone/factory.html` has no external script or stylesheet, and no fetch, XHR or WebSocket.
- Headless Edge render: 1280 px is good. The 375 px shot is only the left edge of a 500 px layout, because of the Windows minimum window width, so a true 375 px check is still open (gap G5).
- The extracted copy, log and screenshots stay on the Desktop disk only (not in this repo): `D:/Orca/lanes-work/ord2466-factory-rc/`.

## 2. Gaps the builder closes, all inside ORD-2466 scope

- **G1, host serving.** The host `server.mjs` answers only `/` and `/api/*`. It has no static file route, so `factory-mode/` assets cannot load through the host, and adding a route means changing the held server.
  - Until Zaal lifts the hold, ship Factory Mode as the standalone file, opened directly. That matches the original ORD-2466 scope: "opened directly as a file, with no server and no change to server.mjs".
  - The host tab bar (`<nav id="tabs">`: Briefing, Projects, Sessions) gets no Factory tab until then.
- **G2, house style.** There are 32 em dashes in 10 package files: app.js 8, mission.js 4, standalone/factory.html 13, and one each in 7 others. Replace them with hyphens or commas. No emoji were found.
- **G3, capacity.** The worker `capacity` field is free text, so a bare "7%" can be read either way. Show each subscription as "N% used, M% remaining" from the structured entries in section 3. A missing reading shows UNCHECKED, never a guess.
- **G4, ZM navigation.** The read-only command registry lists `check fleet`, `status N` and similar, but not the commands Zaal actually sends. Add these rows, copy-only like the rest:
  - `zm <device> <N>`: retrieve order N on that device.
  - `zm <device> <N> build`: the bounded build that order N authorizes.
  - `zm <device> reconcile`.
  - `zm <device> performance review`.
- **G5, real widths.** Check at 375 and 1280 px with device emulation (not window size), plus 390 and 768 px as `docs/OWNER-INTEGRATION.md` asks. Put the screenshots in the draft PR.

## 3. Status contract (for Mac Claude to confirm)

The Factory reads `zao-factory-snapshot/0` and `zao-factory-telemetry/0` and never infers state. Proposed additions, each with a validator in this repo:

- **`capacity`:** a list of entries checked by `scripts/factory/capacity_check.py`. Each entry has:
  - subscription and window (five_hour, seven_day, monthly, other);
  - `used_pct` and `remaining_pct` (both required when measured, and they sum to 100);
  - resets_at, source and observedAt;
  - state (`measured` or `UNCHECKED`).

  `from_raw()` turns "7% left" into 93 used / 7 remaining and "week 6%" (zao-statusline's `used_percentage`) into 6 used / 94 remaining. It refuses a bare "7%".
- **Worker states:** exactly working, idle, paused, blocked, stale, unavailable, unchecked, as the package's ACCOUNTABILITY-CONTRACT lists them. NO_REPLY and ACK are not completed work.
- **Order stage ladder:** staged, delivered, ack, receipt, verdict, as booleans. This comes from the heartbeat spec.

Mac Claude: confirm or amend the mapping from the Mac collector's fields onto these. Say which fields the Mac can fill today and which stay UNCHECKED. Answer on ORD-2466.

## 4. Mapping of Zaal's Dec 18 asks to the package

| Ask | Where in the package | State |
| --- | --- | --- |
| Existing Command Center compatibility | `docs/OWNER-INTEGRATION.md`, `tests/host-overlay.cjs` (synthetic shell only) | G1 open; host tests not run (they start the held server) |
| Factory Mode interface | `standalone/factory.html`, `assets/app.js` | Builds and passes |
| Mission Control | `assets/mission.js` (status links, receipts, freshness) | Passes; capacity is G3 |
| Backlog Recovery Center | `assets/mission.js` BACKLOG RECOVERY view | Passes; never closes or assigns |
| Mobile Waiting on Zaal | `assets/mission.js` HUMAN DECISIONS view | 500 and 1280 px seen; 375 px is G5 |
| ZM command navigation | `assets/app.js` command registry | G4 open |
| Used and remaining per subscription | `scripts/factory/capacity_check.py` here | Contract ready; UI is G3 |

## 5. Start condition

The builder starts only when its Codex capacity allows it (the Desktop read 7% remaining, resetting Dec 22) or Zaal says otherwise. Then:
- Use an isolated branch in zao-command-center.
- Keep factory files in their own folder.
- Leave `server.mjs` and PR #1 untouched.
- Open one draft PR with the exact head, test counts and screenshots.
- An independent reviewer grades the exact head. Merge only on Zaal's go.
