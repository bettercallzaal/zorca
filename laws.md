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

Never delete anything important (Zaal, Mon Dec 7, ORD-1882):

- Nothing of Zaal's is ever deleted outright: his files, chat logs, backups, media, repos with unpushed work, or anything that can't be rebuilt.
- Storage work either moves (copy, verify count, bytes and checksum, then remove the original) or clears only things that rebuild themselves (caches, node_modules, grader checkouts of merged or closed PRs, unavailable simulators).
- Anything unclear is tagged ASK ZAAL and left alone.
- Every delete or clear needs Zaal's word on the exact list first.
