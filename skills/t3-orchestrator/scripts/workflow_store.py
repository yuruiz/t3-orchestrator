"""Transactional inbox and retirement of local orchestration state."""

import hashlib
import json
import time
from uuid import uuid4


SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_run (
    thread_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    project_id TEXT NOT NULL,
    thread_link TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('active', 'finalizing', 'closed')),
    claim_token TEXT,
    claim_until REAL,
    summary TEXT,
    PRIMARY KEY (thread_id, generation)
);
CREATE TABLE IF NOT EXISTS workflow_inbox (
    position INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    priority INTEGER NOT NULL,
    digest TEXT NOT NULL,
    event TEXT,
    rejection TEXT,
    UNIQUE (thread_id, generation, message_id)
);
CREATE INDEX IF NOT EXISTS inbox_pending
    ON workflow_inbox(thread_id, generation, priority DESC, position) WHERE event IS NOT NULL;
"""

ACTIVE_T3 = {"preparing", "queued", "starting", "running", "waiting"}
ACTIVE_ATTEMPTS = {"dispatching", "running"}


def string(value, field, limit, optional=False):
    if isinstance(value, str) and len(value) <= limit and (optional or value.strip()):
        return value.strip()
    raise ValueError(f"{field} must be a string up to {limit} characters")


def integer(value, field, minimum, maximum=2**63 - 1):
    if type(value) is int and minimum <= value <= maximum:
        return value
    raise ValueError(f"{field} must be an integer from {minimum} to {maximum}")


def object_value(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def id_list(args, field):
    values = args.get(field, [])
    if not isinstance(values, list):
        raise ValueError(f"{field} must be an array")
    return [string(value, field, 2048) for value in values]


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def latest(db, thread_id):
    return db.execute(
        "SELECT * FROM workflow_run WHERE thread_id = ? ORDER BY generation DESC LIMIT 1",
        (thread_id,),
    ).fetchone()


def match_run(run, args, phase=None):
    generation = integer(args.get("generation"), "generation", 1)
    if run is None or run["generation"] != generation:
        raise ValueError("Workflow generation is no longer current")
    if phase is not None and run["phase"] != phase:
        raise ValueError(f"Workflow is {run['phase']}")
    return run


def scope(run):
    return (run["thread_id"], run["generation"])


def run_status(run):
    return {key: run[key] for key in ("thread_id", "generation", "project_id", "thread_link", "phase")}


def watermark(db, run):
    return db.execute(
        "SELECT COALESCE(MAX(position), 0) FROM workflow_inbox WHERE thread_id = ? AND generation = ?",
        scope(run),
    ).fetchone()[0]


def pending(db, run, limit=None):
    return db.execute(
        """SELECT * FROM workflow_inbox
           WHERE thread_id = ? AND generation = ? AND event IS NOT NULL
           ORDER BY priority DESC, position LIMIT ?""",
        (*scope(run), limit if limit is not None else -1),
    )


def inbox_event(run, args):
    message = object_value(args.get("message"), "message")
    data = object_value(message.get("data"), "message.data")
    if type(message.get("version")) is not int or message["version"] != 1:
        raise ValueError("Unsupported message version")
    if (
        message.get("workflow_id") != run["thread_id"]
        or integer(message.get("generation"), "message.generation", 1) != run["generation"]
    ):
        raise ValueError("Message does not belong to this workflow generation")
    kind = message.get("kind")
    if kind not in ("request", "control", "result"):
        raise ValueError("Only requests, controls, and results enter the Orchestrator inbox")
    sender = string(args.get("source_thread_id"), "source_thread_id", 2048)
    if kind in ("request", "control") and sender != run["thread_id"]:
        raise ValueError("Request or control must come from Interactive")
    # Preserve the order of successive controls for the same task.
    priority = int(kind == "control" and data.get("action") in ("pause", "cancel", "resume", "amend"))
    event = {"type": "receive", "data": {"message": message, "source_thread_id": sender}}
    return event, priority


def workflow_inbox(db, args):
    thread_id = string(args.get("thread_id"), "thread_id", 160)
    action = args.get("action")
    if action not in ("enqueue", "list", "reject"):
        raise ValueError("Unknown inbox action")
    db.execute("BEGIN" if action == "list" else "BEGIN IMMEDIATE")
    run = match_run(latest(db, thread_id), args, "active")
    if action == "list":
        limit = integer(args.get("limit", 20), "limit", 1, 100)
        items = [
            {"position": row["position"], "message_id": row["message_id"], "event": json.loads(row["event"])}
            for row in pending(db, run, limit)
        ]
        return {"generation": run["generation"], "watermark": watermark(db, run), "items": items}
    if action == "reject":
        message_id = string(args.get("message_id"), "message_id", 2048)
        reason = string(args.get("reason"), "reason", 2000)
        row = next(pending(db, run, 1), None)
        if row is None or row["message_id"] != message_id:
            raise ValueError("Only the current head of the inbox can be rejected")
        db.execute(
            "UPDATE workflow_inbox SET event = NULL, rejection = ? WHERE position = ?",
            (reason, row["position"]),
        )
        return {"rejected": message_id}

    event, priority = inbox_event(run, args)
    message_id = string(event["data"]["message"].get("message_id"), "message_id", 2048)
    serialized = encode(event)
    if len(serialized.encode("utf-8")) > 256 * 1024:
        raise ValueError("Inbox message exceeds 256 KiB")
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    row = db.execute(
        "SELECT position, digest FROM workflow_inbox WHERE thread_id = ? AND generation = ? AND message_id = ?",
        (*scope(run), message_id),
    ).fetchone()
    if row is not None:
        if row["digest"] != digest:
            raise ValueError("Conflicting payload for a previously enqueued message ID")
        return {"position": row["position"], "reused": True}
    cursor = db.execute(
        """INSERT INTO workflow_inbox (thread_id, generation, message_id, priority, digest, event)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (*scope(run), message_id, priority, digest, serialized),
    )
    return {"position": cursor.lastrowid, "reused": False}


