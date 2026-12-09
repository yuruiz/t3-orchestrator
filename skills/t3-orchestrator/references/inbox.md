# Orchestrator inbox

T3 delivers wakeups. The [state CLI](state.md) persists incoming messages in SQLite so one T3 turn can handle a batch. The Orchestrator owns the ledger and acknowledges intake. Interactive can append its requests and controls while another turn is running.

## Produce a message

- **Interactive** [confirms the project and worktree](interactive.md#confirm-project-and-worktree) before saving the pending wake in its route. Enqueue the validated `request` or `control` with `t3_workflow_inbox(action: "enqueue", thread_id, generation, message, source_thread_id)`. Then launch or wake the Orchestrator using the saved request ID. On retry, re-enqueue the original message before retrying the wake. It keeps the same message ID and position. A successful T3 receipt clears the pending wake.
- **Orchestrator** reads a completed Worker result from the matching T3 child and validates it. Enqueue it with the observed child Thread as `source_thread_id`. A T3 completion wake without a usable result leaves the corresponding attempt available for [recovery](recovery.md).

## Consume a message

1. Read the ledger and list the pending rows with `t3_workflow_inbox(action: "list", thread_id, generation)`. List order puts pause, resume, cancel and amendment controls first, and preserves insertion order within each priority. Take the head or a valid prefix of the batch. The list watermark must match the ledger read's `inbox_watermark`; reload if it changed.
2. Apply each returned `event` using the [workflow helper](state.md#apply-an-event). Save the new ledger with the read revision, generation, inbox watermark, and the applied row IDs in `consumed_messages`. This commits each state transition with its acknowledgement and releases the message body. Keep results scoped to their task and attempt. An obsolete attempt cannot deliver for a later one.
3. Use `reject` with the head row's `message_id` and a verified reason for a permanently invalid row. Resolve missing T3 receipts first. Report a blocker when a pending row cannot yet be interpreted. Review results or task effects already persisted in the ledger separately from any now-pending controls.
4. Before accepting work or preparing a new dispatch, apply pending controls for the affected task. An inbox arrival during a ledger update forces a fresh read. A later control may require cancelling work already dispatched through T3.

For a group of reviewers, persist the full gate with `register_review_group` before launching its members. For example, A's Reviewer 1, B's Researcher, and A's Reviewer 2 can return in that order. B advances with its own evidence. A waits for the approved results of both registered Reviewer tasks on its current artifact.
