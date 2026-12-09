---
name: code-review-adversarial
description: Discover concrete failure paths in behavior-changing infrastructure diffs, including changes to publication, ownership, concurrency, recovery, compatibility, trust boundaries, and resource limits.
disable-model-invocation: true
---

Choose an invariant affected by the diff. Identify the authoritative state, permitted writers, and affected observers. Construct a legally reachable failure timeline at an actual execution boundary.

- Interrupt publication or protection release. Resume from durable state after a failure, restart, or leadership change.
- Replay duplicate or stale work after replacement or deletion. Retry when a remote operation succeeds but its response times out.
- Interleave competing readers, writers, or cleanup around locks, I/O, and state transitions.
- Check boundary, malformed, or legacy inputs, feature modes, and mixed-version peers.
- Check resource bounds under backlog or sustained events. Trace changed errors through retry and reporting boundaries.

For each relevant scenario, record the initial state, ordered actions, actual or source-derived consequence or enforcing defense, and missing premises. Inspect relevant guards and unchanged callers. Cite the boundary and enforcement locations, including when the defense holds, and identify material uninspected edges. State whether the scenario was executed.

Read the applicable boundary or resource sections of [execution evidence](../code-review/references/execution-evidence.md). Return candidates and counterevidence for [finding verification](../code-review/references/finding-verification.md). Apply that verification directly when this skill is used on its own.
