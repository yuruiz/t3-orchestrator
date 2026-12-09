# Agent handoff protocol

Send one JSON object in a T3 message or as the Worker’s final response. The T3 completion notification wakes the parent. Read the result from the matching child. If a preview is truncated, recover the full matching response from its Thread before validating it.

Every managed message has `version: 1`, `kind`, `message_id`, `workflow_id`, `generation`, and `data`. Use the Interactive Thread ID as `workflow_id` and the registered generation. Generate a new `message_id` for new content and reuse it for delivery retries. `assignment` and `result` also carry `task_id` and `attempt_id`. A logical task retains its ID across retries. Workers copy the workflow ID, generation, task ID, and attempt ID from their assignments.

Use the T3 receipt and sender metadata to associate the message with its real source. For the initial Orchestrator brief, use the verified parent lineage. A reference to a user message is an audit pointer. Use the user's actual instructions and existing tool permission rules to determine authorization.

## Messages

| Kind | Direction | Required data |
| --- | --- | --- |
| `request` | Interactive → Orchestrator | `goal`, `scope`, `allowed_actions`, `acceptance`, `source` pointing to the user's confirmed request |
| `assignment` | Orchestrator → Worker | `request_id`, `role`, `goal`, `workspace`, `write_paths`, `allowed_actions`, `inputs`, `depends_on`, `acceptance` |
| `result` | Worker → Orchestrator | `outcome`, `summary`, `artifacts`, `checks`, `remaining` |
| `notice` | Orchestrator → Interactive | `status`, `summary`, `references`. For `needs_input`, also include `question`. For a circuit-breaker stop, also set `stop_loss: true` and `created_at` (ISO 8601 with timezone). |
| `control` | Interactive → Orchestrator | `action`, `summary`, `source` pointing to the user's instruction. For `answer`, include the notice's `message_id` as `reply_to`; answering a `stop_loss` notice also requires `user_reply: {"message_id": "...", "timestamp": "..."}` from a human user message newer than `created_at`. |

`notice.status` is `needs_input`, `blocked`, `accepted`, or `cancelled`. Use `task_id` when a notice concerns a task. A `stop_loss: true` notice must use `status: "needs_input"` (with `question` and `created_at`), pauses its task in `awaiting_user_direction`, and can only be cleared by an `answer` control whose `user_reply.timestamp` is strictly later than `created_at` (never by `resume`). Orchestrator delivers notices by returning them in its turn response (after queueing in `ledger.outbox`), and Interactive records receipt in `route.notices`. `control.action` is `answer`, `amend`, `pause`, `resume`, or `cancel`. Pause, resume, and cancel take a `task_id`. Amend takes a `task_id` or the `request_id` in `data` and pauses its scope for reassessment; once the Orchestrator reassesses/replans within the existing request authorization, it clears the amendment pause with `resolve_amendment` (expanded `allowed_actions` still require a new `request`). A control records intent. Observe the T3 outcome before reporting an active attempt as stopped.

## Assignment and result

- `request_id` refers to the `request.message_id`. Use a role key from [dispatch](dispatch.md). Keep assignment actions within that request. Record an expanded authorization as a new request with its user source.
- `acceptance` is an object from short criterion ID to requirement text. `inputs` are evidence or artifact references. `depends_on` names logical tasks whose accepted output is required. `write_paths` declares the write scope. An empty list means read-only work.
- The optional `require_review: true` adds independent review to the acceptance gate. To review an artifact, assign a Reviewer with `review_of: {"task_id": "...", "artifact": {...}}`. The review can start when that candidate is delivered. Work that consumes the accepted output uses `depends_on`.
- `result.outcome` is `delivered`, `blocked`, or `failed`. Use arrays for `artifacts` and `remaining`. Attach partial outputs and describe the blocker if one remains. `checks` maps criterion IDs to `{"status": "passed|failed|skipped", "evidence": "..."}`, using one status per check. For each command run, include the actual command, exit code, and verbatim key summary lines or benchmark numbers in `checks.<criterion>.evidence`. For a preview, record the observed behavior. Link bulky raw logs in `artifacts`.
- Artifact objects have `kind` and `ref`. Kinds are `commit`, `file`, `artifact`, `url`, and `thread`. Use a full Git object ID for a commit. Link logs and reports or return their artifact IDs.
- A delivery requiring review identifies its candidate in `subject`, using one artifact from `artifacts`. Use an immutable commit or versioned artifact for the candidate. A Reviewer reports the assigned artifact in `subject` and uses `review_verdict: "approved"` or `"changes_required"`. An accepted review report can contain blocking findings. The candidate's gate requires an approved review of its own subject.

Example Builder result with a focused local unit-test criterion and a review gate:

```json
{
  "version": 1,
  "kind": "result",
  "message_id": "result-storage-2",
  "workflow_id": "interactive-thread-id",
  "generation": 1,
  "task_id": "storage",
  "attempt_id": "storage-2",
  "data": {
    "outcome": "delivered",
    "summary": "Implemented the migration guard.",
    "artifacts": [{"kind": "commit", "ref": "0123456789abcdef0123456789abcdef01234567"}],
    "subject": {"kind": "commit", "ref": "0123456789abcdef0123456789abcdef01234567"},
    "checks": {"migration_guard_tests": {"status": "passed", "evidence": "python3 -m unittest discover -s tests -p 'test_migration_guard.py' (exit 0)\nRan 4 tests in 0.031s\n\nOK"}},
    "remaining": []
  }
}
```

Validate messages with the skill's [workflow helper](../scripts/workflow.py). See [Thread state](state.md#apply-an-event) for the invocation. The parent checks evidence against the current version and assigned criteria before acceptance.
