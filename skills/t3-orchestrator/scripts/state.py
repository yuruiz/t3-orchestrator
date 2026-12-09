"""Read or update Orchestrator workflow state through a JSON CLI."""

import argparse
from contextlib import closing
from functools import partial
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

import workflow_store
from workflow_store import integer, string


WORKFLOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_state (
    thread_id TEXT NOT NULL,
    slot TEXT NOT NULL CHECK (slot IN ('route', 'ledger')),
    revision INTEGER NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (thread_id, slot)
);
""" + workflow_store.SCHEMA


def workflow_state(db, args):
    thread_id = string(args.get("thread_id"), "thread_id", 160)
    slot = args.get("slot")
    if slot not in ("route", "ledger"):
        raise ValueError("slot must be route or ledger")
    action = args.get("action")
    if action not in ("get", "put"):
        raise ValueError("unknown workflow action")
    db.execute("BEGIN IMMEDIATE" if action == "put" else "BEGIN")
    run = workflow_store.latest(db, thread_id)
    row = db.execute(
        "SELECT revision, data FROM workflow_state WHERE thread_id = ? AND slot = ?",
        (thread_id, slot),
    ).fetchone()
    revision = row["revision"] if row is not None else 0
    value = json.loads(row["data"]) if row is not None else None
    result = {"revision": revision, "value": value}
    if run is not None:
        result.update(generation=run["generation"], phase=run["phase"])
        if slot == "ledger":
            result["inbox_watermark"] = workflow_store.watermark(db, run)
    if action == "get":
        return result
    if run is None:
        raise ValueError("Register this workflow before writing workflow state")
    workflow_store.match_run(run, args, "active")

    expected = integer(args.get("expected_revision"), "expected_revision", 0)
    if expected != revision:
        raise ValueError(f"revision conflict for {slot}: current revision is {revision}")
    next_value = args.get("value")
    if not isinstance(next_value, dict):
        raise ValueError("value must be a JSON object")
    required_keys = (
        {"processed", "outbox", "send_requests", "binding", "notices", "supervision"}
        if slot == "route"
        else {"processed", "outbox", "send_requests", "requests", "tasks", "controls", "decisions"}
    )
    if (
        next_value.get("version") != 1
        or next_value.get("workflow_id") != thread_id
        or next_value.get("slot") != slot
        or next_value.get("generation") != run["generation"]
        or not required_keys.issubset(next_value)
    ):
        raise ValueError("State does not match this workflow, slot, generation, or schema")
    encoded = json.dumps(next_value, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode("utf-8")) > 256 * 1024:
        raise ValueError("workflow state exceeds 256 KiB")
    if slot == "ledger":
        workflow_store.consume(db, run, args, value, next_value)
    db.execute(
        """INSERT INTO workflow_state (thread_id, slot, revision, data) VALUES (?, ?, ?, ?)
           ON CONFLICT (thread_id, slot) DO UPDATE SET revision = excluded.revision,
                                                       data = excluded.data""",
        (thread_id, slot, revision + 1, encoded),
    )
    return {**result, "revision": revision + 1, "value": next_value}



LIFECYCLE_TOOL = "t3_workflow_lifecycle"
WORKFLOW_TOOLS = {
    "t3_workflow_state": workflow_state,
    "t3_workflow_inbox": workflow_store.workflow_inbox,
}


def load_project_memory():
    override = os.environ.get("T3_MEMORY_SCRIPT")
    script = Path(override) if override else Path(__file__).absolute().parents[2] / "t3-memory" / "scripts" / "memory.py"
    if not script.is_file():
        raise ValueError("Install t3-memory alongside t3-orchestrator (or set T3_MEMORY_SCRIPT) to archive memory notes")
    spec = importlib.util.spec_from_file_location("t3_memory", script)
    memory = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(memory)
    return memory


def prepare_archive_memory(db, artifact_root, artifact_project):
    memory = load_project_memory()
    database = memory.memory_path(artifact_root, artifact_project)
    memory.attach_memory(db, database, write=True)
    # Rollback journals make the attached commit crash-atomic.
    for schema in ("main", "memory_store"):
        if db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] not in {"delete", "truncate", "persist"}:
            raise ValueError("archiving with memory notes requires rollback journals for both databases")
        db.execute(f"PRAGMA {schema}.synchronous = FULL")
    return partial(memory.save_note, db)


def state_path(artifact_root, artifact_project):
    if not isinstance(artifact_project, str) or re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", artifact_project) is None:
        raise ValueError("artifact_project must be the project name used by the artifact CLI")
    if artifact_root is None or not artifact_root.is_absolute():
        raise ValueError("set ARTIFACT_ROOT to the absolute directory used by the artifact CLI")
    artifact_root = artifact_root.resolve()
    if not artifact_root.is_dir():
        raise ValueError("the ARTIFACT_ROOT directory must exist")
    database = artifact_root / artifact_project / "state.sqlite3"
    if database.resolve() != database:
        raise ValueError("project state paths must not redirect through symbolic links")
    return database


def invoke(name, arguments, *, artifact_root=None):
    if not isinstance(arguments, dict) or (name != LIFECYCLE_TOOL and name not in WORKFLOW_TOOLS):
        raise ValueError("unknown operation or invalid arguments")
    artifact_project = arguments.get("artifact_project")
    database = state_path(artifact_root, artifact_project)
    database.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(database, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(WORKFLOW_SCHEMA)
        with db:
            if name == LIFECYCLE_TOOL:
                prepare_memory = partial(prepare_archive_memory, db, artifact_root, artifact_project)
                return workflow_store.lifecycle(db, arguments, prepare_memory)
            return WORKFLOW_TOOLS[name](db, arguments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", required=True, choices=(LIFECYCLE_TOOL, *WORKFLOW_TOOLS),
                        help="operation receiving a JSON object on stdin")
    args = parser.parse_args()
    os.umask(0o077)
    artifact_root = os.environ.get("ARTIFACT_ROOT")
    try:
        result = invoke(args.tool, json.load(sys.stdin),
                        artifact_root=Path(artifact_root) if artifact_root else None)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
