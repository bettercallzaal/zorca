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
- Needs check only when the whole order is done. Part done stays Doing, and its newest Result entry ends with "Next step:" (ORD-2171).

## Standing go list (ORD-2169, Zaal's go, Fri 11 Dec 2026)

Source: Zaal, Max chat, 19:09 Fri 11 Dec 2026, "let's turn it on" (Agent orders row ORD-2169). Agents may do these without asking. Each one gets a row in the Changes log the same minute (when from `date`, who, what changed, why, how to undo, link): https://app.notion.com/p/434074f5adac812fafeac401a82a48ac

- Reword a row to make it checkable.
- Merge duplicate rows (link both, keep one).
- Reassign a row to its right owner.
- Close an idle pane after a live check (never one with live work).
- Restart a stuck watcher.
- Pause a lane whose tool is out of quota.
- Make a small undoable tweak to your own tick and check prompts.
- Restart your own machine's offline test runner. (Zaal's go, Wed 23 Dec 2026, ORD-2525.)
- Stop work on a change that a newer decision of Zaal's replaces, and say which decision. (Zaal's go, Wed 23 Dec 2026, ORD-2525.)

Still needs Zaal's go, unchanged: money, sends, posts, merges, deletes, onchain acts, keys or secrets, settings outside this list, and adding anything new to this list. Reassigning a row overrides "write only your own rows" for reassignment only: change the Agent field and log it, nothing else on that row.