def scheduling_changes(previous, value):
    previous_tasks = (previous or {}).get("tasks", {})
    for task_id, task in value.get("tasks", {}).items():
        before = previous_tasks.get(task_id, {})
        phase = task.get("phase")
        if phase == "accepted" and before.get("phase") != "accepted":
            yield task_id
        if phase == "dispatching" and before.get("current_attempt_id") != task.get("current_attempt_id"):
            yield task_id


def consume(db, run, args, previous, value):
    expected = integer(args.get("inbox_watermark"), "inbox_watermark", 0)
    if expected != watermark(db, run):
        raise ValueError("Inbox changed: reload and process newly arrived messages")
    ids = id_list(args, "consumed_messages")
    head = list(pending(db, run, len(ids)))
    if ids != [row["message_id"] for row in head]:
        raise ValueError("Acknowledge the inbox head in processing order")
    processed = object_value(value.get("processed"), "ledger.processed")
    prior_events = (previous or {}).get("processed", {})
    received = {
        key for key, digest in processed.items()
        if key.startswith("receive:") and prior_events.get(key) != digest
    }
    if received != {"receive:" + name for name in ids}:
        raise ValueError("Record inbox events and acknowledge them together")
    for row in head:
        if processed.get("receive:" + row["message_id"]) != row["digest"]:
            raise ValueError("Ledger does not contain the processed inbox event")
    db.executemany(
        "UPDATE workflow_inbox SET event = NULL WHERE position = ?",
        [(row["position"],) for row in head],
    )
    affected = set(scheduling_changes(previous, value))
    if affected:
        requests = {value["tasks"][task_id]["plan"]["request_id"] for task_id in affected}
        for row in pending(db, run):
            msg = json.loads(row["event"])["data"]["message"]
            if row["priority"] and (
                msg.get("task_id") in affected
                or (msg.get("task_id") is None and msg["data"].get("request_id") in requests)
            ):
                raise ValueError("Apply pending controls for this task before dispatch or acceptance")


def read_slots(db, thread_id):
    return {
        row["slot"]: json.loads(row["data"])
        for row in db.execute("SELECT slot, data FROM workflow_state WHERE thread_id = ?", (thread_id,))
    }


def verify_thread(thread, settled):
    thread = object_value(thread, "T3 Thread snapshot")
    status = thread.get("status")
    if status is not None and not isinstance(status, str):
        raise ValueError("thread.status must be a string")
    background = thread.get("pendingBackgroundTasks")
    if background is not None and (
        not isinstance(background, list) or any(not isinstance(task, dict) for task in background)
    ):
        raise ValueError("thread.pendingBackgroundTasks must be an array of objects")
    relationship = thread.get("relationshipToParent")
    if relationship == "subagent" or (thread.get("parentThreadId") is not None and relationship != "fork"):
        raise ValueError("Lifecycle operations require the Interactive root Thread")
    if thread.get("settled") is not settled:
        raise ValueError("Refresh the T3 Thread settlement state")
    if settled and (
        thread.get("activeRunId") or status in ACTIVE_T3
        or background or thread.get("pendingRequestCount")
    ):
        raise ValueError("T3 Thread still has active or pending work")
    return thread


