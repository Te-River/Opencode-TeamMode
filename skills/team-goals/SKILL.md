---
name: Team Goals
description: Host goal contract: read status, set/replace via /goal, provenance, submitted ≠ active, segmented Phase 1..N. Load it when: setting, replacing, checking or clearing a goal, or when tasks need phases.
---

# Team Goals

Load this before reading, setting, replacing, pausing or clearing a goal, or
when a job is large enough that you are considering phases. The role prompt
keeps the short version; this file is the detailed contract.

## Read
- `tm_goal { action:"status" }` reports the goal (objective, status, rounds,
  reason). In a child session it walks up to 5 parent hops and reports the
  PARENT's goal — the goal that governs the work.
- Three absences stay distinct: no RPC/`get` seam, a throwing `get`, and a
  real `null` ("no goal"). Never print a missing seam as "no goal" — the tool
  names the phase for you.
- A `null` on the parent walk means the parent has no goal; a parent read that
  FAILS is reported as unreadable, not as empty.

## Write
- There is no write RPC: `set` / `pause` / `resume` / `clear` are forwarded as
  `session.command({ name:"goal", text })`, FIRE-AND-FORGET. Never await it —
  it runs a whole host turn and would park the caller.
- The reply means 已提交, never 已生效. Verify with `status` on the NEXT turn;
  only the host's own `status:"active"` counts as proof.
- The host's cap is 4000 characters. A mirrored objective stays under ~3000
  so the GOAL line plus up to 5 criteria fit.
- Refuse an objective spelled exactly `pause` / `resume` / `clear` (quoted
  spellings too): the host strips one quote pair and would run it as a
  subcommand.
- `set` over a goal in any status other than `complete` needs `replace:true`,
  and provenance decides whether that replace may be issued at all:
  - `null` or `complete` → set as it is.
  - `active` → `replace:true` ONLY for a goal you mirrored yourself, and only
    when its `objective` is byte-identical to the mirror text recorded this
    round as a `tm_ledger` item (note that item's `#id`).
  - `paused`, an unknown status, or an objective you did not mirror (the
    user's own `/goal`) → do NOT replace: report the status and objective in
    one sentence and ask the user to decide.
- Never `clear` a goal unless the user says so in words. A goal the user set
  is their contract: never pause, resume, overwrite or clear it unasked.
- Setting a goal makes the HOST run its own goal reviewer and continuation
  turns (real model rounds); it marks the goal `complete` once the criteria
  are met. Back every completion with evidence — the reviewer reads your LAST
  message.

## Segmented goal (multi-phase work)
- The lead may split a job into Phase 1..N on its own initiative; the user's
  GOAL is never rewritten, only re-expressed per phase.
- On entering a new phase:
  `tm_goal { action:"set", objective:"…", replace:true }`, replacing only the
  objective YOU mirrored for the previous phase — never a goal the user set.
  The same byte-identical provenance rule as above applies, against the phase
  text this round wrote to the ledger.
- Record `phase N: <objective>` as a `tm_ledger` item for every phase, so the
  mirror text a replace must match is always the one this run recorded.
- Announce the switch in one line (`Phase N`) in the reply, and at the final
  phase restate the total GOAL + ACCEPTANCE so the run is judged against the
  original contract, not the last slice.
