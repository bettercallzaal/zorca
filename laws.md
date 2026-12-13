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
- Cap per machine (Zaal 21:22 Sat 12 Dec 2026, ORD-2232): at most 3 rows in Doing or Claimed per machine (Mac, Desktop). Finish, or hand a row back to Open with a one-line reason, before claiming another. Standing worker lanes hold one row each.
- Stall flag (ORD-2232): a Doing row with no edit for 60 minutes gets one line on the day page (row, machine, last step); the watchdog re-wakes it.
- Qwen panes (ORD-2232, Zaal's go, once the Desktop runs Ollama plus Qwen): cheap simple work (sorting rows, checking links, live checks, first drafts) may run in Orca panes on local Qwen. Hard coding and grading stay on Claude or Codex. Private data stays local. Hermes is only the Telegram voice.
- A scheduled run never starts a step that needs a click at the Mac. That step goes straight to Waiting on Zaal as one line with a link.
