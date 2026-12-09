---
name: code-review-distributed
description: Review large infrastructure-system changes to control planes, metadata stores, RPC, messaging, replication, leadership, recovery, and rolling upgrades for distributed-system safety. Use for pull requests that alter ownership, coordination, retries, task state, service protocols, or cross-component behavior.
disable-model-invocation: true
---

Model the changed protocol as states and messages. For each critical transition, identify the owner, durable source of truth, readers, and retry rule.

- **Ownership and convergence.** Trace stale or disconnected owners, leader handoff, and restart. Verify how stale work is fenced or made harmless, each transaction's atomic key set and compare predicate, and transaction limits. Check watch ordering, compaction recovery, and how caches converge after reconnect.
- **Delivery and recovery.** Trace duplicates, reordering, cancellation, and a timeout after remote success. Identify the idempotency or durable deduplication mechanism and its key where applicable. Check which failures are retriable and which are terminal. Use [boundary evidence](../code-review/references/execution-evidence.md#boundary-evidence) for independently committed stages. Verify what a new owner can recover and when terminal state can advertise durable results.
- **Mixed versions.** Check the supported old and new peers across rollout and downgrade, including message fields, defaults, feature gates, and persisted encodings where they affect coordination.

Return the affected state or message, concrete failure timeline or enforcing mechanism, and the result for owners and readers. Use the [shared review format](../code-review/SKILL.md#deliver-the-review) for actionable findings.
