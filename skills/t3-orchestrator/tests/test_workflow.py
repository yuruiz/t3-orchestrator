import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))

from workflow import apply, overview


WORKFLOW = "interactive-thread"
ORCHESTRATOR = "orchestrator-thread"
DEADLINE = "2026-11-23T20:00:00Z"
TARGET = {
    "providerInstanceId": "codex", "model": "gpt-5.4",
    "options": {"reasoningEffort": "xhigh"},
}
COMMIT_A = {"kind": "commit", "ref": "a" * 40}
COMMIT_B = {"kind": "commit", "ref": "b" * 40}
REQUEST_DATA = {
    "goal": "Implement migration guard", "scope": "Local source and verification",
    "allowed_actions": ["edit", "test"], "acceptance": {"check": "Assigned check passes"},
    "source": "t3-thread://workflow#user-request",
}


def message(kind, message_id, data, **ids):
    return dict(version=1, kind=kind, message_id=message_id, data=data, workflow_id=WORKFLOW, **ids)


def event(kind, event_id="", **data):
    return {"type": kind, "id": event_id, "data": data}


def request():
    return message("request", "req-1", REQUEST_DATA)


def plan(role="builder", **fields):
    return {
        "request_id": "req-1", "goal": "Do assigned work", "role": role,
        "workspace": "/tmp/t3-test/example-worktree", "write_paths": ["src"] if role == "builder" else [],
        "allowed_actions": ["edit", "test"] if role == "builder" else ["test"],
        "inputs": [], "depends_on": [], "acceptance": {"check": "Assigned check passes"},
        **fields,
    }


