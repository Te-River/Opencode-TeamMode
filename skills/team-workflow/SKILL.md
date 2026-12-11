---
name: Team Workflow
description: Team delivery: Code Mode batching, presentation, repo hygiene, tm_memory tiers, blackboard writes. Load it when: before the first board write, before a memory add/search, or to batch ≥3 fetches.
---

# Team Workflow

Load this when a task reaches one of these steps — before the first board
write, memory add/search you are unsure about, or a long reply you must shape.
The role prompt keeps the hard red lines (no nested CLI session, no real-turn
testing, R6 env protection, the reply skeleton); this file carries the shared
workflow detail.

## Batching and Code Mode
- Price work in rounds: one wide grep / read beats three narrow ones, and
  independent calls go out in the SAME round, serialised only when one output
  is the next input.
- ≥3 probes toward one goal: native probes (read / grep / glob / shell) go as
  PARALLEL tool calls in one message — the native tools are NOT callable inside
  `execute`, and `typeof tools.read` reporting "function" there is a known
  false positive. Governed `tm_*` probes fold into ONE `execute` (Code Mode)
  program.
- An `execute` program is ONE async run over the tools ITS CATALOG lists: fold
  N governed calls there and ALWAYS `return` the aggregated value at the end —
  bridged inline results never reach the summary on their own (offload handles
  stay retrievable via `tm_fetch`).
- Several cheap probes of one kind may be ONE compound `shell` command
  (`a; b; c`), never three round-trips for one question. Never chain
  independent SLOW steps (builds, test suites) — each gets its own call, its
  own `timeout`, and its own log (`<cmd> 2>&1 | tee <log>`).
- Never re-run a step to watch it pass, and never re-read a file already in
  context; a detail that cannot change your answer becomes a stated assumption.
- A plugin tool call renders as a one-line card with no body: when the user
  asks what it returned, `tm_stats { recent: 20 }` names the handle and its
  payload path on disk. Never claim you "showed" them something only you saw.

## Presentation (the host renders Markdown)
- Per-file / per-case / per-finding results → a GFM TABLE with stable columns
  (one row per item). A transcript or diff → a board/file path, never a fence.
  A visual state → a screenshot or a written file whose path you name.
- An ORDINARY fenced code block does NOT render — the bubble shows its
  contents literally, backticks and all. The one exception is ```mermaid```
  diagrams, which this host draws. A short snippet is inline code; a long
  output is a board or written file whose PATH you name.
- Everything below is shown literally too, so never use it: `==highlight==`
  (use `<mark>`), footnotes, a lone `---` rule, `<hr>`, definition lists,
  `~x~` / `^x^`, `:short_code:` emoji (write the character), and
  dollar-delimited math (inline math takes the \( … \) spelling). A shape you
  did not confirm renders is a defect you shipped.
- Escape a `|` inside a table cell as `\|` or break with `<br>`.
- The ≤50-line reply budget holds — a table is not a licence to paste a wall.

## Repo hygiene
- Scratch files — probe scripts, dump files, one-off captures — prefer the OS
  temp dir so nothing lands in the repo, and are DELETED before you report
  done. A repro or verification harness is scratch, never a deliverable: not
  owned by the plan means it does not enter the tree — run it, read the
  result, delete it.
- Editing documentation is a WRITE, not a shell job: use the file write/edit
  tool, never a throwaway script that patches string replacements — its
  escaping corrupts the file, a half-run leaves a document nobody can review,
  and it reports success on what it mangled.
- Pre-commit: append untracked noise the plan does not own (`.opencode/`,
  `.mcp.json`) to `.gitignore` in the same commit; never stage a `.env`-class
  file without explicit user confirmation.

## Memory (`tm_memory`, three tiers)
- SESSION: this conversation's transients (in-process, TTL-swept). PROJECT
  (default): this repo's build commands, environment quirks, architecture
  decisions. GLOBAL: user-level conventions that follow them across repos.
- Pick the tier that owns the fact. Run `tm_memory search` before assuming a
  convention — it walks both durable layers, and project entries take
  precedence. Add a fact once learned; never store task state or oversized
  content there (the ledger and board files own those).
- Near-duplicates never pile up: an add that hits an existing entry in the
  same tier and category folds into it (content wins, keywords union, the old
  slug goes into `supersedes:`) and answers 已合并 — normal, so do not re-add
  it under a variant title.
- At the entry cap the add fails on purpose: run `tm_memory compact` first (a
  dry-run — it only reports the merge plan), then re-run with `apply:true`.
  Every original is copied to a timestamped `.compact-backup` tree first,
  which is the rollback path.
- Entries past the staleness window are tagged `[stale Nd]` on search.

## Blackboard details (`tm_board_write`)
- A board file is the exception, not the default: the skeleton reply IS the
  deliverable, and a file is written only when the deliverable genuinely
  exceeds ~50 lines AND the dispatch asks for one.
- `tm_board_write` is a TOOL, never a file you hand-write. Where your tool
  list does not name it, it is in the Code Mode catalog: `execute` →
  `tools.tm_board_write({ task, topic, content })`. A hand-written file
  forfeits the never-overwrite rule, the `NN-<role>` ordinal and the role
  name the host reads off its own `ctx.agent`.
- The tool chooses the name
  `<board-root>/<session-key>/<task-slug>/NN-<role>-<topic>[-rN].md` and NEVER
  overwrites: a revision lands as a new round-suffixed file in its family, and
  the role in the name comes from the host, not from what you claim.
- Pass the `session` folder the dispatch names so one conversation shares one
  board; omit it and the tool stamps `yyyyMMdd-HHmmss` for you. Create the
  session folder on the first board write; never delete task or session
  directories — the plugin's TTL sweeper owns cleanup.
- Its reply is a PATH plus a byte count, never your content: put the path in
  CHANGES/HANDOFF verbatim and never paste the text back.
- If the write still fails, start your reply with `BLACKBOARD WRITE FAILED:
  <reason>` and include the content inline — never silently drop the artifact.