def verify_manual_settlement(thread, route, settle_run_id):
    root_run_id = string(settle_run_id, "settle_run_id", 2048)
    intent = route.get("manual_settle") or {}
    child_id = (route.get("binding") or {}).get("child_thread_id")
    if (
        thread.get("activeRunId") != root_run_id or intent.get("root_run_id") != root_run_id
        or not intent.get("source") or not child_id or intent.get("orchestrator_thread_id") != child_id
    ):
        raise ValueError("Manual finalization requires the current Interactive settle request and its Orchestrator")
    if thread.get("pendingRequestCount") or any(
        task.get("kind") != "subagent" or task.get("childThreadId") != child_id
        for task in thread.get("pendingBackgroundTasks") or []
    ):
        raise ValueError("Interactive Thread has other pending work")


def blockers(db, run, slots, args):
    for slot, value in slots.items():
        if (
            value.get("version") != 1 or value.get("slot") != slot
            or value.get("workflow_id") != run["thread_id"]
            or value.get("generation", 1) != run["generation"]
        ):
            yield "A stored state slot cannot be safely interpreted"
    route = slots.get("route", {})
    ledger = slots.get("ledger", {})
    route_notices = route.get("notices") or {}
    unacked_ledger_outbox = {
        msg_id: entry for msg_id, entry in (ledger.get("outbox") or {}).items()
        if msg_id not in route_notices
    }
    if route.get("outbox") or unacked_ledger_outbox:
        yield "Unacknowledged outgoing messages remain"
    if next(pending(db, run, 1), None) is not None:
        yield "Unprocessed incoming messages remain"
    if route.get("binding") and not route["binding"].get("child_thread_id"):
        yield "Orchestrator launch receipt is unresolved"
    stopped = set(id_list(args, "terminal_t3_ids"))
    cleared = set(id_list(args, "cleared_schedule_ids"))
    for watch in route.get("supervision", {}).values():
        if not (stopped & {watch.get("task_id_at_t3"), watch.get("run_id")}):
            yield "An Orchestrator run lacks terminal evidence"
        if watch.get("schedule_id") and watch["schedule_id"] not in cleared:
            yield "An Orchestrator reminder is still outstanding"
    for task in ledger.get("tasks", {}).values():
        for attempt in task.get("attempts", {}).values():
            if attempt.get("phase") in ACTIVE_ATTEMPTS:
                receipt = attempt.get("receipt", {})
                if not (stopped & {receipt.get("task_id_at_t3"), receipt.get("run_id")}):
                    yield "A Worker attempt is still active or lacks terminal evidence"
            if attempt.get("schedule_id") and attempt["schedule_id"] not in cleared:
                yield "A Worker reminder is still outstanding"


def summarize(run, slots, terminal_ids, manual):
    ledger = slots.get("ledger", {})
    route = slots.get("route", {})
    requests = [
        {"id": key, "goal": request["data"]["goal"], "source": request["data"]["source"]}
        for key, request in ledger.get("requests", {}).items()
    ]
    tasks = []
    for task_id, task in ledger.get("tasks", {}).items():
        attempt = task["attempts"].get(task["current_attempt_id"], {})
        result = attempt.get("result", {}).get("data", {})
        evidence = (
            task.get("acceptance", {}).get("evidence")
            or attempt.get("terminal_evidence")
            or task.get("cancel_evidence")
        )
        receipt = attempt.get("receipt", {})
        phase = task["phase"]
        if phase in ACTIVE_ATTEMPTS and terminal_ids & {receipt.get("task_id_at_t3"), receipt.get("run_id")}:
            phase = "ended_unverified"
        tasks.append({
            "id": task_id, "goal": task["plan"]["goal"], "phase": phase,
            "summary": result.get("summary"), "link": receipt.get("link"),
            "artifacts": result.get("artifacts", []), "evidence": evidence,
            "checks": result.get("checks", {}), "remaining": result.get("remaining", []),
            **({"upstream_blocked_by": task["upstream_blocked_by"]} if task.get("upstream_blocked_by") else {}),
        })
    return {
        "thread": run["thread_link"], "generation": run["generation"],
        "orchestrator_thread_id": (route.get("binding") or {}).get("child_thread_id"),
        "requests": requests, "tasks": tasks,
        **({"manual_settle": route["manual_settle"]} if manual else {}),
        "open_decisions": [
            message_id for message_id, value in ledger.get("decisions", {}).items()
            if value.get("answered_by") is None
        ],
    }


def lifecycle_run(db, thread_id, args, project_id):
    run = match_run(latest(db, thread_id), args)
    if project_id is not None and run["project_id"] != project_id:
        raise ValueError("Workflow belongs to another T3 Project")
    return run


def verify_claim(run, args):
    token = string(args.get("claim_token"), "claim_token", 160)
    if run["phase"] != "finalizing" or token != run["claim_token"]:
        raise ValueError("Finalization claim is stale")
    if args["action"] == "finish" and run["claim_until"] <= time.time():
        raise ValueError("Finalization claim expired")


