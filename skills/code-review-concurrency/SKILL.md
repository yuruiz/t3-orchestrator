---
name: code-review-concurrency
description: Review large infrastructure-system changes for races, deadlocks, stale writes, cancellation leaks, unsafe publication, and broken transaction boundaries. Use for pull requests that change shared state, synchronization, asynchronous work, caching, persistence, or task scheduling.
disable-model-invocation: true
---

Trace each affected shared object through its actual state transitions and all participating readers and writers. For each transition, identify the acting thread or task, owner and borrowers, synchronization rule, visibility or linearization point, and failure or cancellation outcome. Check same-key, overlapping, and disjoint operations where affected.

Derive lock order and lock scope from real call paths. Check for inversions, unintended serialization, and locks spanning remote or unbounded I/O. Verify each supported backend's transaction isolation, version checks, and compare-and-swap semantics.

Apply these checks when the mechanism is present:

- **Async work and FFI.** Trace admission, completion, cancellation, and teardown, including channel closure, joins, and draining. Check completion before submission returns, rejected admission with or without a callback, duplicate completion, and cancellation racing shutdown or completion. Keep buffers, callback context, and owners live through the last possible access.
- **Lock-free and atomic paths.** Derive the happens-before and publication guarantees from actual memory ordering. Verify reclamation and account for ABA, generation reuse, and use-after-free.
- **Waiters and notifications.** Interleave condition checks, waiter registration or replacement, state publication, wakeup, and re-polling against the scheduler's actual guarantees.

Use [boundary evidence](../code-review/references/execution-evidence.md#boundary-evidence) for publication, protection release, and separately durable writes, and [resource evidence](../code-review/references/execution-evidence.md#resource-and-trigger-evidence) for fan-out or repeated notification work.

Return the relevant interleaving, conflicting operations, source locations, and actual enforcement, reachable consequence, or missing premise. Use the [shared review format](../code-review/SKILL.md#deliver-the-review) for actionable findings.
