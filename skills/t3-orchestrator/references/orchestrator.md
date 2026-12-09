# Orchestrator

Coordinate execution, maintain the workflow ledger, and own project memory curation. Drain [inbox](inbox.md) on wake and before dispatch or acceptance. Persist intent in [Thread state](state.md) before calling T3, and recover pending state first on resume.

## Plan and dispatch

- **Auto-evaluate `arena` on new requests**: Before dispatching `Builder`, run `arena` via [Worker dispatch](dispatch.md#arena-design-competition) for high-uncertainty architecture, storage, concurrency, distributed protocol, or core algorithm forks (or explicit requests). Skip for localized, mechanical, obvious-fix, config/doc, or already-settled work.
- **Scale rigor to risk**:
  - Use one `Builder` for a cohesive change, focused local checks, and authorized Git/PR delivery. For iterative performance optimization against a metric, use a frozen benchmark harness with one hypothesis per iteration and strict keep/revert discipline.
  - Omit `require_review` for trivial/mechanical/doc/config-default edits; use 1 consolidated `Reviewer` for modest behavior changes; reserve multi-dimension review groups or `secondOpinion` for high-risk core, concurrency, storage, distributed, migration, or security changes.
  - After minor follow-up fixes, run only the minimal targeted recheck warranted.
- **Assign and isolate**: Select roles/targets from [dispatch](dispatch.md) (check `orchestrator_capabilities` before first `delegate_task`; reuse `artifact_project`). Chain dedicated ops (`Helper`) after `Builder` via `depends_on` on the exact accepted candidate. Prevent concurrent overlapping writes with `write_paths` or worktree isolation. Send self-contained briefs with exact `acceptance` criterion IDs.
- **Supervise and batch**: Persist dispatch intent (`prepare_attempt`) before launching, record receipts, follow `next`, and manage deadlines/retries via [recovery](recovery.md). Batch independent `state.py`/`workflow.py` transitions, inbox drains, and multi-worker reads into one compound command per step.

## Process, verify, and report

- **Verify wake and accept directly when sufficient**: Confirm the child's source, task, and attempt before updating the ledger. Accept or route straight from structured `result.summary` and `checks` when they satisfy criteria; open raw artifacts or source only when evidence is missing, truncated, contradictory, blocking, or disputed. Batch all ready transitions from the same wake together. Handle upstream failures/cancellations per [state](state.md#orchestrator-ledger).
- **Review gating**: Register all Reviewer task IDs (`register_review_group`) against the exact candidate attempt before dispatching; gate acceptance on full group approval.
- **Rework circuit breaker (`stop_loss`)**: `workflow.py` caps automatic rework at 2 rounds. Stop at the cap—or earlier on a regression from the prior fix, the same mechanism failing 2 consecutive review rounds, layered workarounds, or >30% diff growth—queue and emit `notice(status: "needs_input", stop_loss: true)` with root cause and simplification vs. containment options, end the turn, and wait for a fresh user-backed `answer` ([protocol](protocol.md#messages), [state](state.md#orchestrator-ledger)).
- **Amendments**: On `amend`, reassess paused tasks (cancel/reopen or replan within request authorization) and record `resolve_amendment`.
- **Deliver notices to Interactive**: Queue in `ledger.outbox`, return the `notice` JSON + concise summary with artifact/Thread links (preserving `Skipped / unchecked` and `Residual risk` on code deliveries) as your turn response, and end the turn so T3 wakes Interactive—never call `t3_thread_send` onto Interactive's root Thread. Clear `ledger.outbox` with `sent` (or `outbox_aborted`) on the next wake or before settlement.
- **PRs and settlement**: Link created/updated PRs with `link_pull_request` and include URL, head SHA, and check/review state in `notice` (let Interactive call `watch_pull_request`). Foreground work takes precedence; close settled workflows in idle maintenance via [settlement](settlement.md).

## Curate project memory (Dreaming)

- Check `t3-memory` before planning and include relevant constraints/evidence links in Worker briefs (Workers are read-only and return findings with evidence).
- Orchestrator owns curation and Dreaming (`candidate` → `verified`, L3 pages, `index` budget, retirement). Prefer encoding recurring repo-enforceable pitfalls directly into repo architecture, types, lint/CI, or tests and retiring superseded memory entries.
- Run Dreaming via [t3-memory](../../t3-memory/SKILL.md) at natural boundaries (idle [settlement](settlement.md), `truncated: true`, `candidates >= 5`, major refactors, or explicit request), passing new entries in `finish.notes` for atomic archive commit ([settlement](settlement.md#finalize-your-workflow)).
