# zorca: how the ZAO agents run

This repo holds how the two machines' agents run. Notion is the board; nothing
here is task state.

- On the Mac you are the orchestrator: read `roles/orchestrator.md` and follow it.
- On the Desktop you are the coordinator: read `roles/coordinator.md` and follow it.
- `laws.md` is a short copy of the lane rules. The Notion laws page is the source of truth.
- `scripts/` holds the tick queries. `briefs/` holds briefs for Antigravity.

Rules for this repo:

- No keys, no `.env`, no personal data, no finance amounts. The repo is public.
- Changes go by PR. Merges stay gated: a rule or prompt PR never self-merges. Once graded CLEAN with CI green it goes on Waiting on Zaal as a zao-merge line with its full 40-character head.
- No emoji, no em dash.