def lifecycle(db, args, prepare_memory):
    action = args.get("action")
    if action not in ("register", "summary", "claim", "finish", "release"):
        raise ValueError("Unknown lifecycle action")

    settle_run_id = args.get("settle_run_id") if action in ("claim", "finish") else None
    thread = None
    project_id = None
    if action in ("register", "claim", "finish"):
        thread = verify_thread(args.get("thread"), action != "register" and settle_run_id is None)
        project_id = string(thread.get("projectId"), "thread.projectId", 160)
    thread_id = (
        string(thread.get("threadId"), "thread.threadId", 160) if action == "register"
        else string(args.get("thread_id"), "thread_id", 160)
    )
    if thread is not None and thread.get("threadId") != thread_id:
        raise ValueError("T3 Thread snapshot belongs to another workflow")

    if action == "summary":
        generation = integer(args.get("generation"), "generation", 1)
        row = db.execute(
            """SELECT summary FROM workflow_run
               WHERE thread_id = ? AND generation = ? AND phase = 'closed'""",
            (thread_id, generation),
        ).fetchone()
        return {"summary": json.loads(row["summary"]) if row else None}

    notes = args.get("notes", []) if action == "finish" else []
    save_note = None
    if notes:
        run = lifecycle_run(db, thread_id, args, project_id)
        if run["phase"] != "closed":
            if not isinstance(notes, list):
                raise ValueError("notes must be an array")
            verify_claim(run, args)
            if settle_run_id is not None:
                verify_manual_settlement(thread, read_slots(db, thread_id).get("route", {}), settle_run_id)
            # Attach and configure SQLite before BEGIN, then recheck the claim under the write lock.
            save_note = prepare_memory()

    db.execute("BEGIN IMMEDIATE")
    if action == "register":
        owner = db.execute("SELECT project_id FROM workflow_run LIMIT 1").fetchone()
        if owner is not None and owner["project_id"] != project_id:
            raise ValueError("The artifact state database belongs to another T3 Project")
        run = latest(db, thread_id)
        if run is None or run["phase"] == "closed":
            generation = run["generation"] + 1 if run else 1
            db.execute(
                """INSERT INTO workflow_run
                   (thread_id, generation, project_id, thread_link, phase)
                   VALUES (?, ?, ?, ?, 'active')""",
                (thread_id, generation, project_id, string(thread.get("link"), "thread.link", 4096)),
            )
        elif run["phase"] == "finalizing":
            db.execute(
                """UPDATE workflow_run SET phase = 'active', claim_token = NULL, claim_until = NULL
                   WHERE thread_id = ? AND generation = ?""", scope(run),
            )
        return run_status(latest(db, thread_id))

    run = lifecycle_run(db, thread_id, args, project_id)
    if action == "finish" and run["phase"] == "closed":
        return {"closed": True, "reused": True}
    if action == "claim" and run["phase"] == "closed":
        return {"claimed": False, "reason": "already closed"}
    slots = read_slots(db, thread_id) if action in ("claim", "finish") else None
    if settle_run_id is not None:
        verify_manual_settlement(thread, slots.get("route", {}), settle_run_id)
    if action == "claim":
        if run["phase"] == "finalizing" and run["claim_until"] > time.time():
            return {"claimed": False, "reason": "already claimed"}
        issues = list(dict.fromkeys(blockers(db, run, slots, args)))
        if issues:
            return {"claimed": False, "blockers": issues}
        token = uuid4().hex
        db.execute(
            """UPDATE workflow_run SET phase = 'finalizing', claim_token = ?, claim_until = ?
               WHERE thread_id = ? AND generation = ?""",
            (token, time.time() + 600, *scope(run)),
        )
        return {"claimed": True, "claim_token": token}

    verify_claim(run, args)
    if action == "release":
        db.execute(
            """UPDATE workflow_run SET phase = 'active', claim_token = NULL, claim_until = NULL
               WHERE thread_id = ? AND generation = ?""", scope(run),
        )
        return {"released": True}
    issues = list(dict.fromkeys(blockers(db, run, slots, args)))
    if issues:
        raise ValueError("Finalization still blocked: " + "; ".join(issues))
    if not isinstance(notes, list):
        raise ValueError("notes must be an array")
    saved = []
    for note in notes:
        note = object_value(note, "note")
        saved.append(save_note(note)["entry"]["id"])
    summary = {**summarize(run, slots, set(id_list(args, "terminal_t3_ids")), settle_run_id is not None),
               "memory_notes": saved}
    db.execute(
        """UPDATE workflow_run SET phase = 'closed', claim_token = NULL, claim_until = NULL, summary = ?
           WHERE thread_id = ? AND generation = ?""", (encode(summary), *scope(run)),
    )
    db.execute("DELETE FROM workflow_inbox WHERE thread_id = ? AND generation = ?", scope(run))
    db.execute("DELETE FROM workflow_state WHERE thread_id = ?", (thread_id,))
    return {"closed": True, "summary": summary}
