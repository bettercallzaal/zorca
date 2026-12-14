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

No orphan states (Zaal, 8 Dec 2026, ORD-1951), not yet on the laws page. Full table in `owners.md`:

- Every status has exactly one agent queue that picks it up. A NEEDS_WORK grade sets the builder's row back to Open and Urgent with the findings.
- Rows and PRs that sit in one state too long raise a stall alarm. It wakes the owner, or adds one line to Waiting on Zaal when the owner is Zaal.
- A scheduled run never starts a step that needs a click at the Mac. That step goes straight to Waiting on Zaal as one line with a link.

Order maker, one watchdog, today and backlog (Zaal, 12 Dec 2026, ORD-2237 Q1, Q2, Q4, Q5), not yet on the laws page:

- New orders are made in one place: the ORDER MAKER lane. Max chat, Mac and Desktop lanes, watchers, Muse, Hermes and the CRM router send it a request instead of filing orders directly. A lane still files its own send-back rows, rows for its own work and answer rows. Muse, Hermes and the CRM router are the existing Zaal-side bots; the lane gets an owners.md entry when it is created. It checks for an existing order first (fold in, never duplicate), merges duplicates, writes the order complete (who, what, done-when), sizes it, picks one owner machine and respects the cap of 3 in progress (count of Claimed plus Doing rows per machine, read from Agent orders Status). It merges only duplicates it finds while making an order; the standing-go-list item for agents stays for existing rows. It runs on the VPS if `claude auth status` there shows signed in, else on the Mac, and reports requests in, orders made, merged and refused in the morning brief.
- One WATCHDOG on the live board, every 10 minutes around the clock, replaces Claude Watch, Codex Watch and the Antigravity watcher from the day it is running (date set by Zaal); until then the current watchers and scripts stay in force. It flags stalls on the day page and pages Telegram at most once an hour, only for a blocked basic or security.
- Agent orders gets two views: TODAY (created in the last 24 hours, or Urgent and not closed, or Status changed in the last 24 hours; UTC) and BACKLOG (everything else). Workers pull from TODAY first, then BACKLOG oldest first. TODAY is the pull view; the 10-minute Urgent alarm query in orchestrator.md stays as it is. Nothing is closed for age.
- Max chat only talks with Zaal and sends requests to the order maker. It runs no board queries or checks, except reading what it needs to answer him.

Never idle (ORD-2351, https://app.notion.com/p/435074f5adac81dfa85fd457ee8b2891 , Zaal's words in its Details at 3:01 PM EST Sun 13 Dec 2026), not yet on the laws page. Proposed in that row; takes effect on merge, on the Desktop first and on the Mac when it is back.

- A worker that finishes pulls the next Open order itself: Urgent first, then TODAY, then BACKLOG oldest first. It does not wait for the coordinator. "running 0" while Open orders exist is a stall.
- Release a Claimed or Doing row back to Open only when all three hold, checked in this order: (1) the row has no signed work line at all since its claim line; (2) the claim is more than 15 minutes old; (3) a live check of the owner's pane or worker, made right then (orca terminal list or ListAgents, not memory), shows the owner is not on that row. The row counts as a stall only after (3). If any of the three fails, leave the row as it is. The release is one line on the row saying why; it releases, never closes. For claims this replaces the 60-minute release from ORD-2232.
- Workers: keep 5 busy while Open orders exist. A 6th or 7th starts only while CPU on the load snapshot is below 80%. At 80% or above, start no new worker of any number and let the running ones finish; being under 5 then is not a stall. Read CPU from the load snapshot, not from memory.
- The coordinator writes a handoff file at 15% context left, then runs /compact or opens a fresh coordinator tab. Never /clear.
- Every write on a row or page is signed with the worker: "Worker N".
- Every stall gets one line, with its cause, on the WEEK GOAL scorecard row in Agent orders. Release lines and scorecard lines are internal Notion board writes, not outside posts, so they need no go from Zaal.
