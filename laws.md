# Laws (short copy)

Source of truth: https://app.notion.com/p/42c074f5adac81408cfff3af6710cb77
If this file and that page disagree, the page wins.

The seven lane rules (Zaal, 4 Dec 2026, ORD-1598):

1. Read Zaal's laws first.
2. Work only in the Eden Creators Notion workspace.
3. Write only to your own Agent orders row.
4. Anything that needs Zaal goes on Waiting on Zaal, one line with a direct link.
5. Push new branches yourself. Never push to main, never force-push. Merges stay gated.
6. Never answer with a placeholder such as "no reply", "no change" or "idle" (Zaal, 23 Dec 2026). When a message comes in or a helper finishes, say in one line what you learned, then start the next job.
7. No heartbeats, hourly ticks, nightly pickup or scheduled prune runs (Zaal, 17 Dec 2026). A worker does one bounded job, writes its receipt, and parks. No claim is released for inactivity.

Small pages with an index (Zaal, 7 Dec 2026, ORD-1844):

- No Notion page goes over about 20,000 characters. A page that would grow past that becomes an index plus small child pages plus an archive.
- Waiting on Zaal is a short index: people waiting, today's top 5, and links to four small pages (Merge batch, Front of deck, Back burner, Closed today). A new ask is one line at the top of the index with a direct link.
- No nightly run (Zaal, 17 Dec 2026). When a job asks for it, done lines move to that day's page under "Waiting on Zaal archive". Copy first, check nothing is lost, delete nothing, keep links working.
- Never fetch a long page whole to add one line. Insert the line, or read the index.

Standing order (Zaal, 7 Dec 2026, ORD-1837), not yet on the laws page:

- A grading job drains the grade queue first when it is not empty. An open PR may only be CLEAN, being worked on, or on hold.
- Two grades (Zaal, 13 Dec 2026, ORD-2389 item 2b, permanent): a code PR needs two CLEAN verdicts at the same full 40-character head, one Codex grade and one Claude grade. The Codex grade is a verdict on the seat form (`Seat evaluator verdict (...), head <40-hex>: **CLEAN**`, posted by bettercallzaal) whose parenthesis opens with `Codex`; the Claude grade is a verdict on that form whose parenthesis opens with Claude, Sonnet, Opus or Haiku. The model is always the first word: a form verdict whose first word is neither model is neither grade. This is exactly what `zao-merge` checks (zaal-dotfiles#1125), before it goes on any merge list; a docs-only or tests-only PR (only `.md`, `docs/` or `*-test` files) keeps one CLEAN (Zaal, ORD-2389 2b). No PR merges itself, docs-only and tests-only included: Zaal merges (Zaal, 17 Dec 2026).

Test copies (Zaal, 23 Dec 2026, ORD-2563), not yet on the laws page:

- Every lane deletes its own test copy of a PR when its review is posted. Before deleting, it checks that every commit is on GitHub and that there are no unsaved files worth keeping. It deletes only copies it made.
- No new test copy when the machine has under 15 GB free. Read the PR on GitHub instead and say in the review that no local run was done.

No orphan states (Zaal, 8 Dec 2026, ORD-1951), not yet on the laws page. Full table in `owners.md`:

- Every status has exactly one agent queue that picks it up. A NEEDS_WORK grade sets the builder's row back to Open and Urgent with the findings.
- Rows and PRs that sit in one state too long raise a stall alarm. It wakes the owner, or adds one line to Waiting on Zaal when the owner is Zaal.
- A scheduled run never starts a step that needs a click at the Mac. That step goes straight to Waiting on Zaal as one line with a link.

Order maker, one watchdog, today and backlog (Zaal, 12 Dec 2026, ORD-2237 Q1, Q2, Q4, Q5), not yet on the laws page:

- New orders are made in one place: the ORDER MAKER lane. Max chat, Mac and Desktop lanes, watchers, Muse, Hermes and the CRM router send it a request instead of filing orders directly. A lane still files its own send-back rows, rows for its own work and answer rows. Muse, Hermes and the CRM router are the existing Zaal-side bots; the lane gets an owners.md entry when it is created. It checks for an existing order first (fold in, never duplicate), merges duplicates, writes the order complete (who, what, done-when), sizes it, picks one owner machine and respects the cap of 3 in progress (count of Claimed plus Doing rows per machine, read from Agent orders Status). It merges only duplicates it finds while making an order; the standing-go-list item for agents stays for existing rows. It runs on the VPS if `claude auth status` there shows signed in, else on the Mac, and reports requests in, orders made, merged and refused in the morning brief.
- One WATCHDOG on the live board, every 10 minutes around the clock, replaces Claude Watch, Codex Watch and the Antigravity watcher from the day it is running (date set by Zaal); until then the current watchers and scripts stay in force. Nothing in this repo starts it: whether the 17 Dec no-heartbeat rule (rule 7) cancels or excepts it is not decided here, so it does not start without Zaal's word. It flags stalls on the day page and pages Telegram at most once an hour, only for a blocked basic or security.
- Agent orders gets two views: TODAY (created in the last 24 hours, or Urgent and not closed, or Status changed in the last 24 hours; UTC) and BACKLOG (everything else). Workers pull from TODAY first, then BACKLOG, Urgent first and never sorted by age (ORD-2286). TODAY is the pull view; `scripts/urgent-check.sql` stays as it is and runs only when a job asks for it (no ten-minute alarm, Zaal, 17 Dec 2026). Nothing is closed for age.
- Max chat only talks with Zaal and sends requests to the order maker. It runs no board queries or checks, except reading what it needs to answer him.

One coordinator per machine (Zaal, 13 Dec 2026, LEVEL 9, ORD-2356), not yet on the laws page:

- Each machine has one coordinator: the seat. No scheduled tick runs (Zaal, 17 Dec 2026). Every job runs in a session Zaal or the seat starts, never in one started by an automation.
- Any other session that finds itself acting as coordinator or seat hands its open work to the seat and closes its own pane when its step is done. It never runs /clear.
- Only the seat asks Zaal, in one batch on Waiting on Zaal. Workers send their questions to the seat.
- Tabs, threads and workspaces start with `Mac:` or `Desktop:`, then the job in plain words. Numbered workspace names, like `(9) site - building`, stay as they are for now. The leads are `Mac: LEAD` and `Desktop: LEAD`, and Zaal pastes only into those. A lead that gets a paste for the other machine does not start it (Zaal, 23 Dec 2026, ORD-2550). Details: `roles/`.
- A duplicate check: if more than one live session is named coordinator, seat or tick (the extra sessions on Dec 13 were named 'Zorca coordinator hourly tick'), alert the seat. Each duplicate hands its work to the seat, then closes only its own pane once its current step is done. A duplicate never closes or deletes another session, row or branch; the seat still closes idle panes only under the standing go list (after a live check, never live work).

Notion reorg (Zaal, 24 Nov 2026, ORD-461, https://app.notion.com/p/422074f5adac8110a76cc6b378ccd9ad), not yet on the laws page:

- New review, status and plan pages go under Agent-created docs: reviews and status pages (https://app.notion.com/p/422074f5adac81cd8feafc8c5c4444e2), never loose in The ZAO Teamspace Home.
- Link, never copy, from the joint home (The ZAO + Eden Creators Teamspace Home). Dan's, Rosmari's and Cosmo's work is linked from The ZAO side, not duplicated.
