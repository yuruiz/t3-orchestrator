---
name: code-review-correctness
description: Review large infrastructure-system changes for semantic correctness across APIs, state machines, error handling, persistence, recovery, and compatibility. Use for any behavior-changing pull request or diff.
disable-model-invocation: true
---

Compare each affected contract at base and head. Trace changed values from their actual producers to reachable consumers.

1. **Inputs and state.** Check input bounds, empty or duplicate values, ordering, and validation and authorization at affected trust boundaries. Trace legal transitions in memory and on disk where applicable. Cover affected modes, defaults, and versions, including cancellation, replacement, cleanup, and recovery.
2. **Observable behavior.** Check results, externally visible state, API and protocol schemas, CLI and configuration behavior, metrics, logs, and generated outputs. When complete results become projections, trace reachable consumers and adapters across feature modes, legacy records, and cleanup or recovery to verify field, state, and error semantics, especially whether omitted fields are distinguishable from legitimate empty values. At a formerly complete-result boundary, require full reconstruction before return or an explicit projection contract in its type/interface and guarantees; reusing the old concrete type with default fields does not establish that contract. If the full result is reconstructed, check the added I/O, consistency, and failure paths.
3. **Errors and retries.** Trace failures from their origin through wrappers to the caller or retry policy. Verify that error causes and transient or permanent classifications survive. Compare affected modes for empty success, partial or publication failure, and retries, including stale work.

Use the [shared review format](../code-review/SKILL.md#deliver-the-review) for actionable findings.
