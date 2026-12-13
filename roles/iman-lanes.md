# IMan lane control (ORD-2180)

Source: Zaal, 15:26 Sat 12 Dec 2026 (Agent orders row ORD-2180): IMan may open and
close lanes on Zaal's Desktop from Notion. The Desktop coordinator carries this out
every tick. The guide IMan reads is the Notion page "How IMan opens and closes
Desktop lanes".

## The rows

IMan files a row in Agent orders with:

- Order (title): `[IMan] OPEN LANE: <name>` or `[IMan] CLOSE LANE: <name>`
- Agent: `Desktop coordinator`
- Kind: `Lane`
- Who: `IMan + agent`
- Details: for OPEN, the lane's brief (repo, goal, done-when). For CLOSE, nothing more is needed.

Every tick, run `scripts/iman-lanes.sql` and act on each row it returns, oldest first.

## OPEN LANE

1. Count the IMan lanes open now (panes named `iman <name>`). At 3 already, set the
   row Blocked with "3 IMan lanes already open: close one first" and stop.
2. Claim the row (Status Claimed, Claimed at from `date -u`).
3. Open a new Orca pane named `iman <name>` with the row's Details as its brief, plus
   the limits below.
4. Write the pane name and the time from `date` in Result. Set Status Doing.

## CLOSE LANE

1. Find the pane `iman <name>`. None: set the row Done with "no open lane by that name".
2. Tell the pane to finish its current step, push its branch, and write one handoff
   line (branch, last commit, what is left).
3. Copy that handoff line into Result, then close the pane. Never /clear.
4. Set the CLOSE row Done and the matching OPEN row Done, each with the handoff line.

## Limits for every IMan lane

- At most 3 IMan lanes open at once.
- New branches only. Never push to main, never force-push. PRs go through the normal grade.
- No sends, posts, merges, spends, deletes, onchain acts or keys. Those stay with Zaal (Tier C).
- A lane brief that asks for any of those: set the row Blocked with the reason, do not open it.
