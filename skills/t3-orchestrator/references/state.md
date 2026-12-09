# Thread state

The stable key is the Interactive T3 Thread ID plus its workflow generation. A resumed provider session in the same active Thread opens the same state. The first handoff after workflow closure starts a new generation. A new top-level Thread has a distinct key. The Interactive Agent can read an earlier ledger or archived summary using its original Thread ID.

Interactive owns `route` and reads `ledger` for progress. Orchestrator owns `ledger`. Workers deliver evidence through [messages](protocol.md) and keep the shared state under its owner.

The local state tool provides durable writes with an expected revision. T3 provides the execution receipts and source conversations. The route and ledger store active state, compact evidence, and delivery IDs. Keep bulky material in linked artifacts or T3 history because each local state slot has a 256 KiB limit. The Orchestrator curates durable project facts through `t3-memory`.

## Run the state CLI

Run `t3-orchestrator/scripts/state.py` with Python 3.8+ and SQLite from the standard library. Use the same local `ARTIFACT_ROOT` and `artifact_project` as the project's task artifacts and memory. The CLI stores workflow state in `$ARTIFACT_ROOT/<artifact_project>/state.sqlite3` alongside `memory.sqlite3`.

Send one JSON object on stdin with `artifact_project` and the operation fields. Reuse that name across the project's Threads and worktrees. Carry it in the Orchestrator's initial brief and scheduled wakes so resumed work opens the same database. The CLI returns one JSON object on stdout on success or a JSON `error` on stderr with exit status `1` for request and storage failures.

