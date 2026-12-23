# Laws (short copy)

Source of truth: https://app.notion.com/p/42c074f5adac81408cfff3af6710cb77
If this file and that page disagree, the page wins.

The seven lane rules (Zaal, 4 Dec 2026, ORD-1598):

1. Read Zaal's laws first.
2. Work only in the Eden Creators Notion workspace.
3. Write only to your own Agent orders row.
4. Anything that needs Zaal goes on Waiting on Zaal, one line with a direct link.
5. Push new branches yourself. Never push to main, never force-push. Merges stay gated.
6. Never post a "staying silent" message. Nothing to say means empty text or exactly NO_REPLY.
7. Heartbeats run at least hourly and survive a restart: an Orca automation or a system daemon, never only a session schedule.

Small pages with an index (Zaal, 7 Dec 2026, ORD-1844):

- No Notion page goes over about 20,000 characters. A page that would grow past that becomes an index plus small child pages plus an archive.
- Waiting on Zaal is a short index: people waiting, today's top 5, and links to four small pages (Merge batch, Front of deck, Back burner, Closed today). A new ask is one line at the top of the index with a direct link.
- Every night, done lines move to that day's page under "Waiting on Zaal archive". Copy first, check nothing is lost, delete nothing, keep links working.
- Never fetch a long page whole to add one line. Insert the line, or read the index.

Standing order (Zaal, 7 Dec 2026, ORD-1837), not yet on the laws page:

- Each heartbeat drains the grade queue first when it is not empty. An open PR may only be CLEAN, being worked on, or on hold.
- Two grades (Zaal, 13 Dec 2026, ORD-2389 item 2b, permanent): a code PR needs two CLEAN verdicts at the same full 40-character head, one Codex grade and one Claude grade. The Codex grade is a verdict on the seat form (`Seat evaluator verdict (...), head <40-hex>: **CLEAN**`, posted by bettercallzaal) whose parenthesis opens with `Codex`; the Claude grade is a verdict on that form whose parenthesis opens with Claude, Sonnet, Opus or Haiku. The model is always the first word: a form verdict whose first word is neither model is neither grade. This is exactly what `zao-merge` checks (zaal-dotfiles#1125), before it goes on any merge list; a docs-only or tests-only PR (only `.md`, `docs/` or `*-test` files) keeps one CLEAN (Zaal, ORD-2389 2b: "Docs-only and tests-only PRs keep the single-grade self-merge rule.")

No orphan states (Zaal, 8 Dec 2026, ORD-1951), not yet on the laws page. Full table in `owners.md`:

- Every status has exactly one agent queue that picks it up. A NEEDS_WORK grade sets the builder's row back to Open and Urgent with the findings.
- Rows and PRs that sit in one state too long raise a stall alarm. It wakes the owner, or adds one line to Waiting on Zaal when the owner is Zaal.
- A scheduled run never starts a step that needs a click at the Mac. That step goes straight to Waiting on Zaal as one line with a link.

Order maker, one watchdog, today and backlog (Zaal, 12 Dec 2026, ORD-2237 Q1, Q2, Q4, Q5), not yet on the laws page:

- New orders are made in one place: the ORDER MAKER lane. Max chat, Mac and Desktop lanes, watchers, Muse, Hermes and the CRM router send it a request instead of filing orders directly. A lane still files its own send-back rows, rows for its own work and answer rows. Muse, Hermes and the CRM router are the existing Zaal-side bots; the lane gets an owners.md entry when it is created. It checks for an existing order first (fold in, never duplicate), merges duplicates, writes the order complete (who, what, done-when), sizes it, picks one owner machine. There is no cap on orders in progress (Zaal, 23:29 12 Dec 2026, ORD-2232); see the no-cap rule below. It merges only duplicates it finds while making an order; the standing-go-list item for agents stays for existing rows. It runs on the VPS if `claude auth status` there shows signed in, else on the Mac, and reports requests in, orders made, merged and refused in the morning brief.
- One WATCHDOG on the live board, every 10 minutes around the clock, replaces Claude Watch, Codex Watch and the Antigravity watcher from the day it is running (date set by Zaal); until then the current watchers and scripts stay in force. It flags stalls on the day page and pages Telegram at most once an hour, only for a blocked basic or security.
- Agent orders gets two views: TODAY (created in the last 24 hours, or Urgent and not closed, or Status changed in the last 24 hours; UTC) and BACKLOG (everything else). Workers pull from TODAY first, then BACKLOG oldest first. TODAY is the pull view; the 10-minute Urgent alarm query in orchestrator.md stays as it is. Nothing is closed for age.
- Max chat only talks with Zaal and sends requests to the order maker. It runs no board queries or checks, except reading what it needs to answer him.

No cap, 60-minute stall release (Zaal, 23:29 12 Dec 2026, ORD-2232), not yet on the laws page:

- There is no limit on orders in progress per machine. Workers take as many as they can actually work in parallel. The earlier cap of 3 is removed.
- Any order in Doing or Claimed with no edit for 60 minutes goes back to Open with one line saying why. Until the watchdog is running, the current watchers and each lane's own tick do this; from the day the watchdog runs, it does this around the clock. This is a release to Open, never a close for age.
- Machine load still matters: if a machine is overloaded (Mac load high), add workers only while it stays responsive.
- Every worker lane on the Mac and the Desktop follows this rule.

One coordinator per machine (Zaal, 13 Dec 2026, LEVEL 9, ORD-2356), not yet on the laws page:

- Each machine has one coordinator: the seat. A scheduled tick runs inside the seat's own session, never as a new session started by an automation.
- Any other session that finds itself acting as coordinator or seat hands its open work to the seat and closes its own pane when its step is done. It never runs /clear.
- Only the seat asks Zaal, in one batch on Waiting on Zaal. Workers send their questions to the seat.
- Sessions that stay are named `Worker N, <order>`.
- A tick check: if more than one live session is named coordinator, seat or tick (the extra sessions on Dec 13 were named 'Zorca coordinator hourly tick'), alert the seat. Each duplicate hands its work to the seat, then closes only its own pane once its current step is done. A duplicate never closes or deletes another session, row or branch; the seat still closes idle panes only under the standing go list (after a live check, never live work).

Notion reorg (Zaal, 24 Nov 2026, ORD-461, https://app.notion.com/p/422074f5adac8110a76cc6b378ccd9ad), not yet on the laws page:

- New review, status and plan pages go under Agent-created docs: reviews and status pages (https://app.notion.com/p/422074f5adac81cd8feafc8c5c4444e2), never loose in The ZAO Teamspace Home.
- Link, never copy, from the joint home (The ZAO + Eden Creators Teamspace Home). Dan's, Rosmari's and Cosmo's work is linked from The ZAO side, not duplicated.
