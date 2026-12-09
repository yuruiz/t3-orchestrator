from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_workflow import COMMIT_A, DEADLINE, TARGET, event, message, plan, request, result


ORCHESTRATOR = Path(__file__).resolve().parents[1]
MEMORY = ORCHESTRATOR.parent / "t3-memory" / "scripts"
if MEMORY.is_dir():
    sys.path.insert(0, str(MEMORY))
    from memory import invoke as invoke_memory

from state import invoke, prepare_archive_memory
from workflow import apply


PROJECT = "t3-project"
ARTIFACT_PROJECT = "workspace"
ROOT = "interactive-thread"


@unittest.skipUnless(MEMORY.is_dir(), "local SQLite tools unavailable")
class InboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="orchestrator-inbox-")
        self.addCleanup(temp.cleanup)
        self.artifact_root = Path(temp.name) / "artifact"
        self.artifact_root.mkdir()
        self.state_database = self.artifact_root / ARTIFACT_PROJECT / "state.sqlite3"
        self.register()

    def tool(self, name, *, artifact_project=ARTIFACT_PROJECT, **args):
        return invoke("t3_workflow_" + name, {**args, "artifact_project": artifact_project},
                      artifact_root=self.artifact_root)

    def memory(self, artifact_project=ARTIFACT_PROJECT, **args):
        return invoke_memory(self.artifact_root, {**args, "artifact_project": artifact_project})

    def thread(self, settled, thread_id=ROOT, project_id=PROJECT):
        return {
            "threadId": thread_id, "projectId": project_id, "settled": settled,
            "status": "completed", "link": "t3-thread://" + thread_id,
            "parentThreadId": None, "activeRunId": None, "pendingRequestCount": 0,
        }

    def register(self, thread_id=ROOT, project_id=PROJECT, *, artifact_project=ARTIFACT_PROJECT):
        return self.tool("lifecycle", action="register", thread=self.thread(False, thread_id, project_id),
                         artifact_project=artifact_project)

    def queue(self, msg, source=ROOT, generation=1):
        return self.tool("inbox", action="enqueue", thread_id=ROOT, generation=generation,
                         message=msg, source_thread_id=source)

    def read(self):
        return self.tool("state", action="get", slot="ledger", thread_id=ROOT)

    def pending(self):
        return self.tool("inbox", action="list", thread_id=ROOT, generation=1)["items"]

    def write(self, previous, events, ids=()):
        value = apply("ledger", ROOT, previous["value"], events, previous["generation"])["value"]
        return self.tool("state", action="put", slot="ledger", thread_id=ROOT, generation=previous["generation"],
                         expected_revision=previous["revision"], inbox_watermark=previous["inbox_watermark"],
                         consumed_messages=list(ids), value=value)

    def drain(self, count=20):
        previous = self.read()
        items = self.pending()[:count]
        self.assertTrue(items)
        return self.write(previous, [item["event"] for item in items], [item["message_id"] for item in items])

    def change(self, *events):
        return self.write(self.read(), list(events))

    def build_started(self):
        self.queue({**request(), "generation": 1})
        self.drain()
        spec = plan()
        assign = message("assignment", "assign", spec, task_id="build", attempt_id="build-1", generation=1)
        self.change(
            event("plan_task", "plan", task_id="build", plan=spec),
            event("prepare_attempt", "prepare", assignment=assign, client_request_id="dispatch", target=TARGET,
                  deadline=DEADLINE),
            event("dispatch_receipt", "receipt", task_id="build", attempt_id="build-1",
                  client_request_id="dispatch", task_id_at_t3="t3-worker-task",
                  child_thread_id="worker", link="t3-thread://worker"),
        )

    def deliver(self):
        msg = {**result("build", "build-1", "worker-result", COMMIT_A), "generation": 1}
        self.queue(msg, "worker")
        self.drain()
        return msg

    def claim(self, **args):
        return self.tool("lifecycle", action="claim", thread_id=ROOT, generation=1,
                         thread=self.thread(True), **args)

    def finish(self, claim_token, **args):
        return self.tool("lifecycle", action="finish", thread_id=ROOT, generation=1,
                         thread=self.thread(True), claim_token=claim_token, **args)

    @unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: 0)() != 0,
                         "requires an unprivileged POSIX process to test file permissions")
    def test_cli_memory_updates_require_database_write_permissions(self):
        note = {"id": "guard", "title": "Migration guard", "topic": "storage",
                "body": "Keep the guard when moving between formats.", "scope": "project",
                "sources": [COMMIT_A["ref"]]}
        env = {**os.environ, "ARTIFACT_ROOT": str(self.artifact_root)}

        def run_cli(arguments, *, workflow=False, success=True):
            if workflow:
                command = [str(ORCHESTRATOR / "scripts" / "state.py"), "--tool", "t3_workflow_lifecycle"]
            else:
                command = [str(MEMORY / "memory.py")]
            arguments = {"artifact_project": ARTIFACT_PROJECT, **arguments}
            result = subprocess.run([sys.executable, "-B", *command], input=json.dumps(arguments),
                                    text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
            return json.loads(result.stdout if success else result.stderr)

        create = {"action": "note", **note}
        revise = {"action": "revise", "id": "guard",
                  "expected_revision": 1, "status": "verified", "pinned": True}
        run_cli(create)
        database = self.artifact_root / ARTIFACT_PROJECT / "memory.sqlite3"
        database.chmod(0o400)
        database.parent.chmod(0o500)
        self.addCleanup(database.parent.chmod, 0o700)
        self.addCleanup(database.chmod, 0o600)

        indexed = run_cli({"action": "search", "query": "migration"})
        self.assertEqual(indexed["entries"][0]["revision"], 1)
        denied = run_cli({**create, "id": "extra", "role": "orchestrator"}, success=False)
        self.assertRegex(denied["error"], "readonly|unable to open")
        denied = run_cli(revise, success=False)
        self.assertRegex(denied["error"], "readonly|unable to open")
        database.parent.chmod(0o700)
        claim = self.claim()
        denied = run_cli({
            "action": "finish", "thread_id": ROOT, "generation": 1,
            "thread": self.thread(True), "claim_token": claim["claim_token"], "notes": [note],
        }, workflow=True, success=False)
        self.assertRegex(denied["error"], "readonly|unable to open")
        self.assertEqual(self.read()["phase"], "finalizing")

        database.chmod(0o600)
        self.state_database.chmod(0o000)
        self.addCleanup(self.state_database.chmod, 0o600)
        run_cli(revise)
        indexed = run_cli({"action": "index"})
        self.assertEqual(indexed["entries"][0]["revision"], 2)
        original = run_cli({"action": "get", "id": "guard", "revision": 1})
        self.assertEqual(original["entry"]["status"], "candidate")

    def test_worktrees_share_memory_and_other_projects_have_their_own_database(self):
        first_worktree = {**self.thread(False, "repo-root", "repo-project"), "worktreePath": "/path/to/repo"}
        linked_worktree = {**self.thread(False, "linked-root", "repo-project"), "worktreePath": "/path/to/worktree"}
        first = self.tool("lifecycle", action="register", thread=first_worktree, artifact_project="repo")
        linked = self.tool("lifecycle", action="register", thread=linked_worktree, artifact_project="repo")
        self.assertEqual(first["project_id"], linked["project_id"])

        note = {"id": "guard", "title": "Migration guard", "topic": "storage",
                "body": "Keep the guard when moving between formats.", "scope": "project",
                "sources": [COMMIT_A["ref"]]}
        task_outputs = self.artifact_root / "repo" / "test-migration" / "outputs"
        task_outputs.mkdir(parents=True)
        database = task_outputs.parent.parent / "memory.sqlite3"
        self.assertTrue(database.with_name("state.sqlite3").is_file())
        self.assertIsNone(self.memory("repo", action="get", id="guard")["entry"])
        self.assertFalse(database.exists())
        created = self.memory("repo", action="note", **note)
        self.assertEqual(self.memory("repo", action="note", **note), {**created, "reused": True})
        self.assertEqual(self.memory("repo", action="get", id="guard")["entry"], created["entry"])
        self.assertIsNone(self.memory(action="get", id="guard")["entry"])
        other = self.memory(action="note", **{**note, "title": "Other project"})
        other_database = self.artifact_root / ARTIFACT_PROJECT / "memory.sqlite3"
        self.assertCountEqual(self.artifact_root.glob("*/memory.sqlite3"), [database, other_database])
        self.assertEqual(self.memory(action="get", id="guard")["entry"], other["entry"])
        self.assertTrue(task_outputs.is_dir())

    def test_workflow_state_is_scoped_to_the_artifact_project(self):
        with self.assertRaisesRegex(ValueError, "another T3 Project"):
            self.register("other-root", "other-project")

        other = self.register("other-root", "other-project", artifact_project="other")
        self.assertEqual(other["generation"], 1)
        self.assertCountEqual(self.artifact_root.glob("*/state.sqlite3"),
                              [self.state_database, self.artifact_root / "other" / "state.sqlite3"])
        self.assertEqual(self.read()["generation"], 1)
        self.assertEqual(self.tool("state", action="get", thread_id=ROOT, slot="ledger", artifact_project="other"),
                         {"revision": 0, "value": None})
        for invalid in (None, "../outside"):
            with self.assertRaisesRegex(ValueError, "artifact_project"):
                self.register(artifact_project=invalid)

    def test_memory_uses_artifact_directory_without_workflow_state(self):
        note = {"action": "note", "id": "guard", "title": "Migration guard", "topic": "storage",
                "body": "Keep the guard when moving between formats.", "scope": "project",
                "sources": [COMMIT_A["ref"]]}
        project = "no-registered-workflow"
        database = self.artifact_root / project / "memory.sqlite3"
        database.parent.mkdir()
        database.touch()
        self.assertEqual(self.memory(project, action="index")["entries"], [])
        self.assertEqual(database.stat().st_size, 0)
        created = self.memory(project, **note)
        self.assertEqual(self.memory(project, action="get", id="guard")["entry"], created["entry"])
        self.assertEqual(self.memory(project, action="revise", id="guard", expected_revision=1,
                                     status="verified")["entry"]["revision"], 2)

        for action in ("index", "note"):
            with self.assertRaisesRegex(ValueError, "artifact_project"):
                invoke_memory(self.artifact_root, {"action": action, "thread_id": ROOT})

    def test_intake_persists_and_deduplicates_after_ack(self):
        msg = {**request(), "generation": 1}
        first = self.queue(msg)
        self.assertEqual(self.pending()[0]["message_id"], "req-1")
        with self.assertRaisesRegex(ValueError, "acknowledge them together"):
            self.write(self.read(), [self.pending()[0]["event"]])
        self.assertEqual(self.read()["revision"], 0)
        self.assertEqual(len(self.pending()), 1)
        self.drain()
        self.assertFalse(self.pending())
        self.assertEqual(self.queue(msg), {"position": first["position"], "reused": True})
        changed = {**msg, "data": {**msg["data"], "goal": "Different request"}}
        with self.assertRaisesRegex(ValueError, "Conflicting payload"):
            self.queue(changed)

    def test_priority_and_race_between_pause_and_accept(self):
        self.build_started()
        self.deliver()
        before = self.read()
        accept = event("accept_task", "accept", task_id="build", attempt_id="build-1", evidence="Passed")
        new_request = {**request(), "message_id": "normal", "generation": 1}
        self.queue(new_request)
        self.queue(message("control", "pause", {"action": "pause", "summary": "Pause build", "source": "user"},
                           task_id="build", generation=1))
        self.assertEqual([row["message_id"] for row in self.pending()], ["pause", "normal"])
        with self.assertRaisesRegex(ValueError, "Inbox changed"):
            self.write(before, [accept])
        with self.assertRaisesRegex(ValueError, "Apply pending controls"):
            self.change(accept)
        with self.assertRaisesRegex(ValueError, "inbox head"):
            self.write(self.read(), [self.pending()[1]["event"]], ["normal"])
        self.drain()
        with self.assertRaisesRegex(ValueError, "unpaused delivery"):
            self.change(accept)
        self.assertIn("normal", self.read()["value"]["requests"])

    def test_finalization_atomic_retry_and_new_generation_fence(self):
        self.build_started()
        old_result = self.deliver()
        self.change(event("accept_task", "accept", task_id="build", attempt_id="build-1", evidence="Passed"))
        other_root = "other-worktree-thread"
        self.register(other_root)
        self.tool("inbox", action="enqueue", thread_id=other_root, generation=1,
                  source_thread_id=other_root,
                  message={**request(), "generation": 1, "workflow_id": other_root})
        with self.assertRaisesRegex(ValueError, "another T3 Project"):
            self.tool("lifecycle", action="claim", thread_id=ROOT,
                      generation=1, thread=self.thread(True, project_id="other-project"))
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.claim(), range(2)))
        winners = [claim for claim in results if claim["claimed"]]
        self.assertEqual(len(winners), 1)
        token = winners[0]["claim_token"]
        note = {"title": "Migration guard", "topic": "storage",
                "body": "Keep the guard when moving between formats.", "scope": "project",
                "sources": [COMMIT_A["ref"]]}
        prior = self.memory(action="note", id="prior", **{**note, "title": "Prior decision"})
        self.memory(action="revise", id="prior", expected_revision=1, status="verified")
        with self.assertRaisesRegex(ValueError, "body"):
            self.finish(token, notes=[note, {**note, "id": "invalid", "body": ""}])
        self.assertEqual(self.read()["phase"], "finalizing")
        self.assertIn("build", self.read()["value"]["tasks"])
        self.assertFalse(self.memory(action="search", query="migration")["entries"])
        with self.assertRaisesRegex(ValueError, "generation is no longer current"):
            self.finish(token, notes=[note], artifact_project="other")
        self.assertFalse((self.artifact_root / "other" / "memory.sqlite3").exists())
        finished = self.finish(token, notes=[note])
        self.assertEqual(finished["summary"]["tasks"][0]["phase"], "accepted")
        note_id, = finished["summary"]["memory_notes"]
        self.assertEqual(self.memory(action="get", id=note_id)["entry"]["title"], note["title"])
        self.assertEqual(self.memory(action="get", id="prior", revision=1)["entry"], prior["entry"])
        self.assertTrue(self.finish(token, notes=[note])["reused"])
        matches = self.memory(action="search", query="migration")["entries"]
        self.assertEqual([entry["id"] for entry in matches], [note_id])
        self.assertIsNone(self.read()["value"])
        with sqlite3.connect(self.state_database) as db:
            count = db.execute("SELECT COUNT(*) FROM workflow_inbox WHERE thread_id = ?", (ROOT,)).fetchone()[0]
        self.assertEqual(count, 0)
        self.assertEqual(len(self.tool("inbox", action="list", thread_id=other_root, generation=1)["items"]), 1)
        summary = self.tool("lifecycle", action="summary", thread_id=ROOT, generation=1)
        self.assertEqual(summary["summary"], finished["summary"])
        self.assertEqual(self.register()["generation"], 2)
        with self.assertRaisesRegex(ValueError, "no longer current"):
            self.queue(old_result, "worker", generation=1)
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.queue(old_result, "worker", generation=2)
        new_request = {**request(), "generation": 2}
        self.assertFalse(self.queue(new_request, generation=2)["reused"])

    def test_settle_does_not_reap_live_work_and_resume_revokes_claim(self):
        self.build_started()
        self.assertIn("still active", self.claim()["blockers"][0])
        claim = self.claim(terminal_t3_ids=["t3-worker-task"])
        self.assertTrue(claim["claimed"])
        self.assertEqual(self.register()["generation"], 1)
        with self.assertRaisesRegex(ValueError, "claim is stale"):
            self.finish(claim["claim_token"], terminal_t3_ids=["t3-worker-task"])
        self.assertEqual(self.read()["phase"], "active")
        second = self.claim(terminal_t3_ids=["t3-worker-task"])
        closed = self.finish(second["claim_token"], terminal_t3_ids=["t3-worker-task"])
        self.assertEqual(closed["summary"]["tasks"][0]["phase"], "ended_unverified")

    def test_finish_rechecks_claim_after_preparing_memory(self):
        claim = self.claim()
        note = {"title": "Prepared note", "topic": "storage", "body": "Preserve the claim fence.",
                "scope": "project", "sources": [COMMIT_A["ref"]]}

        def reopen_before_attach(*args):
            self.register()
            return prepare_archive_memory(*args)

        with patch("state.prepare_archive_memory", side_effect=reopen_before_attach):
            with self.assertRaisesRegex(ValueError, "claim is stale"):
                self.finish(claim["claim_token"], notes=[note])
        self.assertEqual(self.read()["phase"], "active")
        self.assertEqual(self.memory(action="search", query="prepared"), {"entries": []})

    def test_settlement_checks_snapshot_and_can_release_the_current_claim(self):
        for snapshot, error in (
            ({"status": []}, "thread.status"),
            ({"pendingBackgroundTasks": [None]}, "thread.pendingBackgroundTasks"),
            ({"threadId": "wrong-thread"}, "belongs to another workflow"),
        ):
            with self.assertRaisesRegex(ValueError, error):
                self.tool("lifecycle", action="claim", thread_id=ROOT, generation=1,
                          thread={**self.thread(True), **snapshot})

        claim = self.claim()
        released = self.tool("lifecycle", action="release", thread_id=ROOT, generation=1,
                             claim_token=claim["claim_token"])
        self.assertTrue(released["released"])
        with self.assertRaisesRegex(ValueError, "claim is stale"):
            self.finish(claim["claim_token"])

    def test_idle_maintenance_yields_to_a_new_request_in_its_own_workflow(self):
        claim = self.claim()
        self.assertTrue(claim["claimed"])
        with self.assertRaisesRegex(ValueError, "Refresh the T3 Thread settlement state"):
            self.tool("lifecycle", action="finish", thread_id=ROOT, generation=1,
                      thread=self.thread(False), claim_token=claim["claim_token"], notes=[{}])
        with self.assertRaisesRegex(ValueError, "claim is stale"):
            self.finish("wrong-claim", notes=[{}])
        self.assertFalse(self.state_database.with_name("memory.sqlite3").exists())
        self.register()
        self.queue({**request(), "generation": 1})
        with self.assertRaisesRegex(ValueError, "claim is stale"):
            self.finish(claim["claim_token"])
        self.assertEqual(self.read()["phase"], "active")
        self.assertIn("Unprocessed incoming messages remain", self.claim()["blockers"])
        self.assertEqual([row["message_id"] for row in self.pending()], ["req-1"])

    def test_manual_settle_archives_only_for_the_current_interactive_run(self):
        root = {**self.thread(False), "status": "running", "activeRunId": "settle-run"}
        args = {"thread_id": ROOT, "generation": 1, "thread": root}
        with self.assertRaisesRegex(ValueError, "Refresh the T3 Thread settlement state"):
            self.tool("lifecycle", action="claim", **args)
        args["settle_run_id"] = "settle-run"
        with self.assertRaisesRegex(ValueError, "requires the current Interactive settle request"):
            self.tool("lifecycle", action="claim", **args)

        source = "t3-thread://interactive-thread#settle-message"
        request_message = {**request(), "generation": 1}
        route = apply("route", ROOT, None, [
            event("queue", message=request_message, client_request_id="launch"),
            event("launch_prepared", "prepare", message_id=request_message["message_id"]),
            event("launch_receipt", "receipt", client_request_id="launch", child_thread_id="orchestrator",
                  task_id="orchestrator-task", link="t3-thread://orchestrator"),
            event("prepare_settle", "settle-run", root_run_id="settle-run", source=source),
        ], generation=1)["value"]
        self.tool("state", action="put", slot="route", thread_id=ROOT,
                  generation=1, expected_revision=0, value=route)

        self.queue(request_message)
        self.assertIn("Unprocessed incoming messages remain", self.tool("lifecycle", action="claim", **args)["blockers"])
        self.drain()
        root["pendingBackgroundTasks"] = [{"kind": "subagent", "childThreadId": "orchestrator"}]
        claim = self.tool("lifecycle", action="claim", **args)
        self.assertTrue(claim["claimed"])
        finish_args = {**args, "claim_token": claim["claim_token"]}
        with self.assertRaisesRegex(ValueError, "requires the current Interactive settle request"):
            self.tool("lifecycle", action="finish", **{
                **finish_args, "thread": {**root, "activeRunId": "new-run"},
            })
        root["pendingBackgroundTasks"].append({"kind": "command"})
        with self.assertRaisesRegex(ValueError, "other pending work"):
            self.tool("lifecycle", action="finish", **finish_args)
        root["pendingBackgroundTasks"].pop()
        finished = self.tool("lifecycle", action="finish", **finish_args)
        self.assertEqual(finished["summary"]["manual_settle"]["source"], source)
        self.assertEqual(finished["summary"]["orchestrator_thread_id"], "orchestrator")
        self.assertTrue(self.tool("lifecycle", action="finish", **finish_args)["reused"])

    def test_notice_acknowledged_in_route_and_cleared_reminder_do_not_block_settlement(self):
        self.build_started()
        self.change(event("reminder_recorded", "rem-1", task_id="build", attempt_id="build-1",
                          schedule_id="worker-sched-1"))
        self.deliver()
        notice = message("notice", "done-1", {"status": "accepted", "summary": "Build accepted",
                                              "references": ["artifact:verification"]},
                         task_id="build", generation=1)
        self.change(
            event("accept_task", "accept", task_id="build", attempt_id="build-1", evidence="Passed"),
            event("queue", message=notice, client_request_id="notify-done-1"),
        )
        blockers = self.claim()["blockers"]
        self.assertIn("Unacknowledged outgoing messages remain", blockers)
        self.assertIn("A Worker reminder is still outstanding", blockers)

        # Clearing the reminder on the ledger removes the reminder blocker without replaying cleared_schedule_ids.
        self.change(event("reminder_cleared", "rem-clear", task_id="build", attempt_id="build-1",
                          schedule_id="worker-sched-1", evidence="Deleted in T3"))
        self.assertEqual(self.claim()["blockers"], ["Unacknowledged outgoing messages remain"])

        # Interactive recording receive(notice) into route.notices acknowledges delivery and unblocks settlement.
        req_msg = {**request(), "generation": 1}
        route = apply("route", ROOT, None, [
            event("queue", message=req_msg, client_request_id="launch"),
            event("launch_prepared", "prep", message_id=req_msg["message_id"]),
            event("launch_receipt", "rcpt", client_request_id="launch", child_thread_id="orchestrator",
                  task_id="orchestrator-task", link="t3-thread://orchestrator"),
            event("receive", message=notice, source_thread_id="orchestrator"),
        ], generation=1)["value"]
        self.tool("state", action="put", slot="route", thread_id=ROOT,
                  generation=1, expected_revision=0, value=route)

        claim = self.claim()
        self.assertTrue(claim["claimed"])
        finished = self.finish(claim["claim_token"])
        self.assertTrue(finished["closed"])

    def test_t3_memory_script_env_override_for_finish_notes(self):
        claim = self.claim()
        note = {"title": "Env override note", "topic": "ops", "body": "Saved via env override.",
                "scope": "project", "sources": [COMMIT_A["ref"]]}
        with patch.dict(os.environ, {"T3_MEMORY_SCRIPT": str(self.artifact_root / "missing.py")}):
            with self.assertRaisesRegex(ValueError, "T3_MEMORY_SCRIPT"):
                self.finish(claim["claim_token"], notes=[note])
        with patch.dict(os.environ, {"T3_MEMORY_SCRIPT": str(MEMORY / "memory.py")}):
            finished = self.finish(claim["claim_token"], notes=[note])
        self.assertEqual(len(finished["summary"]["memory_notes"]), 1)

    def test_settlement_summary_records_upstream_blocked_and_cascade_cancelled_tasks(self):
        self.build_started()
        self.change(
            event("plan_task", "plan-down", task_id="down", plan=plan(write_paths=["down"], depends_on=["build"])),
            event("plan_task", "plan-leaf", task_id="leaf", plan=plan(write_paths=["leaf"], depends_on=["down"])),
        )
        self.queue(message("control", "cancel-build", {"action": "cancel", "summary": "Stop",
                                                       "source": "owner"}, task_id="build", generation=1))
        self.drain()
        self.change(
            event("close_attempt", "stop-build", task_id="build", attempt_id="build-1",
                  outcome="cancelled", evidence="T3 cancelled"),
            event("cancel_blocked_task", "cancel-down", task_id="down", evidence="Upstream build cancelled"),
        )
        claim = self.claim()
        self.assertTrue(claim["claimed"])
        finished = self.finish(claim["claim_token"])
        by_id = {t["id"]: t for t in finished["summary"]["tasks"]}
        self.assertEqual(by_id["down"]["phase"], "cancelled")
        self.assertEqual(by_id["down"]["evidence"], "Upstream build cancelled")
        self.assertEqual(by_id["leaf"]["phase"], "blocked")
        self.assertEqual(by_id["leaf"]["upstream_blocked_by"], ["down"])