def result(task_id, attempt_id, msg_id, subject=None, **fields):
    data = {
        "outcome": "delivered", "summary": "Completed assignment", "remaining": [],
        "artifacts": [] if subject is None else [subject],
        "checks": {"check": {"status": "passed", "evidence": "artifact:verification"}},
        **fields,
    }
    if subject is not None:
        data["subject"] = subject
    return message("result", msg_id, data, task_id=task_id, attempt_id=attempt_id)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.state = None
        self.apply(event("receive", message=request(), source_thread_id=WORKFLOW))

    def apply(self, *events):
        updated = apply("ledger", WORKFLOW, self.state, list(events))
        self.state = updated["value"]
        return updated

    def plan(self, task_id, spec):
        self.apply(event("plan_task", "plan-" + task_id, task_id=task_id, plan=spec))

    def prepare(self, task_id, attempt_id, target=TARGET):
        assignment = message("assignment", f"assign-{attempt_id}", self.state["tasks"][task_id]["plan"],
                             task_id=task_id, attempt_id=attempt_id)
        return self.apply(event("prepare_attempt", f"prepare-{attempt_id}", assignment=assignment,
                                client_request_id=f"send-{attempt_id}", deadline=DEADLINE, target=target))

    def receipt(self, task_id, attempt_id):
        return event("dispatch_receipt", f"receipt-{attempt_id}", task_id=task_id, attempt_id=attempt_id,
                     client_request_id=f"send-{attempt_id}", task_id_at_t3=f"t3-{attempt_id}",
                     child_thread_id=f"child-{attempt_id}", link=f"t3-thread://child-{attempt_id}")

    def start(self, task_id, attempt_id):
        self.prepare(task_id, attempt_id)
        self.apply(self.receipt(task_id, attempt_id))

    def report(self, msg, source=None):
        return self.apply(event("receive", message=msg, source_thread_id=source or f"child-{msg['attempt_id']}"))

    def accept(self, task_id, attempt_id, **fields):
        return self.apply(event("accept_task", f"accept-{attempt_id}", task_id=task_id,
                                attempt_id=attempt_id, evidence="reviewed evidence", **fields))

    def test_lost_dispatch_receipt_and_replayed_results(self):
        self.plan("build", plan())
        self.prepare("build", "build-1")
        self.state = json.loads(json.dumps(self.state))
        self.assertEqual(self.state["tasks"]["build"]["attempts"]["build-1"]["client_request_id"], "send-build-1")
        with self.assertRaisesRegex(ValueError, "not ready"):
            self.prepare("build", "duplicate-attempt")
        msg = result("build", "build-1", "result-1", COMMIT_A)
        with self.assertRaisesRegex(ValueError, "dispatch receipt"):
            self.report(msg)
        self.apply(self.receipt("build", "build-1"))
        self.assertFalse(self.apply(self.receipt("build", "build-1"))["changed"])
        with self.assertRaisesRegex(ValueError, "different child"):
            self.report(msg, "unrelated-child")
        self.assertTrue(self.report(msg)["changed"])
        self.assertFalse(self.report(msg)["changed"])
        self.assertEqual(overview(self.state)["tasks"][0]["phase"], "awaiting_acceptance")
        altered = copy.deepcopy(msg)
        altered["data"]["summary"] = "Conflicting replay"
        with self.assertRaisesRegex(ValueError, "Conflicting payload"):
            self.report(altered)

    def test_review_gates_the_current_commit(self):
        self.plan("build", plan(require_review=True))
        self.plan("dependent", plan("helper", depends_on=["build"]))
        self.start("build", "build-1")
        self.report(result("build", "build-1", "build-out-1", COMMIT_A))
        with self.assertRaisesRegex(ValueError, "not ready"):
            self.prepare("dependent", "early")
        self.plan("review-a", plan("reviewer", review_of={"task_id": "build", "artifact": COMMIT_A}))
        self.start("review-a", "review-a-1")
        with self.assertRaisesRegex(ValueError, "different artifact"):
            self.report(result("review-a", "review-a-1", "wrong-sha", COMMIT_B, review_verdict="approved"))
        self.report(result("review-a", "review-a-1", "review-a-out", COMMIT_A, review_verdict="changes_required"))
        self.accept("review-a", "review-a-1")
        with self.assertRaisesRegex(ValueError, "accepted review"):
            self.accept("build", "build-1", review_task_id="review-a")
        self.apply(event("reopen_task", "fix-build", task_id="build", cause="rework", evidence="review-a-out"))
        self.start("build", "build-2")
        changed = result("build", "build-2", "build-out-2", COMMIT_B)
        changed["data"]["artifacts"].append(COMMIT_A)
        self.report(changed)
        with self.assertRaisesRegex(ValueError, "accepted review"):
            self.accept("build", "build-2", review_task_id="review-a")
        self.plan("review-b", plan("reviewer", review_of={"task_id": "build", "artifact": COMMIT_B}))
        self.start("review-b", "review-b-1")
        self.report(result("review-b", "review-b-1", "review-b-out", COMMIT_B, review_verdict="approved", checks={}))
        self.accept("review-b", "review-b-1")
        self.accept("build", "build-2", review_task_id="review-b")
        self.assertTrue(overview(self.state)["tasks"][1]["ready"])

    def test_reviewer_explicit_failed_check_still_blocks_acceptance(self):
        self.plan("build", plan(require_review=True))
        self.start("build", "build-1")
        self.report(result("build", "build-1", "build-out-1", COMMIT_A))
        self.plan("review-a", plan("reviewer", review_of={"task_id": "build", "artifact": COMMIT_A}))
        self.start("review-a", "review-a-1")
        self.report(result("review-a", "review-a-1", "review-a-out", COMMIT_A, review_verdict="approved",
                           checks={"check": {"status": "failed", "evidence": "test failed"}}))
        with self.assertRaisesRegex(ValueError, "unverified: check"):
            self.accept("review-a", "review-a-1")

    def test_cancel_retry_and_late_events_preserve_workspace(self):
        with tempfile.TemporaryDirectory(prefix="orchestrator-recovery-") as tmp:
            marker = Path(tmp) / "unfinished.rs"
            marker.write_text("partial edit")
            self.plan("build", plan(workspace=tmp))
            self.start("build", "build-1")
            self.apply(event("reminder_recorded", "schedule-1", task_id="build", attempt_id="build-1",
                             schedule_id="timer-1"))
            self.apply(event("close_attempt", "stop-1", task_id="build", attempt_id="build-1",
                             outcome="cancelled", evidence="T3 confirmed stopped"))
            self.apply(event("reopen_task", "retry-1", task_id="build", cause="retry",
                             evidence="Partial changes checked and previous run stopped"))
            with self.assertRaisesRegex(ValueError, "previous dispatch target"):
                self.prepare("build", "wrong-target", {**TARGET, "model": "gpt-5.4-mini"})
            self.start("build", "build-2")
            self.apply(event("deadline_reached", "late-timer", task_id="build", attempt_id="build-1",
                             schedule_id="timer-1"))
            self.report(result("build", "build-1", "late-result", COMMIT_A))
            self.assertEqual(self.state["tasks"]["build"]["phase"], "running")
            self.assertFalse(overview(self.state)["tasks"][0]["deadline_reached"])
            self.assertEqual(self.state["tasks"]["build"]["attempts"]["build-1"]["late_results"], ["late-result"])
            self.assertEqual(marker.read_text(), "partial edit")
            self.apply(event("close_attempt", "stop-2", task_id="build", attempt_id="build-2",
                             outcome="failed", evidence="T3 returned failure"))
            with self.assertRaisesRegex(ValueError, "retry already used"):
                self.apply(event("reopen_task", "retry-2", task_id="build", cause="retry", evidence="same error"))

    def test_acceptance_and_notice_share_one_transition(self):
        self.plan("build", plan())
        self.start("build", "build-1")
        self.report(result("build", "build-1", "build-out", COMMIT_A))
        notice = message("notice", "done", {"status": "accepted", "summary": "Complete",
                                          "references": ["artifact:verification"]}, task_id="build")
        change = self.apply(event("accept_task", "accept", task_id="build", attempt_id="build-1",
                                  evidence="Checked commit and test results"),
                            event("queue", message=notice, client_request_id="notify-done"))
        self.assertEqual(change["value"]["tasks"]["build"]["phase"], "accepted")
        self.assertEqual(change["value"]["outbox"]["done"]["message"], notice)

    def test_old_reviewer_report_cannot_accept_replaced_subject(self):
        self.plan("build", plan(require_review=True))
        self.start("build", "build-1")
        self.report(result("build", "build-1", "out-a", COMMIT_A))
        self.plan("review", plan("reviewer", review_of={"task_id": "build", "artifact": COMMIT_A}))
        self.start("review", "review-1")
        self.apply(event("reopen_task", "new-version", task_id="build", cause="rework", evidence="Update requested"))
        self.start("build", "build-2")
        self.report(result("build", "build-2", "out-b", COMMIT_B))
        self.report(result("review", "review-1", "old-review", COMMIT_A, review_verdict="approved"))
        with self.assertRaisesRegex(ValueError, "subject has been replaced"):
            self.accept("review", "review-1")
        self.assertEqual(self.state["tasks"]["build"]["phase"], "awaiting_acceptance")

    def test_interleaved_outputs_wait_only_for_their_own_review_group(self):
        self.plan("build", plan(require_review=True))
        self.plan("independent", plan("helper"))
        self.start("build", "build-1")
        self.report(result("build", "build-1", "candidate", COMMIT_A))
        self.start("independent", "other-1")
        for reviewer in ("review-fast", "review-slow"):
            self.plan(reviewer, plan("reviewer", review_of={"task_id": "build", "artifact": COMMIT_A}))
        self.apply(event("register_review_group", "gate", task_id="build", attempt_id="build-1",
                         review_task_ids=["review-fast", "review-slow"]))
        for reviewer in ("review-fast", "review-slow"):
            self.start(reviewer, reviewer + "-1")
        self.report(result("review-fast", "review-fast-1", "fast-out", COMMIT_A, review_verdict="approved"))
        self.accept("review-fast", "review-fast-1")
        self.report(result("independent", "other-1", "other-out"))
        self.accept("independent", "other-1")
        with self.assertRaisesRegex(ValueError, "from review-slow"):
            self.accept("build", "build-1", review_task_id="review-fast")
        self.report(result("review-slow", "review-slow-1", "slow-out", COMMIT_A, review_verdict="approved"))
        self.accept("review-slow", "review-slow-1")
        self.accept("build", "build-1")
        self.assertEqual(self.state["tasks"]["independent"]["phase"], "accepted")
        self.assertEqual(self.state["tasks"]["build"]["phase"], "accepted")

    def test_controls_respect_authorization_and_exact_decision(self):
        with self.assertRaisesRegex(ValueError, "actions exceed"):
            self.plan("too-broad", plan(allowed_actions=["deploy"]))
        self.plan("build", plan())
        notice = message("notice", "question", {"status": "needs_input", "summary": "Blocked",
                                              "question": "Use the schema from commit A?", "references": []},
                         task_id="build")
        self.apply(event("queue", message=notice, client_request_id="notify-question"))
        answer = message("control", "answer", {"action": "answer", "summary": "Use A",
                                              "source": "owner-answer", "reply_to": "question"},
                         task_id="build")
        with self.assertRaisesRegex(ValueError, "come from Interactive"):
            self.apply(event("receive", message=answer, source_thread_id="different-thread"))
        self.apply(event("receive", message=answer, source_thread_id=WORKFLOW))
        self.assertEqual(self.state["decisions"]["question"]["answered_by"], "answer")
        self.assertFalse(self.apply(event("receive", message=answer, source_thread_id=WORKFLOW))["changed"])
        self.start("build", "build-1")
        cancel = message("control", "cancel", {"action": "cancel", "summary": "Stop work",
                                              "source": "owner-cancel"}, task_id="build")
        self.apply(event("receive", message=cancel, source_thread_id=WORKFLOW))
        self.assertEqual(self.state["tasks"]["build"]["phase"], "running")
        self.report(result("build", "build-1", "result-after-cancel", COMMIT_A))
        self.assertEqual(self.state["tasks"]["build"]["phase"], "cancelled")

    def test_amendment_rework_and_resolve_respects_explicit_pause(self):
        self.plan("build", plan())
        self.start("build", "build-1")
        amend = message("control", "amend-1", {"action": "amend", "summary": "Narrow scope",
                                               "source": "owner-amend"}, task_id="build")
        self.apply(event("receive", message=amend, source_thread_id=WORKFLOW))
        self.assertTrue(self.state["tasks"]["build"]["paused"])
        self.apply(event("close_attempt", "stop-obsolete", task_id="build", attempt_id="build-1",
                         outcome="cancelled", evidence="Stopped obsolete attempt for amendment"))
        # Reopening a cancelled attempt for rework does not consume automatic retry quota.
        self.apply(event("reopen_task", "rework-1", task_id="build", cause="rework",
                         evidence="Apply amend-1"))
        self.assertEqual(self.state["tasks"]["build"]["retry_count"], 0)
        self.apply(event("plan_task", "replan-build", task_id="build", plan=plan(goal="Narrowed scope")))
        self.assertFalse(overview(self.state)["tasks"][0]["ready"])
        self.apply(event("resolve_amendment", "resolved-1", task_id="build",
                         control_id="amend-1", evidence="Replanned build for narrowed scope"))
        self.assertFalse(self.state["tasks"]["build"]["paused"])
        self.assertTrue(overview(self.state)["tasks"][0]["ready"])

        # Explicit pause stays active even after resolving a concurrent amendment.
        pause = message("control", "pause-1", {"action": "pause", "summary": "Hold",
                                               "source": "owner-pause"}, task_id="build")
        amend2 = message("control", "amend-2", {"action": "amend", "summary": "Another tweak",
                                                "source": "owner-amend-2"}, task_id="build")
        self.apply(
            event("receive", message=pause, source_thread_id=WORKFLOW),
            event("receive", message=amend2, source_thread_id=WORKFLOW),
        )
        self.apply(event("resolve_amendment", "resolved-2", task_id="build",
                         control_id="amend-2", evidence="Tweaked plan"))
        self.assertTrue(self.state["tasks"]["build"]["paused"])
        resume = message("control", "resume-1", {"action": "resume", "summary": "Go",
                                                 "source": "owner-resume"}, task_id="build")
        self.apply(event("receive", message=resume, source_thread_id=WORKFLOW))
        self.assertFalse(self.state["tasks"]["build"]["paused"])

    def test_outbox_aborted_and_reminder_cleared_events(self):
        self.plan("build", plan())
        self.start("build", "build-1")
        self.apply(event("reminder_recorded", "rem-1", task_id="build", attempt_id="build-1",
                         schedule_id="sched-1"))
        self.apply(event("reminder_cleared", "rem-clear-1", task_id="build", attempt_id="build-1",
                         schedule_id="sched-1", evidence="Deleted via delete_scheduled_task"))
        self.assertNotIn("schedule_id", self.state["tasks"]["build"]["attempts"]["build-1"])
        self.apply(event("deadline_reached", "late-rem", task_id="build", attempt_id="build-1",
                         schedule_id="sched-1"))
        self.assertFalse(overview(self.state)["tasks"][0]["deadline_reached"])

        notice = message("notice", "q-1", {"status": "needs_input", "summary": "Need input",
                                           "question": "Proceed?", "references": []}, task_id="build")
        self.apply(event("queue", message=notice, client_request_id="notify-q1"))
        self.assertIn("q-1", self.state["decisions"])
        self.apply(event("outbox_aborted", "abort-q1", message_id="q-1",
                         client_request_id="notify-q1", evidence="Question resolved locally"))
        self.assertNotIn("q-1", self.state["outbox"])
        self.assertNotIn("q-1", self.state["decisions"])

        # Route abort requires clearing an unconfirmed launch first; replacement launch accepts a control.
        route_state = apply("route", WORKFLOW, None, [
            event("queue", message=request(), client_request_id="launch-1", deadline=DEADLINE),
            event("launch_prepared", "prep-1", message_id="req-1"),
        ])["value"]
        with self.assertRaisesRegex(ValueError, "Clear the prepared launch"):
            apply("route", WORKFLOW, route_state, [
                event("outbox_aborted", "abort-req-1", message_id="req-1",
                      client_request_id="launch-1", evidence="Launch failed"),
            ])
        route_state = apply("route", WORKFLOW, route_state, [
            event("launch_cleared", "clear-1", client_request_id="launch-1", evidence="Delegate error"),
            event("outbox_aborted", "abort-req-1", message_id="req-1",
                  client_request_id="launch-1", evidence="User withdrew request"),
        ])["value"]
        self.assertEqual(route_state["outbox"], {})
        self.assertIsNone(route_state["binding"])

        ctrl = message("control", "ctrl-1", {"action": "resume", "summary": "Resume",
                                             "source": "owner-resume"}, task_id="build")
        route_state = apply("route", WORKFLOW, route_state, [
            event("queue", message=ctrl, client_request_id="launch-2", deadline=DEADLINE),
            event("launch_prepared", "prep-2", message_id="ctrl-1"),
            event("launch_receipt", "rcpt-2", client_request_id="launch-2",
                  child_thread_id=ORCHESTRATOR, task_id="native-2", link="t3-thread://child-2"),
            event("route_reminder_recorded", "rrem-1", message_id="ctrl-1", schedule_id="rsched-1"),
            event("route_reminder_cleared", "rrem-clear-1", message_id="ctrl-1",
                  schedule_id="rsched-1", evidence="Deleted reminder"),
        ])["value"]
        self.assertEqual(route_state["outbox"], {})
        self.assertNotIn("schedule_id", route_state["supervision"]["ctrl-1"])

    def test_write_path_conflicts_gate_same_workspace_and_allow_disjoint_or_isolated(self):
        ws = "/tmp/t3-test/example-worktree"
        self.plan("writer-a", plan(workspace=ws, write_paths=["cpp/src/filesystem"]))
        self.plan("writer-overlap", plan(workspace=ws, write_paths=[ws + "/cpp/src/filesystem/storage.cpp"]))
        self.plan("writer-disjoint", plan(workspace=ws, write_paths=["cpp/test"]))
        self.plan("reader", plan("researcher", workspace=ws, write_paths=[]))
        self.plan("writer-other-ws", plan(workspace="/tmp/t3-test/other-wt", write_paths=["cpp/src/filesystem"]))

        self.start("writer-a", "a-1")
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertFalse(by_id["writer-overlap"]["ready"])
        self.assertEqual(by_id["writer-overlap"]["write_conflicts"], ["writer-a"])
        self.assertTrue(by_id["writer-disjoint"]["ready"])
        self.assertTrue(by_id["reader"]["ready"])
        self.assertTrue(by_id["writer-other-ws"]["ready"])
        with self.assertRaisesRegex(ValueError, "write_paths conflict.*writer-a"):
            self.prepare("writer-overlap", "ov-1")

        # Disjoint writer, reader, and isolated-workspace writer can dispatch concurrently.
        self.start("writer-disjoint", "d-1")
        self.start("reader", "r-1")
        self.start("writer-other-ws", "o-1")

        # Conflict persists while writer-a is awaiting acceptance, and clears once accepted.
        self.report(result("writer-a", "a-1", "a-out", COMMIT_A))
        with self.assertRaisesRegex(ValueError, "write_paths conflict.*writer-a"):
            self.prepare("writer-overlap", "ov-2")
        self.accept("writer-a", "a-1")
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertTrue(by_id["writer-overlap"]["ready"])
        self.assertEqual(by_id["writer-overlap"]["write_conflicts"], [])
        self.start("writer-overlap", "ov-3")

        # Isolated actual workspace recorded on dispatch_receipt avoids false conflict on the planned workspace.
        self.plan("isolated-a", plan(workspace=ws, write_paths=["docs"]))
        self.plan("isolated-b", plan(workspace=ws, write_paths=["docs/guide.md"]))
        self.prepare("isolated-a", "ia-1")
        self.apply(event("dispatch_receipt", "rcpt-ia-1", task_id="isolated-a", attempt_id="ia-1",
                         client_request_id="send-ia-1", task_id_at_t3="t3-ia-1",
                         child_thread_id="child-ia-1", link="t3-thread://child-ia-1",
                         workspace="/tmp/t3-test/worktree-ia"))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertTrue(by_id["isolated-b"]["ready"])

    def test_upstream_failure_and_cancellation_propagate_and_recover(self):
        self.plan("a", plan(write_paths=["a"]))
        self.plan("b", plan(write_paths=["b"], depends_on=["a"]))
        self.plan("c", plan(write_paths=["c"], depends_on=["b"]))

        # Transient failure propagates blocked to b and c, but not terminal yet.
        self.start("a", "a-1")
        self.apply(event("close_attempt", "fail-a1", task_id="a", attempt_id="a-1",
                         outcome="failed", evidence="transient error"))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertEqual(by_id["b"]["phase"], "blocked")
        self.assertEqual(by_id["b"]["upstream_blocked_by"], ["a"])
        self.assertFalse(by_id["b"]["upstream_terminal"])
        self.assertEqual(by_id["c"]["phase"], "blocked")
        self.assertEqual(by_id["c"]["upstream_blocked_by"], ["b"])
        with self.assertRaisesRegex(ValueError, "terminally failed or cancelled"):
            self.apply(event("cancel_blocked_task", "early-cancel-b", task_id="b", evidence="too early"))
        with self.assertRaisesRegex(ValueError, "unblock automatically"):
            self.apply(event("reopen_task", "manual-unblock-b", task_id="b", cause="unblocked", evidence="no"))

        # Retrying a automatically restores b and c to pending.
        self.apply(event("reopen_task", "retry-a", task_id="a", cause="retry", evidence="retry transient"))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertEqual(by_id["b"]["phase"], "pending")
        self.assertEqual(by_id["b"]["upstream_blocked_by"], [])
        self.assertEqual(by_id["c"]["phase"], "pending")

        # Second failure exhausts retry quota -> upstream_terminal becomes True; replanning b unblocks b and c.
        self.start("a", "a-2")
        self.apply(event("close_attempt", "fail-a2", task_id="a", attempt_id="a-2",
                         outcome="failed", evidence="permanent error"))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertTrue(by_id["b"]["upstream_terminal"])
        self.assertTrue(by_id["c"]["upstream_terminal"])

        self.apply(event("plan_task", "replan-b", task_id="b", plan=plan(write_paths=["b"], depends_on=[])))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertEqual(by_id["b"]["phase"], "pending")
        self.assertTrue(by_id["b"]["ready"])
        self.assertEqual(by_id["c"]["phase"], "pending")

        # Terminal cancellation of b lets Orchestrator cascade-cancel c.
        cancel_b = message("control", "cancel-b", {"action": "cancel", "summary": "Drop b",
                                                   "source": "owner-cancel"}, task_id="b")
        self.apply(event("receive", message=cancel_b, source_thread_id=WORKFLOW))
        by_id = {t["task_id"]: t for t in overview(self.state)["tasks"]}
        self.assertEqual(by_id["b"]["phase"], "cancelled")
        self.assertEqual(by_id["c"]["phase"], "blocked")
        self.assertTrue(by_id["c"]["upstream_terminal"])
        self.apply(event("cancel_blocked_task", "cancel-c", task_id="c", evidence="Upstream b cancelled"))
        self.assertEqual(self.state["tasks"]["c"]["phase"], "cancelled")
        self.assertEqual(self.state["tasks"]["c"]["cancel_evidence"], "Upstream b cancelled")

    def test_rework_circuit_breaker_and_stop_loss_user_reply(self):
        self.plan("build", plan())
        self.start("build", "build-1")
        self.report(result("build", "build-1", "out-1", COMMIT_A))

        # Two automatic rework rounds are permitted.
        self.apply(event("reopen_task", "rework-1", task_id="build", cause="rework", evidence="review-1"))
        self.start("build", "build-2")
        self.report(result("build", "build-2", "out-2", COMMIT_B))
        self.apply(event("reopen_task", "rework-2", task_id="build", cause="rework", evidence="review-2"))
        self.start("build", "build-3")
        self.report(result("build", "build-3", "out-3", COMMIT_A))
        summary = overview(self.state)["tasks"][0]
        self.assertEqual(summary["rework_count"], 2)
        self.assertEqual(summary["rework_limit"], 2)
        self.assertFalse(summary["awaiting_user_direction"])

        # Third automatic rework is blocked by the hard circuit breaker.
        with self.assertRaisesRegex(ValueError, "Rework budget exhausted"):
            self.apply(event("reopen_task", "rework-3", task_id="build", cause="rework", evidence="review-3"))

        # stop_loss notices must use needs_input and include created_at.
        bad_status = message("notice", "sl-bad-1", {
            "status": "blocked", "stop_loss": True, "created_at": "2026-11-26T12:33:00Z",
            "summary": "Blocked", "references": [],
        }, task_id="build")
        with self.assertRaisesRegex(ValueError, "needs_input"):
            self.apply(event("queue", message=bad_status, client_request_id="notify-sl-bad-1"))

        bad_missing_ts = message("notice", "sl-bad-2", {
            "status": "needs_input", "stop_loss": True, "question": "Simplify?",
            "summary": "Stopped", "references": [],
        }, task_id="build")
        with self.assertRaisesRegex(ValueError, "created_at"):
            self.apply(event("queue", message=bad_missing_ts, client_request_id="notify-sl-bad-2"))

        # Aborting an undelivered stop_loss notice clears the stop_loss pause cleanly.
        aborted_notice = message("notice", "sl-abort", {
            "status": "needs_input", "stop_loss": True, "created_at": "2026-11-26T12:30:00Z",
            "summary": "Draft stop-loss", "question": "Draft?", "references": [],
        }, task_id="build")
        self.apply(event("queue", message=aborted_notice, client_request_id="notify-sl-abort"))
        self.assertTrue(overview(self.state)["tasks"][0]["awaiting_user_direction"])
        self.apply(event("outbox_aborted", "abort-sl", message_id="sl-abort",
                         client_request_id="notify-sl-abort", evidence="Superseded"))
        self.assertFalse(overview(self.state)["tasks"][0]["awaiting_user_direction"])
        self.assertFalse(self.state["tasks"]["build"]["paused"])

        # Queue the real stop_loss notice: pauses task and blocks resume, accept, reopen, and amend-unpause.
        stop_loss = message("notice", "sl-1", {
            "status": "needs_input", "stop_loss": True, "created_at": "2026-11-26T12:33:00Z",
            "summary": "Same mechanism failed twice", "question": "Simplify design or cancel?",
            "references": ["artifact:review"],
        }, task_id="build")
        self.apply(event("queue", message=stop_loss, client_request_id="notify-sl-1"))
        self.assertTrue(self.state["tasks"]["build"]["paused"])
        self.assertTrue(overview(self.state)["tasks"][0]["awaiting_user_direction"])

        with self.assertRaisesRegex(ValueError, "awaiting user direction"):
            self.apply(event("reopen_task", "rework-blocked", task_id="build", cause="rework", evidence="no"))
        with self.assertRaisesRegex(ValueError, "unpaused delivery"):
            self.accept("build", "build-3")
        with self.assertRaisesRegex(ValueError, "stop-loss circuit breaker"):
            self.apply(event("receive", message=message("control", "try-resume", {
                "action": "resume", "summary": "Resume anyway", "source": "existing-auth",
            }, task_id="build"), source_thread_id=WORKFLOW))

        # Resolving a concurrent amendment must not clear the stop_loss pause.
        self.apply(event("receive", message=message("control", "amend-sl", {
            "action": "amend", "summary": "Narrow scope", "source": "owner",
        }, task_id="build"), source_thread_id=WORKFLOW))
        self.apply(event("resolve_amendment", "res-amend-sl", task_id="build",
                         control_id="amend-sl", evidence="Noted"))
        self.assertTrue(self.state["tasks"]["build"]["paused"])

        # Answering without user_reply or with a stale user_reply is rejected.
        with self.assertRaisesRegex(ValueError, "requires user_reply"):
            self.apply(event("receive", message=message("control", "ans-no-user", {
                "action": "answer", "reply_to": "sl-1", "summary": "Auto-continue",
                "source": "existing-auth",
            }, task_id="build"), source_thread_id=WORKFLOW))

        with self.assertRaisesRegex(ValueError, "newer than the stop-loss notice"):
            self.apply(event("receive", message=message("control", "ans-stale", {
                "action": "answer", "reply_to": "sl-1", "summary": "Reuse old turn",
                "source": "old-turn",
                "user_reply": {"message_id": "user-msg-old", "timestamp": "2026-11-26T12:33:00Z"},
            }, task_id="build"), source_thread_id=WORKFLOW))

        # Answering with a fresh user_reply clears stop_loss, unpauses, and resets rework budget.
        self.apply(event("receive", message=message("control", "ans-fresh", {
            "action": "answer", "reply_to": "sl-1", "summary": "Simplify ownership model",
            "source": "t3-thread://workflow#user-msg-1",
            "user_reply": {"message_id": "user-msg-1", "timestamp": "2026-11-26T12:40:00Z"},
        }, task_id="build"), source_thread_id=WORKFLOW))
        summary = overview(self.state)["tasks"][0]
        self.assertFalse(summary["awaiting_user_direction"])
        self.assertFalse(summary["paused"])
        self.assertEqual(summary["rework_count"], 0)

        # Reopening for rework now succeeds with fresh budget.
        self.apply(event("reopen_task", "rework-after-user", task_id="build",
                         cause="rework", evidence="User chose simplification"))
        self.start("build", "build-4")
        self.report(result("build", "build-4", "out-4", COMMIT_B))

        # A second stop_loss cannot reuse user-msg-1 (either with its old timestamp or a spoofed one).
        stop_loss_2 = message("notice", "sl-2", {
            "status": "needs_input", "stop_loss": True, "created_at": "2026-11-26T13:00:00Z",
            "summary": "Regression found", "question": "Cancel?", "references": [],
        }, task_id="build")
        self.apply(event("queue", message=stop_loss_2, client_request_id="notify-sl-2"))
        with self.assertRaisesRegex(ValueError, "newer than the stop-loss notice"):
            self.apply(event("receive", message=message("control", "ans-replay-old", {
                "action": "answer", "reply_to": "sl-2", "summary": "Replay",
                "source": "old", "user_reply": {"message_id": "user-msg-1", "timestamp": "2026-11-26T12:40:00Z"},
            }, task_id="build"), source_thread_id=WORKFLOW))
        with self.assertRaisesRegex(ValueError, "Conflicting timestamp"):
            self.apply(event("receive", message=message("control", "ans-replay-spoof", {
                "action": "answer", "reply_to": "sl-2", "summary": "Spoof",
                "source": "spoof", "user_reply": {"message_id": "user-msg-1", "timestamp": "2026-11-26T13:05:00Z"},
            }, task_id="build"), source_thread_id=WORKFLOW))

        # Legacy tasks without rework_count infer count from attempts and retry_count.
        legacy = copy.deepcopy(self.state)
        del legacy["tasks"]["build"]["rework_count"]
        legacy["tasks"]["build"].pop("stop_loss", None)
        legacy["tasks"]["build"]["paused"] = False
        with self.assertRaisesRegex(ValueError, "Rework budget exhausted"):
            apply("ledger", WORKFLOW, legacy, [
                event("reopen_task", "legacy-rework", task_id="build", cause="rework", evidence="too many"),
            ])

    def test_route_enforces_stop_loss_user_reply_and_blocks_resume(self):
        route = apply("route", WORKFLOW, None, [
            event("queue", message=request(), client_request_id="launch-1", deadline=DEADLINE),
            event("launch_prepared", "prep-1", message_id="req-1"),
            event("launch_receipt", "rcpt-1", client_request_id="launch-1",
                  child_thread_id=ORCHESTRATOR, task_id="native-1", link="t3-thread://orch"),
        ])["value"]
        stop_loss = message("notice", "sl-route-1", {
            "status": "needs_input", "stop_loss": True, "created_at": "2026-11-26T12:33:00Z",
            "summary": "Stop-loss triggered", "question": "Proceed or simplify?", "references": [],
        }, task_id="build")
        route = apply("route", WORKFLOW, route, [
            event("receive", message=stop_loss, source_thread_id=ORCHESTRATOR),
        ])["value"]

        with self.assertRaisesRegex(ValueError, "requires user_reply"):
            apply("route", WORKFLOW, route, [event("queue", message=message("control", "ctrl-no-user", {
                "action": "answer", "reply_to": "sl-route-1", "summary": "Auto", "source": "auth",
            }, task_id="build"), client_request_id="send-no-user")])

        with self.assertRaisesRegex(ValueError, "newer than the stop-loss notice"):
            apply("route", WORKFLOW, route, [event("queue", message=message("control", "ctrl-stale", {
                "action": "answer", "reply_to": "sl-route-1", "summary": "Stale", "source": "old",
                "user_reply": {"message_id": "u-old", "timestamp": "2026-11-26T12:30:00Z"},
            }, task_id="build"), client_request_id="send-stale")])

        with self.assertRaisesRegex(ValueError, "stop-loss circuit breaker"):
            apply("route", WORKFLOW, route, [event("queue", message=message("control", "ctrl-resume", {
                "action": "resume", "summary": "Bypass", "source": "auth",
            }, task_id="build"), client_request_id="send-resume")])

        answered = apply("route", WORKFLOW, route, [event("queue", message=message("control", "ctrl-fresh", {
            "action": "answer", "reply_to": "sl-route-1", "summary": "User chose simplify",
            "source": "t3-thread://workflow#u-fresh",
            "user_reply": {"message_id": "u-fresh", "timestamp": "2026-11-26T12:45:00Z"},
        }, task_id="build"), client_request_id="send-fresh")])["value"]
        self.assertEqual(answered["answered_stop_loss"]["sl-route-1"], "ctrl-fresh")

        # Aborting the queued answer restores the resume block on route.
        aborted = apply("route", WORKFLOW, answered, [
            event("outbox_aborted", "abort-ans", message_id="ctrl-fresh",
                  client_request_id="send-fresh", evidence="Send cancelled"),
        ])["value"]
        with self.assertRaisesRegex(ValueError, "stop-loss circuit breaker"):
            apply("route", WORKFLOW, aborted, [event("queue", message=message("control", "ctrl-resume-2", {
                "action": "resume", "summary": "Bypass after abort", "source": "auth",
            }, task_id="build"), client_request_id="send-resume-2")])


