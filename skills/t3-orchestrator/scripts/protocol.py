"""Validation for messages carried by T3 orchestration tools."""

from datetime import datetime
import re


ROLES = {"builder", "reviewer", "researcher", "helper"}
KINDS = {"request", "assignment", "result", "notice", "control"}


def parse_iso_timestamp(data, field):
    value = text(data, field)
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp with a timezone") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return value, parsed


def record(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def text(data, field):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty text")
    return value


def choice(data, field, choices):
    value = text(data, field)
    if value not in choices:
        raise ValueError(f"Invalid {field}: {value}")
    return value


def texts(data, field, required=True):
    value = data.get(field, None if required else [])
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{field} must contain only nonempty strings")
    return value


def criteria(value):
    criteria = record(value, "acceptance")
    if not criteria:
        raise ValueError("acceptance must define at least one criterion")
    for key in criteria:
        if not key.strip():
            raise ValueError("Criterion IDs must be nonempty")
        text(criteria, key)
    return criteria


def artifact(value):
    value = record(value, "artifact")
    kind = choice(value, "kind", {"commit", "file", "artifact", "url", "thread"})
    ref = text(value, "ref")
    if kind == "commit" and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", ref) is None:
        raise ValueError("A commit artifact requires a full Git object ID")
    return value


def assignment_data(data):
    data = record(data, "assignment")
    for key in ("request_id", "goal", "workspace"):
        text(data, key)
    role = choice(data, "role", ROLES)
    for key in ("allowed_actions", "write_paths", "inputs", "depends_on"):
        texts(data, key)
    criteria(data.get("acceptance"))
    if "require_review" in data and type(data["require_review"]) is not bool:
        raise ValueError("require_review must be a boolean")
    if data.get("require_review") and role == "reviewer":
        raise ValueError("A Reviewer assignment cannot require another review gate")
    if "review_of" in data:
        if role != "reviewer":
            raise ValueError("review_of requires the Reviewer role")
        review = record(data["review_of"], "review_of")
        text(review, "task_id")
        artifact(review.get("artifact"))
    return data


def result_data(data):
    choice(data, "outcome", {"delivered", "blocked", "failed"})
    text(data, "summary")
    texts(data, "remaining")
    artifacts = data.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("artifacts must be an array")
    for item in artifacts:
        artifact(item)
    for criterion, check in record(data.get("checks"), "checks").items():
        if not criterion.strip():
            raise ValueError("Check criterion IDs must be nonempty")
        check = record(check, "check")
        choice(check, "status", {"passed", "failed", "skipped"})
        text(check, "evidence")
    if "subject" in data:
        artifact(data["subject"])
    if "review_verdict" in data:
        choice(data, "review_verdict", {"approved", "changes_required"})


def validate(message, workflow_id=None, generation=None):
    message = record(message, "message")
    if type(message.get("version")) is not int or message["version"] != 1:
        raise ValueError("Unsupported message version")
    text(message, "message_id")
    if text(message, "workflow_id") != workflow_id and workflow_id is not None:
        raise ValueError("Message belongs to another workflow")
    if "generation" in message or generation is not None:
        supplied = message.get("generation")
        if type(supplied) is not int or supplied < 1:
            raise ValueError("generation must be a positive integer")
        if generation is not None and supplied != generation:
            raise ValueError("Message belongs to another workflow generation")
    kind = choice(message, "kind", KINDS)
    data = record(message.get("data"), "data")
    for field in ("task_id", "attempt_id"):
        if field in message or kind in {"assignment", "result"}:
            text(message, field)
    if "attempt_id" in message:
        text(message, "task_id")
    if kind == "request":
        for field in ("goal", "scope", "source"):
            text(data, field)
        texts(data, "allowed_actions")
        criteria(data.get("acceptance"))
    elif kind == "assignment":
        assignment_data(data)
    elif kind == "result":
        result_data(data)
    elif kind == "notice":
        status = choice(data, "status", {"needs_input", "blocked", "accepted", "cancelled"})
        text(data, "summary")
        texts(data, "references")
        if status == "needs_input":
            text(data, "question")
        if "stop_loss" in data:
            if type(data["stop_loss"]) is not bool:
                raise ValueError("stop_loss must be a boolean")
            if data["stop_loss"]:
                if status != "needs_input":
                    raise ValueError("stop_loss notices must use status needs_input")
                parse_iso_timestamp(data, "created_at")
        if "created_at" in data:
            parse_iso_timestamp(data, "created_at")
    else:
        action = choice(data, "action", {"answer", "amend", "pause", "resume", "cancel"})
        text(data, "summary")
        text(data, "source")
        if "user_reply" in data:
            user_reply = record(data["user_reply"], "user_reply")
            text(user_reply, "message_id")
            parse_iso_timestamp(user_reply, "timestamp")
        if action == "answer":
            text(data, "reply_to")
        if action in {"pause", "resume", "cancel"}:
            text(message, "task_id")
        if action == "amend" and generation is not None and "task_id" not in message:
            text(data, "request_id")
    return message
