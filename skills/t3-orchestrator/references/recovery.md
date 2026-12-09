# Delegated-task recovery

Interactive supervises its Orchestrator assignments and Fast Path Workers. The Orchestrator supervises Workers in managed workflows. Each parent handles its child's events and keeps unrelated assignments moving. The ledger and reminder procedures below apply to managed workflows.

## Dispatch and close

- Choose a deadline appropriate to the assignment. Use a soft deadline of about 25 minutes for routine `builder` and `researcher` attempts. Interactive tracks the originating message and its T3 run. Orchestrator tracks the logical task and attempt. Keep dispatch IDs, deadline, child Thread and task IDs, and worktree in [Thread state](state.md).
- After dispatch, use `schedule_task` with `schedule.type: "once"`, the deadline as `runAt`, and `bindToCurrentThread: true` on the supervising parent. Give the reminder a stable request ID and include `artifact_project` and the assignment and attempt IDs in its prompt. Save the returned schedule ID. If scheduling fails, record that the deadline check is unavailable and follow T3's native events.
- Follow the delegate's `next`. A wait tool's `timeoutMs` bounds that call. Complete the attempt from a T3 result or a confirmed outcome, delete its reminder in T3 via `delete_scheduled_task` (never pause or disable it with `schedule_task(enabled=false)`, which leaves dead one-shot entries behind), and record `reminder_cleared` (or `route_reminder_cleared` / `supervision_closed` on `route`) with evidence so closed attempts do not leave stale reminders for settlement. Recheck the active attempt before acting on any late timer or result. If the deadline arrives before its schedule receipt was recorded, recover and check the exact schedule ID first. If a prepared launch or queued send fails permanently and will not be retried, record `launch_cleared` (if applicable) and `outbox_aborted` to keep the outbox clean.

## Respond to the observed state

| State | Parent action |
| --- | --- |
| Waiting for input or approval | Send the specific question or approval link to Interactive. Use T3's approval flow. Pause work that needs the answer. |
| Explicit failure | Read the error and any partial deliverable. For a stopped Worker with understood effects, use `reopen_task(cause: "retry")` once for a transient failure, keeping the same role, provider, and model. Escalate if the target is unavailable or the retry fails. |
| Deadline reached | If the reminder still matches the active attempt, read the child's recent T3 activity once. Check for completion, live child work, pending input, and signs of progress. Apply the [soft-timeout scope split](#soft-timeout-scope-split) to routine Worker attempts. Let other healthy work continue and escalate ambiguous cases with the evidence. |
| Confirmed hang | Use `task_cancel` on the matching delegated task. If cancellation cannot be confirmed or the correct task ID is missing, report the blocker. Preserve the worktree and any outputs. Recover from checked evidence and retry once if safe. |

## Soft-timeout scope split

When a routine `builder` or `researcher` attempt exceeds about 25 minutes without a delivery, inspect recent activity even if the Worker is still streaming. Let it continue if it is clearly in focused local checks or wrap-up, or the brief explicitly grants a longer budget. Follow the input or approval path if it is waiting on the user.

Otherwise cancel the Worker with `task_cancel`. Confirm the task stopped before recording `close_attempt(outcome: "cancelled")` and preserve partial commits and artifacts. Reopen with `reopen_task(cause: "rework")`, then use `plan_task` to narrow the scope or split it into smaller slices before redispatching.

## Preserve work when retrying

- Recover any commit, partial edits, or external job receipt before starting a replacement. Hand the replacement the verified checkpoint and remaining acceptance criteria. When prior effects are uncertain, resolve them before re-executing.
- Use a new request ID for an actual replacement attempt. Reuse a request ID when recovering the receipt of the same dispatch. Keep at most one active writer for a given assignment and worktree.
- Cancel the affected Worker when only that Worker is hung. Interactive uses `task_cancel` on the Orchestrator only when the Orchestrator itself is confirmed stuck. This stops descendant work as well. Use the task ID for the current supervised run and preserve the ledger. Recover each descendant's partial results before resuming.
