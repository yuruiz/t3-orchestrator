"""Validate T3 messages and compute revision-safe route and ledger updates."""

import copy
import hashlib
import json
import posixpath
import sys

from protocol import assignment_data, choice, parse_iso_timestamp, record, text, validate


ACTIVE_ATTEMPT = {"dispatching", "running"}
WRITER_BUSY = {"dispatching", "running", "awaiting_acceptance"}
UPSTREAM_UNHEALTHY = {"failed", "blocked", "cancelled"}
TERMINAL_TASK = {"accepted", "cancelled"}
DEFAULT_REWORK_LIMIT = 2


def new_state(slot, workflow_id):
    common = {
        "version": 1, "slot": slot, "workflow_id": workflow_id, "processed": {}, "outbox": {},
        "send_requests": {},
    }
    if slot == "route":
        return {**common, "binding": None, "notices": {}, "supervision": {}}
    return {**common, "requests": {}, "tasks": {}, "controls": {}, "decisions": {}}


def known(entries, key, label):
    if key not in entries:
        raise ValueError(f"Unknown {label}: {key}")
    return entries[key]


def fingerprint(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def deadline(data):
    value, _ = parse_iso_timestamp(data, "deadline")
    return value


def rework_count(task):
    if "rework_count" in task:
        return task["rework_count"]
    return max(0, len(task.get("attempts", {})) - 1 - task.get("retry_count", 0))


def verify_stop_loss_user_reply(state, data, stop_loss_created_at):
    user_reply = data.get("user_reply")
    if not isinstance(user_reply, dict):
        raise ValueError("Answering a stop-loss notice requires user_reply with message_id and timestamp")
    msg_id = text(user_reply, "message_id")
    reply_ts, reply_dt = parse_iso_timestamp(user_reply, "timestamp")
    _, notice_dt = parse_iso_timestamp({"created_at": stop_loss_created_at}, "created_at")
    seen = state.setdefault("seen_user_replies", {})
    if msg_id in seen and seen[msg_id] != reply_ts:
        raise ValueError("Conflicting timestamp for user_reply message_id")
    if reply_dt <= notice_dt:
        raise ValueError("Stop-loss answer requires a user message newer than the stop-loss notice")
    seen[msg_id] = reply_ts
    return {"message_id": msg_id, "timestamp": reply_ts}


def queue(state, data):
    message = validate(data.get("message"), state["workflow_id"], state.get("generation"))
    allowed = {"request", "control"} if state["slot"] == "route" else {"notice"}
    choice(message, "kind", allowed)
    message_id = message["message_id"]
    request_id = text(data, "client_request_id")
    if request_id in state["send_requests"]:
        raise ValueError("Send request ID is already used by another message")
    if state["slot"] == "route" and message["kind"] == "control":
        control_data = message["data"]
        action = control_data["action"]
        if action == "answer":
            notice = state["notices"].get(control_data["reply_to"])
            if notice is not None and notice["data"].get("stop_loss"):
                verify_stop_loss_user_reply(state, control_data, notice["data"]["created_at"])
                state.setdefault("answered_stop_loss", {})[control_data["reply_to"]] = message_id
        elif action == "resume":
            answered = state.get("answered_stop_loss", {})
            for notice_id, notice in state["notices"].items():
                if (
                    notice["data"].get("stop_loss")
                    and notice.get("task_id") == message.get("task_id")
                    and notice_id not in answered
                ):
                    raise ValueError(
                        "Task is paused by a stop-loss circuit breaker; "
                        "answer the stop-loss notice with a fresh user_reply instead of resume"
                    )
    entry = {"message": message, "client_request_id": request_id}
    if state["slot"] == "route" and "deadline" in data:
        entry["deadline"] = deadline(data)
    if message["kind"] == "notice" and message["data"]["status"] == "needs_input":
        decision = {"task_id": message.get("task_id"), "answered_by": None}
        if message["data"].get("stop_loss"):
            created_at = message["data"]["created_at"]
            decision["stop_loss"] = True
            decision["created_at"] = created_at
            if "task_id" in message:
                task = known(state["tasks"], message["task_id"], "task")
                if task["phase"] in TERMINAL_TASK:
                    raise ValueError("Cannot open a stop-loss pause on a terminal task")
                task["paused"] = True
                task["stop_loss"] = {"notice_id": message_id, "created_at": created_at}
        state["decisions"][message_id] = decision
    state["outbox"][message_id] = entry
    state["send_requests"][request_id] = message_id


def supervise_send(state, message_id, entry, receipt):
    if "deadline" in entry:
        state["supervision"][message_id] = {"deadline": entry["deadline"], **receipt}


def sent(state, data):
    message_id = text(data, "message_id")
    entry = known(state["outbox"], message_id, "pending message")
    if text(data, "client_request_id") != entry["client_request_id"]:
        raise ValueError("Send receipt belongs to another request")
    receipt_id = text(data, "receipt_id")
    if state["slot"] == "route" and "deadline" in entry:
        binding = record(state["binding"], "Orchestrator binding")
        receipt = {
            "child_thread_id": text(binding, "child_thread_id"), "run_id": receipt_id,
            "link": binding["link"],
        }
        if "task_id_at_t3" in data:
            receipt["task_id_at_t3"] = text(data, "task_id_at_t3")
        supervise_send(state, message_id, entry, receipt)
    del state["outbox"][message_id]


def outbox_aborted(state, data):
    message_id = text(data, "message_id")
    entry = known(state["outbox"], message_id, "pending message")
    if text(data, "client_request_id") != entry["client_request_id"]:
        raise ValueError("Abort request belongs to another send")
    text(data, "evidence")
    if state["slot"] == "route":
        binding = state.get("binding")
        if (
            binding is not None
            and "child_thread_id" not in binding
            and binding.get("initial_message_id") == message_id
        ):
            raise ValueError("Clear the prepared launch before aborting its initial request")
        answered = state.get("answered_stop_loss")
        if answered:
            for notice_id, answer_id in list(answered.items()):
                if answer_id == message_id:
                    del answered[notice_id]
    else:
        decision = state["decisions"].get(message_id)
        if decision is not None and decision.get("answered_by") is None:
            if decision.get("stop_loss") and decision.get("task_id") in state["tasks"]:
                task = state["tasks"][decision["task_id"]]
                if (task.get("stop_loss") or {}).get("notice_id") == message_id:
                    task.pop("stop_loss", None)
                    if not task.get("explicitly_paused") and not task.get("pending_amendments"):
                        task["paused"] = False
            del state["decisions"][message_id]
    del state["outbox"][message_id]


def launch_prepared(state, data):
    if state["binding"] is not None:
        raise ValueError("A launch or binding already exists")
    message_id = text(data, "message_id")
    entry = known(state["outbox"], message_id, "initial message")
    choice(entry["message"], "kind", {"request", "control"})
    state["binding"] = {
        "client_request_id": entry["client_request_id"], "initial_message_id": message_id,
    }


def launch_receipt(state, data):
    binding = record(state["binding"], "prepared launch")
    if text(data, "client_request_id") != binding["client_request_id"]:
        raise ValueError("Launch receipt belongs to another request")
    receipt = {key: text(data, key) for key in ("child_thread_id", "task_id", "link")}
    if "child_thread_id" in binding:
        if any(binding[key] != value for key, value in receipt.items()):
            raise ValueError("Conflicting Orchestrator receipt")
        return
    initial_message_id = binding["initial_message_id"]
    entry = known(state["outbox"], initial_message_id, "pending launch message")
    binding.update(receipt)
    state["outbox"].pop(initial_message_id)
    supervision = {
        "child_thread_id": receipt["child_thread_id"], "task_id_at_t3": receipt["task_id"],
        "link": receipt["link"],
    }
    if "run_id" in data:
        supervision["run_id"] = text(data, "run_id")
    supervise_send(state, initial_message_id, entry, supervision)


def launch_cleared(state, data):
    binding = record(state["binding"], "launch or binding")
    if text(data, "client_request_id") != binding["client_request_id"]:
        raise ValueError("Cannot clear a different Orchestrator binding")
    text(data, "evidence")
    if state["supervision"]:
        raise ValueError("Reconcile supervised Orchestrator runs before clearing the binding")
    state["binding"] = None


def prepare_settle(state, data):
    binding = record(state["binding"], "Orchestrator binding")
    state["manual_settle"] = {
        "root_run_id": text(data, "root_run_id"),
        "source": text(data, "source"),
        "orchestrator_thread_id": text(binding, "child_thread_id"),
    }


def route_reminder_recorded(state, data):
    watch = known(state["supervision"], text(data, "message_id"), "supervised send")
    schedule_id = text(data, "schedule_id")
    if watch.get("schedule_id", schedule_id) != schedule_id:
        raise ValueError("This send already has a different reminder")
    watch["schedule_id"] = schedule_id


def route_reminder_cleared(state, data):
    watch = known(state["supervision"], text(data, "message_id"), "supervised send")
    schedule_id = text(data, "schedule_id")
    if watch.get("schedule_id") != schedule_id:
        raise ValueError("Reminder does not match this supervised send")
    watch["reminder_cleared"] = {"schedule_id": schedule_id, "evidence": text(data, "evidence")}
    del watch["schedule_id"]


def route_deadline_reached(state, data):
    watch = state["supervision"].get(text(data, "message_id"))
    if watch is not None and text(data, "schedule_id") == watch.get("schedule_id"):
        watch["deadline_reached"] = True


def supervision_closed(state, data):
    message_id = text(data, "message_id")
    known(state["supervision"], message_id, "supervised send")
    text(data, "evidence")
    del state["supervision"][message_id]


def normalize_workspace(workspace):
    return posixpath.normpath(workspace.strip())


def normalize_write_path(workspace, raw_path):
    ws = normalize_workspace(workspace)
    path = posixpath.normpath(raw_path.strip())
    if path == ws:
        return "."
    if ws != "/" and path.startswith(ws + "/"):
        return path[len(ws) + 1:] or "."
    if ws == "/" and path.startswith("/"):
        return path[1:] or "."
    return path


def paths_overlap(first, second):
    if first == "." or second == "." or first == second:
        return True
    return first.startswith(second + "/") or second.startswith(first + "/")


def effective_workspace(task):
    attempt = current_attempt(task)
    if attempt is not None and "receipt" in attempt and "workspace" in attempt["receipt"]:
        return normalize_workspace(attempt["receipt"]["workspace"])
    return normalize_workspace(task["plan"]["workspace"])


def write_conflicts(state, task):
    plan = task["plan"]
    if not plan["write_paths"]:
        return []
    ws = normalize_workspace(plan["workspace"])
    my_paths = [normalize_write_path(ws, path) for path in plan["write_paths"]]
    conflicts = []
    for other_id, other in state["tasks"].items():
        if other is task or other["phase"] not in WRITER_BUSY:
            continue
        other_paths_raw = other["plan"]["write_paths"]
        if not other_paths_raw:
            continue
        other_ws = effective_workspace(other)
        if other_ws != ws:
            continue
        other_paths = [normalize_write_path(other_ws, path) for path in other_paths_raw]
        if any(paths_overlap(a, b) for a in my_paths for b in other_paths):
            conflicts.append(other_id)
    conflicts.sort()
    return conflicts


def is_task_terminally_blocked(task):
    if task["phase"] == "cancelled" and task.get("cancel_requested"):
        return True
    if task["phase"] == "failed" and task.get("retry_count", 0) >= 1:
        return True
    return False


def has_terminal_upstream(state, task):
    pending = list(task.get("upstream_blocked_by", []))
    visited = set()
    while pending:
        dep_id = pending.pop()
        if dep_id in visited:
            continue
        visited.add(dep_id)
        dep = state["tasks"].get(dep_id)
        if dep is None:
            continue
        if is_task_terminally_blocked(dep):
            return True
        pending.extend(dep.get("upstream_blocked_by", []))
    return False


def sync_upstream_blocks(state):
    tasks = state["tasks"]
    changed = True
    while changed:
        changed = False
        for task in tasks.values():
            if task.get("cancel_requested"):
                continue
            phase = task["phase"]
            if phase not in {"pending", "blocked"}:
                continue
            if phase == "blocked" and not task.get("upstream_blocked_by"):
                continue
            bad = [
                dep for dep in task["plan"]["depends_on"]
                if tasks[dep]["phase"] in UPSTREAM_UNHEALTHY
            ]
            review = task["plan"].get("review_of")
            if review is not None:
                subject_id = review["task_id"]
                if tasks[subject_id]["phase"] in UPSTREAM_UNHEALTHY and subject_id not in bad:
                    bad.append(subject_id)
            if bad:
                if task["phase"] != "blocked" or task.get("upstream_blocked_by") != bad:
                    task["phase"] = "blocked"
                    task["upstream_blocked_by"] = bad
                    changed = True
            else:
                if task["phase"] != "pending" or "upstream_blocked_by" in task:
                    task["phase"] = "pending"
                    task.pop("upstream_blocked_by", None)
                    changed = True


def plan_task(state, data):
    task_id = text(data, "task_id")
    plan = assignment_data(data.get("plan"))
    request = known(state["requests"], plan["request_id"], "request")
    if not set(plan["allowed_actions"]).issubset(request["data"]["allowed_actions"]):
        raise ValueError("Task actions exceed the accepted request")
    current = state["tasks"].get(task_id)
    if current is not None:
        replannable = current["phase"] == "pending" or (
            current["phase"] == "blocked" and bool(current.get("upstream_blocked_by"))
        )
        if not replannable or current["plan"]["request_id"] != plan["request_id"]:
            raise ValueError("Only a pending or upstream-blocked task can be replanned within its request")
    pending = list(plan["depends_on"])
    visited = set()
    while pending:
        dependency = pending.pop()
        if dependency == task_id:
            raise ValueError("Task dependencies contain a cycle")
        if dependency not in visited:
            visited.add(dependency)
            pending.extend(known(state["tasks"], dependency, "dependency")["plan"]["depends_on"])
    if "review_of" in plan:
        review = plan["review_of"]
        if review["task_id"] == task_id:
            raise ValueError("A task cannot review its own output")
        known(state["tasks"], review["task_id"], "review subject task")
    if current is None:
        current = {"phase": "pending", "paused": False, "cancel_requested": False,
                   "attempts": {}, "current_attempt_id": None, "retry_count": 0, "rework_count": 0}
        state["tasks"][task_id] = current
    current["plan"] = plan
    sync_upstream_blocks(state)


def current_attempt(task):
    return task["attempts"].get(task["current_attempt_id"])


def current_subject(task):
    attempt = current_attempt(task)
    if attempt is not None and attempt["phase"] == "delivered":
        return attempt["result"]["data"].get("subject")
    return None


def has_review_subject(state, review):
    subject = state["tasks"][review["task_id"]]
    return (
        subject["phase"] in {"awaiting_acceptance", "accepted"}
        and review["artifact"] == current_subject(subject)
    )


def can_dispatch(state, task):
    if task["phase"] != "pending" or task["paused"] or task["cancel_requested"]:
        return False
    plan = task["plan"]
    if any(state["tasks"][dep]["phase"] != "accepted" for dep in plan["depends_on"]):
        return False
    review = plan.get("review_of")
    if review is not None and not has_review_subject(state, review):
        return False
    return not write_conflicts(state, task)


def prepare_attempt(state, data):
    message = validate(data.get("assignment"), state["workflow_id"], state.get("generation"))
    choice(message, "kind", {"assignment"})
    task = known(state["tasks"], message["task_id"], "task")
    conflicts = write_conflicts(state, task)
    if conflicts:
        raise ValueError("Task write_paths conflict with active writer(s): " + ", ".join(conflicts))
    if not can_dispatch(state, task):
        raise ValueError("Task is not ready to dispatch")
    if message["data"] != task["plan"]:
        raise ValueError("Assignment differs from the persisted plan")
    attempt_id = message["attempt_id"]
    if attempt_id in task["attempts"]:
        raise ValueError("Attempt ID already exists")
    request_id = text(data, "client_request_id")
    if any(
        attempt["client_request_id"] == request_id
        for other in state["tasks"].values() for attempt in other["attempts"].values()
    ):
        raise ValueError("A new attempt requires a new dispatch request ID")
    target = record(data.get("target"), "target")
    text(target, "providerInstanceId")
    text(target, "model")
    record(target.get("options"), "target.options")
    if "retry_target" in task and task["retry_target"] != target:
        raise ValueError("Automatic retry must use the previous dispatch target")
    task["attempts"][attempt_id] = {
        "phase": "dispatching",
        "assignment_message_id": message["message_id"],
        "client_request_id": request_id,
        "deadline": deadline(data),
        "target": target,
    }
    task["current_attempt_id"] = attempt_id
    task["phase"] = "dispatching"
    task.pop("retry_target", None)


def locate_attempt(state, data):
    task = known(state["tasks"], text(data, "task_id"), "task")
    attempt_id = text(data, "attempt_id")
    return task, known(task["attempts"], attempt_id, "attempt"), attempt_id


def dispatch_receipt(state, data):
    task, attempt, attempt_id = locate_attempt(state, data)
    if text(data, "client_request_id") != attempt["client_request_id"]:
        raise ValueError("Dispatch receipt belongs to another request")
    receipt = {key: text(data, key) for key in ("task_id_at_t3", "child_thread_id", "link")}
    for key in ("run_id", "workspace"):
        if key in data:
            receipt[key] = text(data, key)
    if "receipt" in attempt:
        if any(
            key in attempt["receipt"] and attempt["receipt"][key] != value
            for key, value in receipt.items()
        ):
            raise ValueError("Conflicting Worker dispatch receipt")
        attempt["receipt"].update(receipt)
        return
    if attempt_id != task["current_attempt_id"] or attempt["phase"] != "dispatching":
        raise ValueError("Dispatch receipt has no active intent")
    attempt["receipt"] = receipt
    attempt["phase"] = task["phase"] = "running"


def reminder_recorded(state, data):
    _, attempt, _ = locate_attempt(state, data)
    if attempt["phase"] not in ACTIVE_ATTEMPT:
        raise ValueError("Reminder belongs to an inactive attempt")
    schedule_id = text(data, "schedule_id")
    if attempt.get("schedule_id", schedule_id) != schedule_id:
        raise ValueError("Attempt already has a different reminder")
    attempt["schedule_id"] = schedule_id


def reminder_cleared(state, data):
    _, attempt, _ = locate_attempt(state, data)
    schedule_id = text(data, "schedule_id")
    if attempt.get("schedule_id") != schedule_id:
        raise ValueError("Reminder does not match this attempt")
    attempt["reminder_cleared"] = {"schedule_id": schedule_id, "evidence": text(data, "evidence")}
    del attempt["schedule_id"]


def deadline_reached(state, data):
    task, attempt, attempt_id = locate_attempt(state, data)
    if (
        attempt_id == task["current_attempt_id"]
        and attempt["phase"] in ACTIVE_ATTEMPT
        and text(data, "schedule_id") == attempt.get("schedule_id")
    ):
        attempt["deadline_reached"] = True


def result_received(state, message, source_thread_id):
    task, attempt, attempt_id = locate_attempt(state, message)
    receipt = record(attempt.get("receipt"), "Worker dispatch receipt")
    if receipt["child_thread_id"] != source_thread_id:
        raise ValueError("Result came from a different child Thread")
    if attempt_id != task["current_attempt_id"] or attempt["phase"] != "running":
        attempt.setdefault("late_results", []).append(message["message_id"])
        return
    result = message["data"]
    review = task["plan"].get("review_of")
    if result["outcome"] == "delivered":
        if review:
            if result.get("subject") != review["artifact"]:
                raise ValueError("Reviewer evaluated a different artifact")
            choice(result, "review_verdict", {"approved", "changes_required"})
        elif task["plan"].get("require_review") and result.get("subject") not in result["artifacts"]:
            raise ValueError("Delivery must identify its review subject among its artifacts")
    attempt["result"] = message
    outcome = result["outcome"]
    attempt["phase"] = outcome
    if task["cancel_requested"]:
        task["phase"] = "cancelled"
    else:
        task["phase"] = "awaiting_acceptance" if outcome == "delivered" else outcome
    sync_upstream_blocks(state)


def control_received(state, message):
    data = message["data"]
    action = data["action"]
    if action == "answer":
        decision = known(state["decisions"], data["reply_to"], "pending decision")
        if decision["answered_by"] is not None or decision["task_id"] != message.get("task_id"):
            raise ValueError("Answer does not match an open decision for this task")
        if decision.get("stop_loss"):
            decision["user_reply"] = verify_stop_loss_user_reply(state, data, decision["created_at"])
        decision["answered_by"] = message["message_id"]
        if decision.get("stop_loss") and decision["task_id"] is not None:
            task = known(state["tasks"], decision["task_id"], "task")
            if (task.get("stop_loss") or {}).get("notice_id") == data["reply_to"]:
                task.pop("stop_loss", None)
                task["rework_count"] = 0
                if not task.get("explicitly_paused") and not task.get("pending_amendments"):
                    task["paused"] = False
    tasks = []
    if "task_id" in message:
        tasks = [known(state["tasks"], message["task_id"], "task")]
    elif action == "amend" and "request_id" in data:
        known(state["requests"], data["request_id"], "request")
        tasks = [task for task in state["tasks"].values() if task["plan"]["request_id"] == data["request_id"]]
    for task in tasks:
        if task["phase"] not in TERMINAL_TASK:
            if action == "pause":
                task["paused"] = True
                task["explicitly_paused"] = True
            elif action == "amend":
                task["paused"] = True
                amendments = task.setdefault("pending_amendments", [])
                if message["message_id"] not in amendments:
                    amendments.append(message["message_id"])
            elif action == "cancel":
                task["paused"] = True
                task["cancel_requested"] = True
                task.pop("stop_loss", None)
                attempt = current_attempt(task)
                if attempt is None or attempt["phase"] not in ACTIVE_ATTEMPT:
                    task["phase"] = "cancelled"
            elif action == "resume" and not task["cancel_requested"]:
                if task.get("stop_loss"):
                    raise ValueError(
                        "Task is paused by a stop-loss circuit breaker; "
                        "answer the stop-loss notice with a fresh user_reply instead of resume"
                    )
                task["paused"] = False
                task["explicitly_paused"] = False
                task.pop("pending_amendments", None)
    state["controls"][message["message_id"]] = message
    sync_upstream_blocks(state)


def resolve_amendment(state, data):
    task = known(state["tasks"], text(data, "task_id"), "task")
    if task["phase"] in TERMINAL_TASK or task["cancel_requested"]:
        raise ValueError("Cannot resolve an amendment for a terminal or cancelled task")
    control_id = text(data, "control_id")
    control = known(state["controls"], control_id, "control")
    if control["data"]["action"] != "amend":
        raise ValueError("Control is not an amendment")
    pending_amendments = task.get("pending_amendments", [])
    if control_id not in pending_amendments:
        raise ValueError("Amendment is not pending on this task")
    evidence = text(data, "evidence")
    pending_amendments.remove(control_id)
    if not pending_amendments:
        task.pop("pending_amendments", None)
    task.setdefault("resolved_amendments", {})[control_id] = evidence
    if (
        not task.get("explicitly_paused")
        and not task.get("pending_amendments")
        and not task.get("stop_loss")
    ):
        task["paused"] = False


def receive(state, data):
    message = validate(data.get("message"), state["workflow_id"], state.get("generation"))
    source = text(data, "source_thread_id")
    if state["slot"] == "route":
        choice(message, "kind", {"notice"})
        binding = record(state["binding"], "Orchestrator binding")
        if source != binding.get("child_thread_id"):
            raise ValueError("Notice came from a different Orchestrator")
        state["notices"][message["message_id"]] = message
        return
    if message["kind"] == "result":
        result_received(state, message, source)
        return
    if source != state["workflow_id"]:
        raise ValueError("Request or control must come from Interactive")
    if choice(message, "kind", {"request", "control"}) == "request":
        state["requests"][message["message_id"]] = message
    else:
        control_received(state, message)


def close_attempt(state, data):
    task, attempt, attempt_id = locate_attempt(state, data)
    if attempt_id != task["current_attempt_id"] or attempt["phase"] not in ACTIVE_ATTEMPT:
        raise ValueError("Only the active attempt can be closed")
    attempt["phase"] = choice(data, "outcome", {"failed", "cancelled"})
    attempt["terminal_evidence"] = text(data, "evidence")
    task["phase"] = "cancelled" if task["cancel_requested"] else attempt["phase"]
    sync_upstream_blocks(state)


def reopen_task(state, data):
    task = known(state["tasks"], text(data, "task_id"), "task")
    phases = {
        "retry": {"failed", "cancelled"},
        "rework": {"awaiting_acceptance", "cancelled"},
        "unblocked": {"blocked"},
    }
    cause = choice(data, "cause", phases)
    if task["phase"] not in phases[cause] or task["cancel_requested"]:
        raise ValueError("Task cannot be reopened from this state")
    if task.get("stop_loss"):
        raise ValueError("Task is awaiting user direction after stop-loss")
    if cause == "unblocked" and task.get("upstream_blocked_by"):
        raise ValueError("Upstream-blocked tasks unblock automatically once their dependencies recover or are replanned")
    if cause == "retry":
        if task["retry_count"] >= 1:
            raise ValueError("Automatic retry already used")
        task["retry_count"] += 1
        task["retry_target"] = current_attempt(task)["target"]
    elif cause == "rework":
        used = rework_count(task)
        if used >= DEFAULT_REWORK_LIMIT:
            raise ValueError(
                f"Rework budget exhausted ({used}/{DEFAULT_REWORK_LIMIT}): "
                "queue a stop-loss needs_input notice and wait for user direction"
            )
        task["rework_count"] = used + 1
    task["reopen_evidence"] = text(data, "evidence")
    task["phase"] = "pending"
    sync_upstream_blocks(state)


def cancel_blocked_task(state, data):
    task = known(state["tasks"], text(data, "task_id"), "task")
    if task["phase"] != "blocked" or not task.get("upstream_blocked_by") or not has_terminal_upstream(state, task):
        raise ValueError("Only a task blocked by a terminally failed or cancelled upstream dependency can be cascade-cancelled")
    task["cancel_evidence"] = text(data, "evidence")
    task["cancel_requested"] = True
    task["paused"] = True
    task["phase"] = "cancelled"
    task.pop("upstream_blocked_by", None)
    sync_upstream_blocks(state)


def register_review_group(state, data):
    task, attempt, attempt_id = locate_attempt(state, data)
    if (
        task["current_attempt_id"] != attempt_id or task["phase"] != "awaiting_acceptance"
        or not task["plan"].get("require_review")
    ):
        raise ValueError("Register reviewers against a current delivery requiring review")
    reviewer_ids = data.get("review_task_ids")
    if (
        not isinstance(reviewer_ids, list) or not reviewer_ids
        or any(not isinstance(key, str) or not key for key in reviewer_ids)
        or len(set(reviewer_ids)) != len(reviewer_ids)
    ):
        raise ValueError("review_task_ids must contain distinct Reviewer tasks")
    for reviewer_id in reviewer_ids:
        reviewer = known(state["tasks"], reviewer_id, "Reviewer task")
        review = reviewer["plan"].get("review_of", {})
        if review.get("task_id") != data["task_id"] or review.get("artifact") != current_subject(task):
            raise ValueError("Reviewers must target this delivery's exact subject")
    if attempt.get("review_task_ids", reviewer_ids) != reviewer_ids:
        raise ValueError("The review group for this attempt is already fixed")
    attempt["review_task_ids"] = reviewer_ids


def accepted_reviews(state, data, attempt, result):
    ids = attempt.get("review_task_ids")
    if ids is None:
        ids = [text(data, "review_task_id")]
    for reviewer_id in ids:
        reviewer = known(state["tasks"], reviewer_id, "Reviewer task")
        subject = reviewer["plan"].get("review_of", {})
        if (
            reviewer["phase"] != "accepted" or subject.get("task_id") != data["task_id"]
            or subject.get("artifact") != result.get("subject")
            or current_attempt(reviewer)["result"]["data"].get("review_verdict") != "approved"
        ):
            raise ValueError("The current delivery requires an accepted review of its artifact from " + reviewer_id)
    return ids


def accept_task(state, data):
    task, attempt, attempt_id = locate_attempt(state, data)
    if (
        attempt_id != task["current_attempt_id"] or task["phase"] != "awaiting_acceptance"
        or task["paused"] or task["cancel_requested"] or attempt["phase"] != "delivered"
    ):
        raise ValueError("Only a current, unpaused delivery can be accepted")
    result = attempt["result"]["data"]
    review = task["plan"].get("review_of")
    for criterion in task["plan"]["acceptance"]:
        check = result["checks"].get(criterion)
        if review:
            if check is not None and check.get("status") != "passed":
                raise ValueError(f"Acceptance criterion is unverified: {criterion}")
        elif (check or {}).get("status") != "passed":
            raise ValueError(f"Acceptance criterion is unverified: {criterion}")
    if review and not has_review_subject(state, review):
        raise ValueError("Review subject has been replaced")
    accepted = {"attempt_id": attempt_id, "evidence": text(data, "evidence")}
    if task["plan"].get("require_review"):
        accepted["review_task_ids"] = accepted_reviews(state, data, attempt, result)
    task["acceptance"] = accepted
    task["phase"] = "accepted"
    sync_upstream_blocks(state)


COMMON = {"queue": queue, "sent": sent, "outbox_aborted": outbox_aborted, "receive": receive}
HANDLERS = {
    "route": {**COMMON, "launch_prepared": launch_prepared, "launch_receipt": launch_receipt,
              "launch_cleared": launch_cleared, "route_reminder_recorded": route_reminder_recorded,
              "route_reminder_cleared": route_reminder_cleared,
              "route_deadline_reached": route_deadline_reached, "supervision_closed": supervision_closed,
              "prepare_settle": prepare_settle},
    "ledger": {**COMMON, "plan_task": plan_task, "prepare_attempt": prepare_attempt,
               "dispatch_receipt": dispatch_receipt, "reminder_recorded": reminder_recorded,
               "reminder_cleared": reminder_cleared,
               "deadline_reached": deadline_reached, "close_attempt": close_attempt,
               "reopen_task": reopen_task, "resolve_amendment": resolve_amendment,
               "cancel_blocked_task": cancel_blocked_task,
               "register_review_group": register_review_group, "accept_task": accept_task},
}


def apply(slot, workflow_id, value, events, generation=None):
    state = new_state(slot, workflow_id) if value is None else copy.deepcopy(record(value, "value"))
    if (
        state.get("version") != 1 or state.get("slot") != slot
        or state.get("workflow_id") != workflow_id
    ):
        raise ValueError("Stored state has a different workflow, slot, or schema version")
    if generation is not None:
        if type(generation) is not int or generation < 1:
            raise ValueError("generation must be a positive integer")
        if state.get("generation", generation) != generation:
            raise ValueError("Stored state belongs to another generation")
        state["generation"] = generation
    if not isinstance(events, list) or not events:
        raise ValueError("events must be a nonempty array")
    changed = False
    for event in events:
        event = record(event, "event")
        action = choice(event, "type", HANDLERS[slot])
        data = record(event.get("data"), "event.data")
        if action in {"queue", "receive"}:
            message = validate(data.get("message"), workflow_id, state.get("generation"))
            event_id = action + ":" + message["message_id"]
        else:
            event_id = "event:" + text(event, "id")
        digest = fingerprint({"type": action, "data": data})
        previous = state["processed"].get(event_id)
        if previous is not None:
            if previous != digest:
                raise ValueError(f"Conflicting payload for {event_id}")
            continue
        HANDLERS[slot][action](state, data)
        state["processed"][event_id] = digest
        changed = True
    return {"changed": changed, "value": state}


def overview(state):
    state = record(state, "ledger")
    if state.get("slot") != "ledger" or state.get("version") != 1:
        raise ValueError("overview requires a version 1 ledger")
    tasks = []
    for task_id, task in state["tasks"].items():
        attempt = current_attempt(task) or {}
        conflicts = write_conflicts(state, task) if task["phase"] == "pending" else []
        upstream = list(task.get("upstream_blocked_by", []))
        tasks.append({
            "task_id": task_id, "goal": task["plan"]["goal"], "role": task["plan"]["role"],
            "phase": task["phase"], "paused": task["paused"], "ready": can_dispatch(state, task),
            "awaiting_user_direction": bool(task.get("stop_loss")),
            "rework_count": rework_count(task),
            "rework_limit": DEFAULT_REWORK_LIMIT,
            "link": attempt.get("receipt", {}).get("link"),
            "deadline_reached": bool(attempt.get("deadline_reached") and attempt.get("phase") in ACTIVE_ATTEMPT),
            "write_conflicts": conflicts,
            "upstream_blocked_by": upstream,
            "upstream_terminal": bool(upstream and has_terminal_upstream(state, task)),
        })
    return {"tasks": tasks}


def main():
    try:
        args = record(json.load(sys.stdin), "command")
        action = choice(args, "action", {"validate", "apply", "overview"})
        if action == "validate":
            result = validate(args.get("message"), generation=args.get("generation"))
        elif action == "overview":
            result = overview(args.get("value"))
        else:
            result = apply(choice(args, "slot", HANDLERS), text(args, "workflow_id"),
                           args.get("value"), args.get("events"), args.get("generation"))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (ValueError, KeyError, TypeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
