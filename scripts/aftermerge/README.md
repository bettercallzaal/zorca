---
type: reference
status: first cut, run by hand, not scheduled
created: 2026-12-24
component: after-merge cards (ORD-2574, part B)
---

# After a merge: tell him to go look

Python standard library only, no model calls. It writes card files. It sends
nothing and has no timer.

## The block every PR needs

Copy `zaal-check.md` into the PR text before review, then check it:

```
python scripts/aftermerge/zaalcheck.py --pr 12 --repo owner/name
python scripts/aftermerge/zaalcheck.py --body-file body.md --repo owner/name
```

The lines that go into the card (Before, After, Exact spot, User test, Admin
test) take plain words only: no web address, quotes, apostrophes, backticks, `$`
or backslash. A PR with 100 or more changed files is treated as sensitive,
because the rest are not listed.

`Visible: no` needs only Visible, Sensitive and Order. A PR without a ready
block gets no card and is listed as not ready. Nothing blocks the merge itself.

## Running it

```
python scripts/aftermerge/aftermerge.py run              # merges of the last 24 hours
python scripts/aftermerge/aftermerge.py list
python scripts/aftermerge/aftermerge.py mark owner/name 12 not-right --words "his words"
```

State, cards and pictures go to `~/.zao/aftermerge/`. Only the public repos and
hosts in `sites.json` are read.

A server error (5xx) is looked at a second time, 30 seconds later, before the
card says broken. Broken is final: a site down for more than 30 seconds is not
looked at again. An answer of 401, 403 or 429 is not "broken": the page turned the
check away, so the row waits.

Only merges into the default branch count. A row not live 15 minutes after the
merge gets one "Still not live" card and is looked at again on later runs; after 3
days it is given up and never looked at again. To drop one sooner:
`aftermerge.py mark owner/name 12 dismiss`.

Known limits:

- Run it at least once a day, or pass `--hours`: older merges are not seen.
- A redirect from an approved site is followed, and the headless browser does not
  check where it ended.
- A before picture can be old: it is the last picture this script took of the page.
- Sensitive names written as one lower-case word (`loginform.tsx`) are not caught.

A site counts as live when its Production build for the merge commit succeeded
(or there is no record after 5 minutes), the page loads on an approved host, and
the proof text is in the page's HTML. A site that serves `/version.json` with its
commit also proves the commit; without it the card says "commit not proven".
If the text is not in the raw HTML, the installed headless browser loads the
page and looks again, so text added by scripts counts too.

Pictures use a headless browser that is already installed (Playwright's headless
shell, Edge or Chrome), 390 wide, top of the page only. A before picture exists
only if the script saw the page before the new version was live, either while
waiting or on an earlier card for the same page.

## Handing a card to ZOE

Each card has a `.json` next to it: `qid`, `text`, `options`. ZOE's existing
question script takes exactly those, from a machine that is allowed to use it.
Read them from the file. Do not paste the text into a command:

```
card=~/.zao/aftermerge/cards/<name>.json
zao-ask "$(jq -r .qid "$card")" "$(jq -r .text "$card")" "Like it" "Not right"
```

`zao-ask-check <qid>` reads the tap back. That path sends text and number
buttons only: no pictures. Real picture cards with two named buttons need the
later ZOE PR.

## Tests

```
python -m unittest discover -s scripts/aftermerge
```
