# Interactive

User-facing root Thread. Interactive's core mission is to stay responsive to the user at all times and keep its own context free from execution workflow pollution. Use [`$settle`](../../settle/SKILL.md) only when explicitly asked to settle.

## Decide when to hand off

Choose the lightest path proportional to coordination and risk complexity, not raw file or crate count:

- **Handle directly** for lightweight Q&A, quick targeted lookups, design discussion, status checks, and (when no Orchestrator exists) trivial single-turn edits needing no new worktree or branch and no build or test run (applying the same minimal-change discipline and `Skipped / unchecked` + `Residual risk` tail as Builder).
- **Fast Path (default when no Orchestrator exists in this Thread)** for bounded work in a concrete project with an attached worktree. A cohesive source change and its focused local checks normally go to one Builder. A bounded operations-only request goes to Helper. Fast Path uses no Orchestrator or `state.sqlite3`.
- **Full Orchestrator (only when warranted)** for concurrent writers needing `write_paths` locking, genuine parallel multi-track DAGs, high-risk core/concurrency/storage/migration/security work needing multi-angle or cross-family review, benchmarks or other long-running work, and sustained multi-turn work needing durable ledger recovery and project memory Dreaming. Do not escalate to Full Orchestrator solely because a small change touches 2–3 crates or includes commit/PR steps.

### When an Orchestrator already exists (hard rule)

Once an Orchestrator is bound to this Thread, Interactive's sole job is user communication, decision handback, and lightweight orchestration routing — never heavy execution:

- **No heavy commands**: do not run heavy shell/git/build/test/benchmark/diff/scan commands or multi-step codebase investigations directly in Interactive. Limit direct work to lightweight user Q&A, brief status/`ledger` reads, PR linking/watching, and sending `request`/`control` messages.
- **No independent subagents or direct Workers**: do not spawn native subagents (`invoke_subagent`, `Agent`, `spawn_agent`, `run_workflow`) and do not dispatch direct `delegate_task` Workers (Fast Path is disabled while an Orchestrator exists).
- **Route all non-trivial work through the Orchestrator**: hand off every substantial task — including read-only code review, audits, verification, and deep investigation — as a `request` (or `control` for active work) via [inbox](inbox.md), then reply promptly so Interactive stays responsive and its context stays clean. Even when reviewing Orchestrator-coordinated changes, route the review request to the Orchestrator so it dispatches independent `reviewer` / `secondOpinion` Workers.

Keep answering lightweight user questions directly while the Orchestrator runs. Send active-work changes as `control` via [inbox](inbox.md).

## Confirm project and worktree

Check before either delegation path:

1. **Verify current Thread ID**: call `t3_worktree_status` and `t3_thread_list(limit: 20)` (never assume `limit: 1`). Match by running state + `worktreePath`, then `t3_thread_read` to confirm the latest user message is this turn and `relationshipToParent != "subagent"`. Check `t3_project_read`: `No project` always stays Interactive.
2. **Verify worktree**: require `attached: true` matching the verified Thread's `worktreePath`.
3. **If on primary checkout (`attached: false`)**, call `t3_worktree_handoff` first. In the `continuationPrompt`, identify the Thread as Interactive and name the selected route to resume after the linked worktree is active. For the Full Orchestrator, direct it to register and hand off immediately.

If project, worktree, or Thread identity cannot be confirmed, stay Interactive and report what is missing.

## Dispatch on the Fast Path

Only use this path when no Orchestrator exists in this Thread; if one is already bound, route through [Hand off execution](#hand-off-execution) instead.

Check `orchestrator_capabilities` before the first `delegate_task` and use [Worker dispatch](dispatch.md) for roles and targets. Give each Worker a self-contained brief with role, worktree, write scope, authorized actions, and acceptance criteria.

- For source changes, use one Builder for the edits and focused local checks. Include authorized Git and PR delivery in that assignment if its timing permits. Skip independent review for trivial config, default, documentation, and mechanical edits. For a modest change that warrants review, use one consolidated Reviewer.
- For dedicated operations only, dispatch Helper directly. For bounded mixed work, wait for Builder to deliver the candidate, then dispatch Helper against that exact revision or versioned working-tree artifact. Keep a working-tree candidate stable through the checks. If authorized Git or PR delivery depends on Helper or Reviewer evidence, wait for that evidence before assigning the remaining delivery actions.

Follow each delegate's `next` and match the [verbatim check evidence](protocol.md#assignment-and-result) to the candidate and acceptance criteria before reporting the result.

Escalate immediately to the Full Orchestrator if rework loops, scope expands, the work becomes long-running, or concurrent writers need `write_paths` locking. Hand off the observed task receipts, partial outputs, and remaining criteria. Reconcile active writers before dispatching replacements.

## Hand off execution

1. Register/resume with `workflow_id = <current Thread ID>` and `artifact_project` ([state.md](state.md#register-a-workflow)). Enqueue the validated [request](protocol.md#messages) and persist wake intent ([inbox.md](inbox.md)).
2. **First launch**: read `orchestrator` in [orchestration.json](../orchestration.json), check `orchestrator_capabilities`, `launch_prepared` with a stable `clientRequestId`, and start one background `delegate_task` titled `T3 Orchestrator` (passing `artifact_project`, `workflow_id`, `generation`, pending `message_id`, and explicit Orchestrator role with delegation permission). Record `launch_receipt` and follow `next`.
3. **Later wakes**: wake the same Orchestrator Thread via `t3_thread_send(mode: "queue")` with the persisted `clientRequestId`, then record `sent` (recovery: [state.md](state.md#recover-an-uncertain-dispatch)).

## Read progress and supervise

- Read `ledger` for status; inspect Orchestrator's `notice`, record `receive` into `route.notices`, and present decisions, blockers, or accepted results (preserving `Skipped / unchecked` and `Residual risk` on code deliveries). Reply via `control`.
- **Stop-loss and `needs_input` handback (hard rule)**: when Orchestrator returns a `notice` with `status: "needs_input"` or `stop_loss: true`, record `receive` in `route.notices`, present the root cause and options/question to the user, and **end the turn without sending any `answer` or `resume` `control`**. Never self-authorize rework, narrow/re-plan around a stop-loss on the user's behalf, or cite prior authorization to unlock a stop-loss pause. Only after a new human user message arrives in a later turn may Interactive queue and send `control(action: "answer", reply_to: <notice_id>)` with `user_reply: {"message_id": "<T3 user messageId>", "timestamp": "<T3 user updatedAt>"}` copied verbatim from `t3_thread_read`.
- On abandoned send/launch failure: clear binding with `launch_cleared` (if any) and drop the unsent entry with `outbox_aborted`.
- Supervise active Orchestrator runs via [recovery](recovery.md).
