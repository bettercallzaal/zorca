# IMan lane control (ORD-2180)

Source: Zaal, 15:26 Sat 12 Dec 2026 (Agent orders row ORD-2180): IMan may open and
close lanes on Zaal's Desktop from Notion. The Desktop coordinator carries this out
in each bounded job. The guide IMan reads is the Notion page "How IMan opens and closes
Desktop lanes".

Nothing runs on a timer. A row waits until Zaal or the seat starts the next job, which
can be hours or longer, so do not expect a quick answer.

## Only this file handles these rows

A row with Agent `Desktop coordinator` whose title starts `[IMan] OPEN LANE:` or
`[IMan] CLOSE LANE:` is handled only by this file, whatever its status. No other job step
claims it, works it or acts on a Quick answer on it, even when a stall or row check lists
it. `scripts/open-rows.sql`, `scripts/urgent-check.sql` and `scripts/quick-answers.sql`
leave these rows out. A row with such a title and another Agent is an ordinary row of that
agent.

## The rows

IMan files a row in Agent orders with:

- Order (title): `[IMan] OPEN LANE: <name>` or `[IMan] CLOSE LANE: <name>`
- Agent: `Desktop coordinator`
- Kind: `Lane`
- Who: `IMan + agent`
- Details: for OPEN, the lane's brief (repo, goal, done-when). For CLOSE, nothing more is needed.

Who may file: only IMan or Zaal, by hand. Step 0 of OPEN and CLOSE checks this (see
"Who filed it" below). Anything else: the row is Blocked and nothing else is done.

## Who filed it

Agent orders has no created-by column, and neither SQL nor a page fetch shows the
creator. The version history does. Run `notion-get-version-changes` on the row's `url`
with `start_time` one minute before its `Created` time and no `end_time` (so it runs to
now). This covers the row's whole life, not only its creation.

Notion merges edits into records: one `properties` record for the row (its `action` is
`added`) and one record per added block. Each record lists every contributor in the
range, as `user://<id>` with an optional `source`. A creator and a later editor show up
side by side in the same record, so the check reads all of them.

The check passes only if all of these hold:

- There is a `properties` record with `action` `added`.
- Every contributor on every record is Zaal's Notion user id. Check it with
  `python3 scripts/iman-filer-check user://<id> [user://<id> ...]`, giving it every
  contributor (on Windows, `python`). Only exit code 0 passes.
- No contributor has a `source` field. A `source` of `mcp`, `notion_ai`,
  `custom_agent` or `database_automation` means a tool wrote to the row.

Why the whole history: agents write to Notion through Zaal's connection, so an agent
edit also shows Zaal's id, with `source` `mcp`. If only the creation counted, an agent
could later rewrite the title, Details, Who or Agent of a hand-made row, and Details
becomes the pane's brief. Any tool edit before the job reads the row fails the check.

Run step 0 before the job writes anything to the row. The job's own claim is an
MCP write and would fail the check if it came first.

The id is personal data and this repo is public, so it is never written here, in a row
or in a PR. The script reads it from `~/.zao/iman-lane-filer`, a file on the Desktop
outside the repo that holds the id and nothing else. Zaal puts it there once. A job
never creates, fills or changes that file, and never copies an id into it from a row's
history.

Fail closed. Any of these is a failed check: `scripts/iman-filer-check` exits with
anything but 0 (the setting missing, empty or not one id included), a tool error or timeout, the tool not
available, a record marked `truncated`, a result that says there is more to page
through, a contributor that cannot be read as a `user://` id, or anything else
unexpected. On a failed check the row is Blocked and nothing is acted on.

No retry: a Blocked row is not Open, so the query never returns it again. To try
again, the filer files a new row by hand.

Allowed filers today: Zaal only, by hand in Notion. IMan has no Notion user in this
workspace, so no row can show him as a contributor. Until Zaal adds one and the check
is changed to accept its id, IMan's lane rows are filed by Zaal.

`Who` and the `[IMan]` title prefix are free text anyone can type; they are not proof
of who filed the row.

## The lane name

`<name>` goes into a branch name (`iman/<name>`), a pane name and a quoted SQL string.
It may hold only letters a-z and A-Z, digits, and hyphens, is 1 to 40 characters long,
and starts with a letter or digit. No spaces, quotes or other characters.

## The query

In each bounded job, run `scripts/iman-lanes.sql` and act on each row it returns, oldest first.
It returns up to 20 rows per job; any more wait for later jobs (41 rows take 3 jobs).
Each row comes with `Problem`. Empty: the row fits, so follow OPEN LANE or CLOSE LANE.
Not empty: see "Rows that do not fit".

