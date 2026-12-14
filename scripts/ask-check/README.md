# ask-check: check every ask live before it reaches Zaal

ORD-2398, Zaal's yes on Mon Dec 14. Two errors that morning:
- zaal-dotfiles 1096 had failed its checks and was still ask 4 in ORD-2393.
- A hands-on ask went out for ORD-2388 after the work was done; only the VPS
  trust prompt was left.

The rule: whoever writes the morning brief asks, or the front of Waiting on
Zaal, re-reads each ask's source live just before it goes in.

## Step 1: run the script on the asks list

```
scripts/ask-check/ask-live-check --file asks.txt
```

The input is one ask per line. Each ask gets one word back:

| Word | Meaning | What the writer does |
|---|---|---|
| `PASS` | A PR that `zao-merge-ready` calls READY at its live head. It is open, not a draft, and every check at that head is green. | Keep the ask. Quote the head the line prints. |
| `DROP` | A PR that fails one of those: merged, closed, draft, not READY, or CI red, running or absent. | Take it out of the asks. Send it to whoever acts on the word it names (author, grader). |
| `ROW-CHECK` | An order (ORD-N) and no PR. | Read that row's Result now. If the work is done, report it as done. Ask only for what is still left, in the row's own words. |
| `MANUAL` | No PR and no order. | Check it at its source by hand before it goes in. |
| `UNKNOWN` | gh or `zao-merge-ready` could not be read. | Never a pass. Hold the ask until a read works. |

Exit codes: 0 every ask passes; 1 at least one does not; 2 the script could
not run, or an ask is UNKNOWN. It only reads, and it makes no model call.

## Step 2: names and onchain steps

The script cannot check these, so the writer does:

- **Titles exactly as written.** Quote an event, row or file title as Zaal or
  the row wrote it. Never expand or rename it by guess: "paper" is not
  "Paragraph". If you are unsure what a word means, ask about the word. Do not
  swap in your reading.
- **Sign or execute asks are copied from Zaal's prep.** Read his calendar
  entry and the order rows for that act. Copy the steps with their count and
  order: if his prep says 3 transactions, the ask says 3.

## Step 3: the laws page

Do not edit Zaal's laws page for this. A laws line is proposed to him for his
word.

## Tests

```
python3 scripts/ask-check/test_ask_live_check.py
```

No network: gh and `zao-merge-ready` are injected.

Red control: copy `ask-live-check` somewhere else, delete the two lines of the CI
gate in `check_pr` (`if ci != "green":` and its `return "DROP", ...`), then run
the same tests on the copy:

```
python3 scripts/ask-check/test_ask_live_check.py --against /path/to/the/copy
```

Four tests must fail: `test_red_ci_drops`, `test_running_ci_drops`,
`test_no_ci_drops` and `test_red_status_context_drops`. If they pass, the tests
do not prove the gate.
