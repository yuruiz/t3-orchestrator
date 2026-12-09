# Execution evidence for behavior reviews

Attach applicable evidence to the key behaviors from [code-review-context](../../code-review-context/SKILL.md), including affected unchanged consumers. Use [finding verification](finding-verification.md) to validate candidate defects.

## Boundary evidence

For each changed or newly observed publication, protection-release, durable-write, or completion boundary:

- Record durable and in-memory state immediately before and after the boundary, including partial per-item progress.
- Place a legal competing reader, writer, cleanup, replacement, or retry immediately before and after the boundary; check whether it shares the claimed lock, transaction, generation check, or ownership protocol.
- For separately durable steps, trace interruption between steps, restart from persisted state, and replay after intervening updates; distinguish per-target publication from enclosing task completion.
- Verify any claimed protection flag's full lifecycle (who sets, clears, or bypasses it, and what must already be visible on release). A task-level duplicate guard does not automatically protect targets published before completion, and cached cleanup or deferred actions can outlive the state that justified them.

## Resource and trigger evidence

For changed scanning, batching, queuing, or background scheduling, model both per-invocation cost and invocation frequency from source-derived cardinalities:

- Track what is visited, materialized/copied, and retained across scan, selection, and execution, noting what work occurs before batch, admission, or concurrency caps take effect (e.g., copying all `N` payloads before selecting `B`).
- Trace normal work, empty/ineligible results, failure/retry, and sustained notifications. Check notification producers and wait loops: coalescing bounds pending signals but not necessarily scan frequency, and empty scans can bypass pacing timers.
- Compare base vs head under a legal workload to establish the scaling delta; exact bytes or latency require measurement.

## Test evidence

Map each claimed test to its initial state, real production entrypoint, pause/fault point, competing action or replay, and observable assertions:

- Verify setup and mocks do not pre-establish or bypass the transition under test or miss the failure window—for example, a fixture initialized with an already-completed task, a static protected-state fixture that never exercises release, asserting output batch length while missing pre-selection materialization, or a single-wakeup test that cannot bound sustained empty scans.
- Distinguish tests read, tests executed at the reviewed revision, source proofs, and proposed regressions; passing adjacent tests does not close an unexercised window.

## Reconcile and conclude

Join specialist evidence at shared state and lifecycle boundaries: confirm producers satisfy consumer prerequisites before visibility or protection release and across replay/recovery, and record unresolved cross-pass ownership rather than treating separate clean passes as proof.

Classify each key invariant:

- **Supported:** Concrete path and enforcement checked (including applicable boundary/resource evidence); disclose source reasoning vs executed verification. Rejecting one attack does not make the whole invariant Supported.
- **Confirmed defect:** Reachable violation surviving finding verification, with trigger, consequence, and baseline attribution.
- **Unresolved:** Name the missing edge, interleaving, workload fact, or execution evidence and what would settle it; resolve feasible material gaps before concluding, otherwise report their impact.
