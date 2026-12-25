---
type: draft
status: draft, not a rule until Zaal merges this PR and copies it to his laws page
component: Zaal modes (ORD-1937)
---

# Zaal modes (DRAFT, ORD-1937)

Status: draft only, and still a draft after merge. Nothing here is a rule until Zaal merges this PR and copies it to his laws page.

Source: Zaal's idea by voice, Max chat line at 05:32 Tue Dec 8 (Agent orders ORD-1937).
The idea is a short list of states. Each state decides which asks reach Zaal, how they reach him, and which machine does the work.

## The modes

Machine state and Zaal state are two separate parts. A mode is one of each, for example "away, Desktop only" plus "driving".

Machine state:

| # | Machine state | Who runs the work |
|---|---|---|
| M1 | At the computer, focused | Any machine. Computer actions can happen now when he is also in Z1. |
| M2 | At the computer, multitasking | Any machine. Batch the asks and serve them one at a time. |
| M3 | Away, Mac open | Mac and Desktop. Work that needs no computer action goes on; computer actions still wait for Z1. |
| M4 | Away, Mac closed (travelling) | Desktop only. Mac-only rows wait, marked so. |

Zaal state:

| # | Zaal state | Asks he can take | How Max chat and ZOE talk |
|---|---|---|---|
| Z1 | At the computer | Every tag | Links and full lines |
| Z2 | At the phone | `drive`, `voice` and `phone` asks | Short text, one ask at a time, default pre-picked |
| Z3 | On voice | `drive` and `voice` asks | Spoken, one ask, no links or hex |
| Z4 | Driving (no hands) | `drive` asks only | Spoken, short, never more than one at a time |

## Two kinds of tap

- Opening a link to read something is a `phone` step. He can do it at the phone (Z2).
- A computer action is a merge, a click that changes something (an approval, a setting, a button in a tool), signing, a key, or money. It is a `computer` step, Z1 only, even when the page could open on a phone.

Never in Z2, Z3 or Z4: computer actions.

A send or post is not a computer action for Zaal. In Z2 his message reply is the approval when it names the item (for example "send item 77"). A machine then does the send and logs his words. A reply that names no item approves nothing. If the approval itself needs a click in a tool, it is a computer action and waits for Z1.

## Tagging asks

Every Waiting on Zaal ask gets one tag: the most limited Zaal state that can answer it.

- `drive`: a Context, Quick pick or Deep-think pick (these three names are not defined in this repo, so treat them as unproven here) read aloud with a default, answered by "yes" or a letter, with nothing to read afterwards. Fits Z1 to Z4.
- `voice`: a voice pick that needs a follow-up read or a second step after the answer. Fits Z1 to Z3, never Z4.
- `phone`: needs reading a short text or opening a link. Fits Z1 and Z2.
- `computer`: needs a computer action (see above). Fits Z1 only.

How the tags relate to Quick answer (`roles/coordinator.md`, ORD-2177): a tag says which Zaal state can take an ask, and Quick answer is one way he replies to it, a one-tap select on his phone, so this draft treats that tap as a `phone` step and not a computer action, with Quick answer's hard limit unchanged.

When he is driving (Z4), Max chat serves only `drive` asks, oldest first, and stops when he says stop. The tag alone decides; an ask that needs follow-up reading is never tagged `drive`.

## Which machine

- M1 to M3: work goes to the machine that owns the row.
- M4: Mac rows stay on the Mac and are marked "waits on Mac". The Desktop takes only rows it can finish alone.

## Open picks for Zaal

1. Does the mode come from him saying it ("I'm driving"), from Max chat asking, or both? Default: both, he says it and Max chat confirms in one line.
2. Should the tag go on Waiting on Zaal lines as a word at the start (`[drive]`)? Default: yes. Never on a `READY |` or `HOLD` line: those stay exactly as they are and count as `computer`.
