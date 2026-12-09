---
name: code-review-context
description: Establish the repository, lifecycle, and integration context required to review a large infrastructure-system change. Use before or alongside review of changes spanning services, runtimes, storage, protocols, metadata, background tasks, or generated interfaces.
disable-model-invocation: true
---

Build a bounded change-impact graph and invariant ledger before drawing conclusions. These can be concise working notes; no diagram or separate artifact is required.

1. Use the supplied base/head or local snapshot. When invoked directly, pin the intended base, merge base, and head or the local snapshot. Compare base and head to identify changed symbols, contracts, owning subsystems, authoritative state, and user/operator-visible behavior.
2. Follow changed symbols to actual callers and callees, including dispatch/registration, generated bindings, callbacks, and supported external consumers. Trace resource owners, borrowing/pinning, shared state, scheduler/runtime boundaries, I/O, and persistence/publication. Record source locations for the edges used in a conclusion.
3. Read relevant design/operational documents and cross-check source and tests. Record contradictions as unresolved contracts and investigate their affected paths; continue independent review rather than silently choosing a document or treating all review as blocked. Use targeted history when it can explain the discrepancy.
4. For each key invariant, record the required behavior and its contract source, legal preconditions, producer-to-consumer path, enforcing mechanism and source location, and observable failure. Also record the **assumed production workload/scale baseline** (call frequency, concurrency model, and data cardinality from source/config/docs, or explicitly marked inferred) so concurrency, performance, and simplicity judgments anchor to it. Mark assumptions and material uninspected edges. Identify the boundaries, resource claims, and test coverage that need evidence.
5. Follow creation, publication, reads, updates, replacement, cleanup, cancellation, restart, and mixed-version paths only where the changed contract reaches them. Stop an edge when its contract and enforcing mechanism are established; record genuinely uninspected consumers rather than claiming complete coverage.

Use the graph to select domain-specific review passes and share source facts with them. A file list or function summary is not an impact graph: the useful information is how a changed value, resource, or event reaches a consumer. Report a blind spot only when it prevents reliable review of a concrete changed contract, and keep that gap separate from confirmed defects.

Identify shared boundaries between assignments explicitly. A changed consumer can invalidate an unchanged producer's publication or protection-release order; neither side can be dismissed solely because its implementation is outside the changed lines.
