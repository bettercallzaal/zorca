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

Time is never a measure (Zaal, 13 Dec 2026, level 10, ORD-2286), not yet on the laws page:

- Report open work by priority and by "moved since last review: yes or no", never by age. Never call a bulk close "done". Never close or deprioritize anything for age: an order from a week ago is still work that has not moved.
- No age buckets (idle 1+, 3+, 7+ days) as a headline in a brief, the Fleet status page or a watcher report. Use "not moved since its last review" counts by priority.
- Each 5-minute tick takes the top unmoved agent-owned order by priority (Urgent, then Sparkz, fleet health, FarmDrop, Respect) and moves it: do it, write a real Result with proof, or set Blocked with the exact reason. Post the count of agent orders moved per hour on the Fleet status page, on its own line, separate from the agent-session count line.
- Any error Zaal rates level 5 or above makes an Urgent fix order at once, owned by one machine, worked before anything else, closed only with proof the fix is live. The error-log ingest creates it.

No orphan states (Zaal, 8 Dec 2026, ORD-1951), not yet on the laws page. Full table in `owners.md`:

- Every status has exactly one agent queue that picks it up. A NEEDS_WORK grade sets the builder's row back to Open and Urgent with the findings.
- Rows and PRs that sit in one state too long raise a stall alarm. It wakes the owner, or adds one line to Waiting on Zaal when the owner is Zaal.
- A scheduled run never starts a step that needs a click at the Mac. That step goes straight to Waiting on Zaal as one line with a link.

Order maker, one watchdog, today and backlog (Zaal, 12 Dec 2026, ORD-2237 Q1, Q2, Q4, Q5), not yet on the laws page:

- New orders are made in one place: the ORDER MAKER lane. Max chat, Mac and Desktop lanes, watchers, Muse, Hermes and the CRM router send it a request instead of filing orders directly. A lane still files its own send-back rows, rows for its own work and answer rows. Muse, Hermes and the CRM router are the existing Zaal-side bots; the lane gets an owners.md entry when it is created. It checks for an existing order first (fold in, never duplicate), merges duplicates, writes the order complete (who, what, done-when), sizes it, picks one owner machine and respects the cap of 3 in progress (count of Claimed plus Doing rows per machine, read from Agent orders Status). It merges only duplicates it finds while making an order; the standing-go-list item for agents stays for existing rows. It runs on the VPS if `claude auth status` there shows signed in, else on the Mac, and reports requests in, orders made, merged and refused in the morning brief.
- One WATCHDOG on the live board, every 10 minutes around the clock, replaces Claude Watch, Codex Watch and the Antigravity watcher from the day it is running (date set by Zaal); until then the current watchers and scripts stay in force. It flags stalls on the day page and pages Telegram at most once an hour, only for a blocked basic or security.
- Agent orders gets two views: TODAY (created in the last 24 hours, or Urgent and not closed, or Status changed in the last 24 hours; UTC) and BACKLOG (everything else). Workers pull the top unmoved order by priority (Urgent, then Sparkz, fleet health, FarmDrop, Respect) across TODAY and BACKLOG together, never by age (ORD-2286 supersedes the TODAY-first pull here). Recency breaks a tie only: between two orders of the same priority, the one in TODAY goes first. It never puts a lower priority ahead of a higher one and never drops an order. The 10-minute Urgent query has no time window: it reads the Open Urgent rows of the agent that runs it, any age, in priority order, at most 20 a run. Nothing is closed for age.
- Max chat only talks with Zaal and sends requests to the order maker. It runs no board queries or checks, except reading what it needs to answer him.
