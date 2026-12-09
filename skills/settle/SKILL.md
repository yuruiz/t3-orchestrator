---
name: settle
description: Settle the current T3 Code Thread on explicit user invocation. Ask its Orchestrator to archive the workflow and remove its future maintenance wakes first.
disable-model-invocation: true
---

# Settle the current T3 Thread

Run as Interactive in the current root Thread. Resolve and verify the current Thread ID using the [project and worktree confirmation procedure](../t3-orchestrator/references/interactive.md#confirm-project-and-worktree) (match `t3_worktree_status` and confirm the live user `$settle` message via `t3_thread_read`; do not blindly assume `t3_thread_list(limit: 1)` is the current Thread). Use the live Interactive run ID and the source user message. Load the [manual settlement procedure](../t3-orchestrator/references/settlement.md#manual-settlement).

1. For a concrete project, read the local route and workflow generation using the project's `artifact_project`. If the Thread has no managed workflow, proceed to the T3 settle step after checking for pending work. For a closed generation, read the archive and resolve any remaining wakes using the archived Orchestrator ID. For an open generation, record the settle request and send it to the existing Orchestrator.
2. Read the result of that Orchestrator run. Require the matching archive and confirmation that its maintenance wakes are gone. Report any work or missing evidence that prevents settlement.
3. Recheck the current root for queued requests and background work. Call `t3_thread_organize(action: "settle")` without a Thread ID. End the turn so T3 can apply settlement. If T3 reports that settlement is deferred until turn end, tell the user it will be applied at turn end.
