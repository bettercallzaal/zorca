---
type: draft
status: draft, not a rule until Zaal merges
created: 2026-12-14
component: Zaal modes (ORD-1937)
---

# Zaal modes (DRAFT, ORD-1937)

Status: draft only. Nothing here is a rule until Zaal merges it and it is copied to his laws page.

Source: Zaal's idea by voice, Max chat line at 05:32 Tue Dec 8 (Agent orders ORD-1937).
The idea is a short list of states. Each state decides which asks reach Zaal, how they reach him, and which machine does the work.

## The modes

Machine state and Zaal state are two separate parts. A mode is one of each, for example "away, Desktop only" plus "driving".

Machine state:

| # | Machine state | Who runs the work |
|---|---|---|
| M1 | At the computer, focused | Any machine. Merges and clicks can happen now. |
| M2 | At the computer, multitasking | Any machine. Batch the asks and serve them one at a time. |
| M3 | Away, Mac open | Mac and Desktop. Nothing waits on a click. |
| M4 | Away, Mac closed (travelling) | Desktop only. Mac-only rows wait, marked so. |

Zaal state:

| # | Zaal state | Asks he can take | How Max chat and ZOE talk |
|---|---|---|---|
| Z1 | At the computer | All, including merges, clicks, signing, sends | Links and full lines |
| Z2 | At the phone | Context, Quick pick, Deep-think pick, a yes on a named send or post | Short text, one ask at a time, default pre-picked |
| Z3 | On voice | Context, Quick pick, Deep-think pick, read aloud with a default so "yes" settles it | Spoken, one ask, no links or hex |
| Z4 | Driving (no hands) | Same as Z3, but only asks that need no follow-up reading | Spoken, short, never more than one at a time |

Never in Z3 or Z4: merges, clicks, signing, sends, money, keys. Those wait for Z1. A send or post can be done in Z2 only when his message names the item.

## Tagging asks

Every Waiting on Zaal ask gets one tag, the lowest Zaal state that can answer it:

- `voice`: a Context, Quick pick or Deep-think pick that he can answer by saying yes or picking a letter. It fits Z1 to Z4.
- `phone`: needs reading a short text or tapping one link. It fits Z1 and Z2.
- `computer`: a merge, click, signing, key, setting or money step. It fits Z1 only.

When he is driving, Max chat serves only `voice` asks, oldest first, and stops when he says stop.

## Which machine

- M1 to M3: work goes to the machine that owns the row.
- M4: Mac rows stay on the Mac and are marked "waits on Mac". The Desktop takes only rows it can finish alone.

## Open picks for Zaal

1. Does the mode come from him saying it ("I'm driving"), from Max chat asking, or both? Default: both, he says it and Max chat confirms in one line.
2. Should the tag go on Waiting on Zaal lines as a word at the start (`[voice]`)? Default: yes.