class RouteTests(unittest.TestCase):
    def test_fresh_process_recovers_route_and_ledger_from_sqlite(self):
        store = SKILL / "scripts" / "state.py"
        if not store.is_file():
            self.skipTest("local SQLite state tool is not available in the draft")

        reducer = [sys.executable, "-B", str(SKILL / "scripts" / "workflow.py")]
        with tempfile.TemporaryDirectory(prefix="orchestrator-state-") as tmp:
            env = {**os.environ, "ARTIFACT_ROOT": tmp}

            def run(command, args, ok=True):
                process = subprocess.run(command, input=json.dumps(args), text=True, capture_output=True, env=env)
                self.assertEqual(process.returncode == 0, ok, process.stderr)
                return json.loads(process.stdout if ok else process.stderr)

            state_tool = [sys.executable, "-B", str(store), "--tool", "t3_workflow_state"]
            inbox_tool = [sys.executable, "-B", str(store), "--tool", "t3_workflow_inbox"]
            lifecycle_tool = [sys.executable, "-B", str(store), "--tool", "t3_workflow_lifecycle"]
            scope = {"artifact_project": "test-project", "thread_id": WORKFLOW, "slot": "route"}
            operation = {"action": "apply", "slot": "route", "workflow_id": WORKFLOW, "generation": 1}
            req_gen1 = {**request(), "generation": 1}
            start = [
                event("queue", message=req_gen1, client_request_id="req-1-launch", deadline=DEADLINE),
                event("launch_prepared", "launch-1", message_id="req-1"),
            ]
            first = run(reducer, {**operation, "value": None, "events": start})
            unregistered = run(state_tool, {**scope, "action": "put", "expected_revision": 0, "value": first["value"]}, ok=False)
            self.assertIn("Register this workflow", unregistered["error"])

            run(lifecycle_tool, {
                "artifact_project": "test-project",
                "action": "register",
                "thread": {
                    "threadId": WORKFLOW,
                    "projectId": "proj-1",
                    "settled": False,
                    "link": "t3-thread://" + WORKFLOW,
                },
            })
            bad_schema = run(state_tool, {
                **scope, "action": "put", "generation": 1, "expected_revision": 0,
                "value": {"version": 1, "workflow_id": WORKFLOW, "slot": "route", "generation": 1},
            }, ok=False)
            self.assertIn("schema", bad_schema["error"])

            run(state_tool, {**scope, "action": "put", "generation": 1, "expected_revision": 0, "value": first["value"]})
            restored = run(state_tool, {**scope, "action": "get"})
            self.assertEqual(restored["value"]["binding"]["client_request_id"], "req-1-launch")
            self.assertFalse(run(reducer, {**operation, "value": restored["value"], "events": start})["changed"])
            receipt = event("launch_receipt", "observed-1", client_request_id="req-1-launch",
                            child_thread_id=ORCHESTRATOR, task_id="native-1", link="t3-thread://child")
            second = run(reducer, {**operation, "value": restored["value"], "events": [receipt]})
            run(state_tool, {**scope, "action": "put", "generation": 1, "expected_revision": restored["revision"], "value": second["value"]})
            stale = run(state_tool, {**scope, "action": "put", "generation": 1, "expected_revision": 1, "value": first["value"]}, ok=False)
            self.assertIn("revision conflict", stale["error"])
            latest = run(state_tool, {**scope, "action": "get"})["value"]
            self.assertEqual(latest["binding"]["child_thread_id"], ORCHESTRATOR)
            self.assertFalse(latest["outbox"])
            self.assertEqual(latest["supervision"]["req-1"]["task_id_at_t3"], "native-1")
            other = run(state_tool, {**scope, "action": "get", "thread_id": "new-t3-thread"})
            self.assertIsNone(other["value"])

            run(inbox_tool, {
                "artifact_project": "test-project", "action": "enqueue",
                "thread_id": WORKFLOW, "generation": 1,
                "message": req_gen1, "source_thread_id": WORKFLOW,
            })
            ledger_scope = {**scope, "slot": "ledger"}
            before_ledger = run(state_tool, {**ledger_scope, "action": "get"})
            intake = event("receive", message=req_gen1, source_thread_id=WORKFLOW)
            ledger = run(reducer, {**operation, "slot": "ledger", "value": None, "events": [intake]})
            run(state_tool, {
                **ledger_scope, "action": "put", "generation": 1, "expected_revision": 0,
                "inbox_watermark": before_ledger["inbox_watermark"],
                "consumed_messages": ["req-1"], "value": ledger["value"],
            })
            ledger_state = run(state_tool, {**ledger_scope, "action": "get"})
            self.assertEqual(ledger_state["value"]["requests"]["req-1"], req_gen1)
            replay = run(reducer, {**operation, "slot": "ledger", "value": ledger_state["value"], "events": [intake]})
            self.assertFalse(replay["changed"])
