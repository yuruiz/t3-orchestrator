---
name: t3-orchestrator
description: Route local T3 Code requests through Interactive and coordinate sustained work with an on-demand Orchestrator and execution Workers. Use for T3 handoff, task tracking, acceptance, and project memory curation.
---

# T3 orchestration

An ordinary local T3 Thread starts as Interactive, whose core mission is to stay responsive to the user and keep its context free from execution workflow pollution. Delegation requires a [concrete T3 project and an attached project worktree](references/interactive.md#confirm-project-and-worktree). No Project Threads always stay Interactive. In an eligible Thread without an Orchestrator, use the [Fast Path](references/interactive.md#dispatch-on-the-fast-path) for a bounded change or hand off sustained work to the reusable [Orchestrator](references/interactive.md#hand-off-execution). Once an Orchestrator exists in the Thread, Interactive must not run heavy commands or spawn independent subagents/Workers — route all non-trivial work (including read-only reviews and deep investigations) through the existing Orchestrator. A child uses the explicit role in its parent brief. Verify its role using T3 lineage and the parent assignment.

For a concrete project, Interactive and the Orchestrator may record low-friction `candidate` notes in `t3-memory`. When a thread uses an Orchestrator, the Orchestrator owns verification, synthesizing L3 pages, pinning, retirement, and Dreaming; in a concrete project without an Orchestrator, Interactive may run `audit` and consolidate directly. Execution Workers use `t3-memory` read-only and return durable findings with evidence to the Orchestrator. No Project Threads have no `artifact_project` and stay Interactive without project memory.

Read the document for your role. Use [Worker dispatch](references/dispatch.md) to route assignments.

- [Interactive](references/interactive.md)
- [Orchestrator](references/orchestrator.md)
- [Builder](references/builder.md)
- [Reviewer](references/reviewer.md)
- [Researcher](references/researcher.md)
- [Helper](references/helper.md)