One job at a time: only one bounded job handles these rows at once. As a guard all the
same, re-read the row just before
claiming it (rows mode) and act only if its Status is still `Open`. After claiming,
re-read it once more and go on only if Claimed at is the time you wrote; otherwise
another job has it, so leave it.

Fields it reads, all on Agent orders:

- `Order ID`: the row's number (ORD-n), for Result lines.
- `Order`: the title, which starts `[IMan] OPEN LANE: ` or `[IMan] CLOSE LANE: `.
- `Status`: it returns only `Open` rows, so a row a job claimed is never picked again.
- `Agent`: must be `Desktop coordinator`, or the query does not return the row.
- `Kind`, `Who`: must be `Lane` and `IMan + agent`, or the row does not fit.
- `Details`: for OPEN, the lane's brief; step 3 gives it to the new pane.
- `Created`: the row's creation time, for oldest first and for the filer check.
- `url`: the row's page link, to write Result and read who created it.

`Done`, `Archived` and `Blocked` are Status values, not fields.

## Rows that do not fit

The query returns every Open lane-titled row of the Desktop coordinator, so a mistyped
one is not left with nobody. A row does not fit when its `Kind` is not `Lane`, its `Who`
is not `IMan + agent` (empty counts), or its title has no valid name (`[IMan] OPEN LANE:`,
`[IMan] OPEN LANE:foo`, a name with a space or a quote). Claim it as in step 1 of OPEN
LANE, then set it Blocked with "not a lane row: <Problem>" and stop. Open and close
nothing. A Blocked row is not retried: the filer files a new row by hand.

## OPEN LANE

0. Filer check (see "Who filed it"). If it fails, claim the row as in step 1, then set
   it Blocked with "not filed by IMan or Zaal" and stop.
1. Claim the row (Status Claimed, Claimed at from `date -u`), with the guard above.
   Every later write, Blocked included, comes after this claim.
2. If a pane named `iman <name>` is already open, set the row Blocked with "lane
   already open" and stop. Never open a second pane for one name.
   Count the IMan lanes open now (panes named `iman <name>`). At 3 already, set the
   row Blocked with "3 IMan lanes already open: close one first" and stop.
3. Open a new Orca pane named `iman <name>` with the row's Details as its brief, plus
   the limits below.
4. Write the pane name and the time from `date` in Result. Set Status Doing.

## CLOSE LANE

0. Filer check (see "Who filed it"). If it fails, claim the row as in step 1, then set
   it Blocked with "not filed by IMan or Zaal" and stop.
1. Claim the row (Status Claimed, Claimed at from `date -u`), with the guard above.
   Every later write comes after this claim.
2. Find the pane `iman <name>`. None: set the row Done with "no open lane by that name"
   and stop. A Done row is never returned again.
3. Find the matching OPEN row. `scripts/iman-lanes.sql` cannot, because it returns only
   Open rows and the OPEN row is Doing. Run this query instead, with `<name>` exactly as
   in the CLOSE title:
   `SELECT "Order ID", "Result", url FROM "collection://41f074f5-adac-813b-98fe-000b6b8e7180"
   WHERE "Order" = '[IMan] OPEN LANE: <name>' AND "Status" = 'Doing'
   AND "Agent" = 'Desktop coordinator' AND "Kind" = 'Lane' AND "Who" = 'IMan + agent'`.
   Exactly one row must come back, and its `Result` must name the pane `iman <name>`
   (that exact name, not a longer one that starts with it).
   None, more than one, or a Result that is empty or does not name that pane: set the CLOSE row Blocked with what was found and stop; do not
   close the pane.
4. Tell the pane to finish its current step, push its branch, and write one handoff
   line (branch, last commit, what is left).
5. Copy that handoff line into Result, then close the pane. Never /clear.
   Never close a lane that has no handoff line. If the pane does not give one, leave it
   open, set the CLOSE row Blocked with "no handoff line, pane left open" and stop; the
   OPEN row stays Doing.
6. Set the CLOSE row Done and the OPEN row from step 3 Done, each with the handoff line.

## Limits for every IMan lane

- At most 3 IMan lanes open at once.
- Pushes only to a new branch named `iman/<name>`, in the one repo the brief names, and
  only in the bettercallzaal or ZAODEVZ GitHub accounts. Never push to main, never
  force-push. PRs go through the normal grade, and merges stay with Zaal.
- No send, merge, post, signing, delete, money, onchain, key or secret, deploy, migration,
  environment, settings or permission change, and no new bot or autonomous loop. Each still
  needs Zaal's explicit typed go per item (Tier C).
- No message to IMan, from the lane or the coordinator, without Zaal's go. Report on
  the row only.
- A lane brief that asks for any of those, or names no repo: set the row Blocked with
  the reason, do not open it.
