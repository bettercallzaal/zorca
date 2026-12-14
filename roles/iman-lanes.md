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

Who may file: only IMan or Zaal. Before acting on a row, read who created it (the
row's page info in Notion). Anyone else: set the row Blocked with "not filed by IMan
or Zaal" and do nothing more.

## The query

Every tick, run `scripts/iman-lanes.sql` and act on each row it returns, oldest first.
It returns up to 20 rows per tick; any more wait for later ticks (41 rows take 3 ticks).
A title with no name after the colon and space (`[IMan] OPEN LANE:` or
`[IMan] OPEN LANE:foo`) is not returned. If IMan files one, it stays Open until he fixes it.

One tick at a time: ticks run in the seat's own session, one after another, so two
ticks never act together. As a guard all the same, re-read the row just before
claiming it (rows mode) and act only if its Status is still `Open`. After claiming,
re-read it once more and go on only if Claimed at is the time you wrote; otherwise
another tick has it, so leave it.

Fields it reads, all on Agent orders:

- `Order ID`: the row's number (ORD-n), for Result lines.
- `Order`: the title, which starts `[IMan] OPEN LANE: ` or `[IMan] CLOSE LANE: `.
- `Status`: it returns only `Open` rows, so a row this tick claimed is never picked again.
- `Agent`, `Kind`, `Who`: must be `Desktop coordinator`, `Lane` and `IMan + agent`.
- `Created`: the row's creation time, for oldest first.
- `url`: the row's page link, to write Result and read who created it.

`Done`, `Archived` and `Blocked` are Status values, not fields.

## OPEN LANE

1. If a pane named `iman <name>` is already open, set the row Blocked with "lane
   already open" and stop. Never open a second pane for one name.
   Count the IMan lanes open now (panes named `iman <name>`). At 3 already, set the
   row Blocked with "3 IMan lanes already open: close one first" and stop.
2. Claim the row (Status Claimed, Claimed at from `date -u`), with the guard above.
3. Open a new Orca pane named `iman <name>` with the row's Details as its brief, plus
   the limits below.
4. Write the pane name and the time from `date` in Result. Set Status Doing.

## CLOSE LANE

1. Find the pane `iman <name>`. None: set the row Done with "no open lane by that name"
   and stop. A Done row is never returned again.
2. Claim the row (Status Claimed, Claimed at from `date -u`), with the guard above.
3. Tell the pane to finish its current step, push its branch, and write one handoff
   line (branch, last commit, what is left).
4. Copy that handoff line into Result, then close the pane. Never /clear.
5. Set the CLOSE row Done and the matching OPEN row Done, each with the handoff line.

## Limits for every IMan lane

- At most 3 IMan lanes open at once.
- Pushes only to a new branch named `iman/<name>`, in the one repo the brief names, and
  only in the bettercallzaal or ZAODEVZ GitHub accounts. Never push to main, never
  force-push. PRs go through the normal grade, and merges stay with Zaal.
- No sends, posts, merges, spends, deletes, onchain acts or keys. Those stay with Zaal (Tier C).
- No message to IMan, from the lane or the coordinator, without Zaal's go. Report on
  the row only.
- A lane brief that asks for any of those, or names no repo: set the row Blocked with
  the reason, do not open it.
