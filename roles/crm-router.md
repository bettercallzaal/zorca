# Role: CRM router (shared step for every agent)

Source: Zaal, 21:27 and 21:28 Sat 12 Dec 2026, voice, Agent orders row ORD-2235.
Status: spec only. Nothing here is built, connected or signed up yet. Every
outward or new-source step below needs Zaal's go first.

## What it is

A shared step every agent runs whenever its work touches a person: a message,
a meeting, a PR, an order that names someone, or Zaal talking about someone.
It keeps one place, the Notion database "ZAO CRM - People", up to date, and it
connects people to each other.

## Where things live

- People: Notion "ZAO CRM - People" (Eden Creators workspace only).
- Interactions: a new Notion database under the CRM page (build step 1).
  Fields: Person (relation to People), Date, Channel, One-line note, Source link,
  Status (Proposed or Confirmed).
- Introductions: a view on Interactions and People, "who should meet whom, and why".
- Contact details (email, phone, handles that are private): the private vault
  file on the Mac, linked by Vault id. Never in Notion, never in a repo, never in
  a prompt to a free cloud model.

## The router step (per person touched)

1. Find the person in People by name or Vault id. Not found: create a People row
   with name and source link only. No contact details.
2. Add one Interactions row: what happened, where, a link. Status Confirmed when
   Zaal said it himself ("met X today"); Proposed when an agent inferred it.
3. If two people appear in the same work, link them (introductions view).
4. Simple private matching (is this the same person) runs on local Qwen. If local
   Qwen is not running, skip matching and write a Proposed row with the raw name.

## Nightly sweep (one agent, once a night)

Reads the day's orders, calendar attendee lists, Gmail metadata and Telegram
metadata, and writes Proposed rows for people not yet logged. Zaal confirms in
one tap. Each source (calendar, Gmail, Telegram) is connected only on Zaal's go
for that source.

## Role file hooks

Mac, Desktop, Hermes and Muse each point here from their own role file with one
line: "Whenever your work touches a person, run the CRM router step
(roles/crm-router.md)." The Mac and Desktop lines are in this PR. Hermes and
Muse role files live outside this repo; their lines go in by their owners.

## Parked CRM orders

64 crm orders have been parked since Nov 22 (Queue = CRM parked). A router lane
drains them after build step 1 exists, so they write to one place. Until then
they stay parked.

## Build order

1. Create the Interactions database and the Introductions view.
2. Voice capture: when Zaal tells Max chat "met X today", Max chat writes one
   Confirmed Interactions row using the person's Vault id.
3. Nightly Proposed rows from calendar, Gmail and Telegram (Zaal's go per source).
4. Router lane drains the parked crm orders.
