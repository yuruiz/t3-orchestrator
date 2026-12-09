---
name: t3-memory
description: Build, search, and maintain shared project memory across sessions and Git worktrees. Use when recalling prior project decisions or pitfalls, recording durable findings with evidence, or consolidating notes into topic pages.
---

# Project memory

Shared project memory lives in `$ARTIFACT_ROOT/<artifact_project>/memory.sqlite3`, shared across all worktrees of the same project. Use the [local store CLI](references/local-store.md) with the project's `artifact_project`.

## Core principles

- **Memory is a verifiable cache, not ground truth.** Every entry carries `sources` pointing to primary evidence (T3 Threads, Git commits, PRs, artifacts, test reports). Check evidence and scope before applying an entry when stakes are high or code may have moved on.
- **Record only what crosses sessions.** Do not copy code structure, file listings, or docs already easy to read in the repo. Record durable rules, architectural decisions, non-obvious pitfalls, environment constraints, and verified conclusions that a future session would otherwise rediscover the hard way. Keep secrets and transient task status out of memory.
- **Encode recurring mistakes in the repo first.** When a pitfall repeats (≥2 times) and can be prevented structurally via architecture, types, lint/CI, or behavioral tests, prefer enforcing it directly in the repo over accumulating prose notes—and `retire` the corresponding memory entry once enforced.
- **Keep the top small, push detail downward.** Use four layers:
  1. **L1 Evidence** — external Threads, commits, PRs, and artifacts referenced via `sources`.
  2. **L2 Notes (`kind: "note"`)** — atomic online captures, one fact or lesson per entry, defaulting to `status: "candidate"`. Write low-friction notes as you go instead of editing shared pages mid-task.
  3. **L3 Knowledge Pages (`kind: "page"`)** — compressed topic maps synthesized from notes, verified against L1 evidence, and cross-linked via `links`. Provide a map, not copied docs.
  4. **L4 Top Index (`index`)** — a budget-controlled directory of `pinned` core rules and verified project `page` titles/IDs.

## Workflow

### 1. Recall: map first, then narrow
1. Start with `index` to see core pinned rules, verified topic pages, and store counts.
2. Browse with `topics` or `list` (compact metadata, no bodies) or run hybrid FTS5 `search` with `query` and optional filters (`kind`, `status`, `topic`, `tag`, `scope`).
3. Call `get` on relevant entries to read full bodies, `sources`, outgoing `linked_entries`, and incoming `backlinks`.

### 2. Record: low-friction online notes
When you uncover a durable rule, decision, or pitfall, write an atomic `note` with a clear `title`, `topic`, `body`, `sources`, and optional `tags`/`links`. Prefer one entry per fact with a stable `id` when retrying.

### 3. Dreaming: offline consolidation and hygiene
Run Dreaming at natural boundaries instead of interrupting active work:
- **Workflow / task closeout** — after finishing a substantial task or during workflow settlement, when evidence is fresh.
- **Health thresholds** — when `index` reports `truncated: true` or growing `counts.candidates` (e.g., >= 5), or when `audit` surfaces `topic_clusters`, `broken_links`, or `stale_entries`.
- **Major changes or explicit request** — after a large refactor, architecture decision, or deprecation, or whenever asked to consolidate memory.

Procedure:
1. Run `audit` to surface `pending_candidates`, `topic_clusters` (topics with >= 3 notes and no verified page), `broken_links`, `stale_entries`, `stale_verified_entries`, `unlinked_verified_notes`, `retired_without_reason`, and `index_budget` overflow.
2. Verify candidates against their L1 `sources` and current repo state.
3. Merge overlapping notes into verified L3 `page` entries (`note` with `kind: "page"` or `revise`), add cross-links (`links`) and `tags`, and keep `pinned` reserved for high-frequency project-wide rules.
4. Retire obsolete or absorbed entries with `revise` (`status: "retired"`, `pinned: false`, plus `retire_reason` and `superseded_by`), and repair any broken links pointing to retired IDs.