| `--tool` | Operations |
| --- | --- |
| `t3_workflow_state` | Read or update the [route and ledger](#apply-an-event). |
| `t3_workflow_inbox` | [Enqueue, list, or reject messages](inbox.md). |
| `t3_workflow_lifecycle` | [Register a workflow](#register-a-workflow) or [settle it](settlement.md#finalize-your-workflow). |

```sh
export ARTIFACT_ROOT="$HOME/artifact"
python3 /path/to/t3-orchestrator/scripts/state.py \
  --tool t3_workflow_state <<'JSON'
{"artifact_project":"my-project","action":"get","thread_id":"interactive-root-thread-id","slot":"route"}
JSON
```

## Register a workflow

After Interactive [confirms the project and worktree](interactive.md#confirm-project-and-worktree) for a new handoff, call `t3_workflow_lifecycle(action: "register")` with the `thread` object from `t3_thread_read`. The CLI takes the Thread and T3 Project IDs from that object. Registration returns the generation for state and messages. Reuse the active generation after a provider restart. Registering a reopened Thread while its previous claim is still pending releases that claim and keeps its existing state.

The first registration records the T3 Project in its state database. Further registrations in that directory must belong to that T3 Project. Use the same `artifact_project` for state calls, artifacts, and direct memory reads and writes.

The example below is the JSON request for `--tool t3_workflow_lifecycle`. Use the full `thread` object returned by `t3_thread_read` and the actual artifact name.

```json
{
  "action": "register",
  "artifact_project": "my-project",
  "thread": {
    "threadId": "interactive-root-thread-id",
    "projectId": "my-project-t3-id",
    "settled": false,
    "link": "t3-thread://interactive-root-thread-id"
  }
}
```

## Apply an event

1. Call `t3_workflow_state(action: "get", thread_id, slot)`. Keep the returned revision, generation, and value. Keep the inbox watermark for ledger writes. A new slot returns revision 0 and a null value for that generation.
2. Send one JSON object on stdin to `python3 <skill>/scripts/workflow.py`:

   ```json
   {
     "action": "apply",
     "slot": "ledger",
     "workflow_id": "interactive-thread-id",
     "generation": 1,
     "value": null,
     "events": [
       {
         "type": "receive",
         "data": {
           "source_thread_id": "interactive-thread-id",
           "message": {
             "version": 1,
             "kind": "request",
             "workflow_id": "interactive-thread-id",
             "generation": 1,
             "message_id": "request-1",
             "data": {
               "goal": "Implement the migration guard",
               "scope": "Local storage changes and checks",
               "allowed_actions": ["edit", "test"],
               "acceptance": {"storage_tests": "Storage tests pass"},
               "source": "interactive-thread-link#user-message"
             }
           }
         }
       }
     ]
   }
   ```

3. If `changed` is true, save the returned `value` with `t3_workflow_state(action: "put", thread_id, slot, generation, expected_revision, value)`. Writes require an active registered workflow and a valid version 1 state object matching the workflow, slot, and generation. For the ledger, pass `inbox_watermark` from the read and any `consumed_messages` from the [inbox](inbox.md). Reload on a revision or watermark conflict. Execute newly prepared external actions after the write succeeds. A single batch can accept a delivery and add its outgoing notice in the same revision.

For `queue` and `receive`, the message ID determines deduplication. Other events take a stable `id` at the event level. Reusing an ID with different content fails. Record a handled timer using the original schedule and attempt IDs. To check a single message use `{"action":"validate","message":{...}}`. For a read-only task summary send `{"action":"overview","value":{...}}` with the current ledger.

The helper uses the supplied T3 receipt and source data. The caller obtains these facts from T3. Legacy state with an unknown schema should be reconciled before any write. When the local state tool is unavailable, report the interruption of durable coordination and keep the T3 receipts for recovery.

## Interactive route

| Event | Data and effect |
| --- | --- |
| `queue` | A `message` of kind `request` or `control` and a stable `client_request_id`. Add `deadline` for a send that needs supervision. Use an ISO 8601 time with a timezone. Rejects answering a recorded `stop_loss` notice without a `user_reply` newer than `created_at`, and rejects `resume` while a task has an unanswered `stop_loss` notice. |
| `launch_prepared` | `message_id` of the queued `request` (or `control` when launching a replacement Orchestrator). Saves the launch intent using the queued ID before `delegate_task`. |
| `launch_receipt` | `client_request_id`, `child_thread_id`, `task_id`, `link`, and optional `run_id` from T3. Establishes the route and clears the initial queued send. |
| `sent` | `message_id`, `client_request_id`, and `receipt_id` from an acknowledged send. For supervised sends, use the T3 run ID as `receipt_id` and record `task_id_at_t3` when returned. |
| `outbox_aborted` | `message_id`, `client_request_id`, and `evidence` for a queued send abandoned before delivery (clear an unconfirmed `launch_prepared` with `launch_cleared` first). |
| `receive` | A `notice` message and `source_thread_id` from the current Orchestrator. Records the notice in `route.notices` and acknowledges its delivery. |
| `route_reminder_recorded`, `route_reminder_cleared`, `route_deadline_reached` | `message_id` and `schedule_id` for the matching supervised send (`route_reminder_cleared` also takes `evidence` and removes the active reminder). |
| `supervision_closed` | `message_id` and evidence of the completed Orchestrator run. Remove its reminder. |
| `launch_cleared` | `client_request_id` of the binding and `evidence` that the old launch or child is stopped or absent. Reconcile supervised runs first. |
| `prepare_settle` | The current Interactive `root_run_id` and `source` linking the explicit user request. Records permission for the bound Orchestrator to finalize during that run. |

## Orchestrator ledger

A task is `pending` until its dependencies are accepted and no active writer holds overlapping `write_paths` in the same workspace. A ready task moves through `dispatching`, `running`, `awaiting_acceptance`, then `accepted`. Failed and blocked attempts keep their evidence, and unhealthy upstreams (`failed`, `blocked`, `cancelled`) automatically propagate `blocked` (`upstream_blocked_by`) to pending dependents (reversing automatically if the upstream recovers or is replanned out). A task can reopen after a safe retry, accepted rework (including after cancelling a superseded attempt), or resolution of its blocker. Pause holds dispatch and acceptance. Cancellation records a terminal outcome when the prior attempt stops or returns.

| Event | Data and effect |
| --- | --- |
| `receive` | A [queued event](inbox.md) with the `message` and observed `source_thread_id`. Records a request or control from Interactive, or a result from its registered Worker. An obsolete result cannot advance the current attempt. |
| `plan_task` | `task_id` and `plan` matching assignment data. Register dependencies before tasks that use them. May also replan a `pending` or upstream-blocked task within its request. |
| `prepare_attempt` | The complete `assignment` envelope, unique `client_request_id`, effective `target`, and `deadline`. Records the dispatch intent before calling T3; rejects overlapping `write_paths` with active writers (`dispatching`, `running`, `awaiting_acceptance`) in the same effective workspace. |
| `dispatch_receipt` | Logical `task_id`, `attempt_id`, `client_request_id`, `task_id_at_t3`, `child_thread_id`, `link`, and optional actual `workspace` and `run_id`. |
| `reminder_recorded`, `reminder_cleared`, `deadline_reached` | Logical `task_id`, `attempt_id`, and matching `schedule_id` (`reminder_cleared` also takes `evidence` and removes the active reminder so settlement no longer requires replaying it). An obsolete reminder cannot affect the active attempt. |
| `close_attempt` | `task_id`, `attempt_id`, `outcome` of `failed` or `cancelled`, and terminal `evidence` from T3. |
| `reopen_task` | `task_id`, `evidence`, and `cause` of `retry`, `rework`, or `unblocked`. Rejected while the task has an active `stop_loss` hold. For failed or cancelled attempts, `retry` reuses the previous target and consumes the single automatic retry budget. `rework` may reopen `awaiting_acceptance` or non-cancelled-task `cancelled` attempts without consuming retry quota, up to 2 automatic rework rounds before requiring a `stop_loss` `needs_input` notice and a fresh user-backed `answer` (which clears the hold and resets the rework budget). A new attempt gets a new ID and dispatch request ID. |
| `resolve_amendment` | `task_id`, `control_id` of a pending `amend` control, and reassessment `evidence`. Clears that amendment pause once all pending amendments on the task are resolved (unless an explicit `pause` control is also active). |
| `cancel_blocked_task` | `task_id` and `evidence` for a task blocked by a terminally cancelled or retry-exhausted upstream dependency (`upstream_terminal: true`). Marks it `cancelled` and propagates downstream. |
| `register_review_group` | Candidate `task_id` and `attempt_id`, with the complete list `review_task_ids`. The gate belongs to that candidate attempt. |
| `accept_task` | `task_id`, `attempt_id`, and acceptance `evidence`. A registered group must have all reviews approved. For a single review without a registered group, use `review_task_id`. |
| `queue`, `sent`, `outbox_aborted` | Save an outgoing `notice` and stable `client_request_id`. A `needs_input` notice with `stop_loss: true` and `created_at` pauses its `task_id` (`awaiting_user_direction: true` in `overview`) until answered with a fresh `user_reply` (or cleared by `outbox_aborted` before delivery). Confirm delivery with `sent` using its `message_id`, request ID, and `receipt_id` (e.g. the completed Orchestrator turn `run_id` or `route.notices` match), or discard an undelivered notice with `outbox_aborted` and `evidence`. |

## Recover an uncertain dispatch

- On wake, reload state and handle prepared launches, prepared assignments, or unacknowledged sends before repeating external actions. Check the T3 receipt and the relevant parent or child history. For a lost result, read the matching child run using the saved IDs.
- In the same provider session, retry the same operation with the same `clientRequestId` where T3 can deduplicate it. Across sessions, use the known parent lineage, exact assignment or message marker, and matching T3 run. Adopt an existing receipt. If it remains unclear whether a writer is active, record the blocker and preserve the worktree.
- Keep `workflow_id`, `task_id`, and `attempt_id` in T3 briefs and receipts. A restored turn can infer which action remains using the persisted intent and the T3 record.
- After a failure or overdue event, use [recovery](recovery.md) for the cancellation and retry policy.
