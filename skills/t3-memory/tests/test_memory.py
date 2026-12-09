import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))

from memory import invoke


PROJECT = "example-project"


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="t3-memory-test-")
        self.addCleanup(temp.cleanup)
        self.artifact_root = Path(temp.name) / "artifact"
        self.artifact_root.mkdir()

    def mem(self, action, *, project=PROJECT, **args):
        return invoke(self.artifact_root, {"action": action, "artifact_project": project, **args})

    def test_note_page_lifecycle_and_validation(self):
        # Empty/missing DB reads succeed without creating files.
        idx = self.mem("index")
        self.assertEqual(idx["entries"], [])
        self.assertFalse(idx["truncated"])
        self.assertEqual(idx["counts"]["active"], 0)
        self.assertFalse((self.artifact_root / PROJECT / "memory.sqlite3").exists())

        # Default scope="project", kind="note", status="candidate", pinned=False.
        created = self.mem(
            "note",
            id="note-1",
            title="Use dev container for unit tests",
            topic="testing",
            body="Always run make test inside the dev container.",
            tags=["Container", "testing", "container"],
            sources=["thread://1"],
        )
        entry = created["entry"]
        self.assertEqual(entry["kind"], "note")
        self.assertEqual(entry["scope"], "project")
        self.assertEqual(entry["status"], "candidate")
        self.assertFalse(entry["pinned"])
        self.assertEqual(entry["tags"], ["Container", "testing"])
        self.assertEqual(entry["links"], [])
        self.assertIsNone(entry["superseded_by"])
        self.assertIsNone(entry["retire_reason"])

        # Matching retry returns reused=True.
        retry = self.mem(
            "note",
            id="note-1",
            title="Use dev container for unit tests",
            topic="testing",
            body="Always run make test inside the dev container.",
            tags=["Container", "testing"],
            sources=["thread://1"],
        )
        self.assertTrue(retry["reused"])
        self.assertEqual(retry["entry"], entry)

        # Self-link and invalid retire metadata rejected.
        with self.assertRaisesRegex(ValueError, "link to itself"):
            self.mem("revise", id="note-1", expected_revision=1, links=["note-1"])
        with self.assertRaisesRegex(ValueError, "only valid for retired"):
            self.mem("revise", id="note-1", expected_revision=1, retire_reason="premature")

        # Direct creation of a verified L3 page.
        page = self.mem(
            "note",
            id="testing-map",
            kind="page",
            title="Testing environment map",
            topic="testing",
            body="Compressed map of build and test practices.",
            links=["note-1"],
            sources=["thread://1"],
            status="verified",
        )["entry"]
        self.assertEqual(page["kind"], "page")
        self.assertEqual(page["status"], "verified")

        # Retire note-1 with superseded_by and retire_reason, then un-retire auto-clears them.
        retired = self.mem(
            "revise",
            id="note-1",
            expected_revision=1,
            status="retired",
            superseded_by="testing-map",
            retire_reason="Absorbed into testing-map",
        )["entry"]
        self.assertEqual(retired["status"], "retired")
        self.assertEqual(retired["superseded_by"], "testing-map")
        self.assertEqual(retired["retire_reason"], "Absorbed into testing-map")

        restored = self.mem("revise", id="note-1", expected_revision=2, status="verified")["entry"]
        self.assertEqual(restored["status"], "verified")
        self.assertIsNone(restored["superseded_by"])
        self.assertIsNone(restored["retire_reason"])

    def test_index_budget_and_priority(self):
        # Unverified candidate note should not appear in L4 index.
        self.mem("note", id="cand", title="Candidate", topic="misc", body="Draft", sources=["s1"])
        # Verified note (not pinned) should not appear in L4 index.
        self.mem("note", id="vnote", title="Verified note", topic="misc", body="Detail", sources=["s1"])
        self.mem("revise", id="vnote", expected_revision=1, status="verified")
        # Pinned verified note and verified project pages should appear in L4 index (pinned first).
        self.mem("note", id="rule-1", title="Core rule", topic="rules", body="Never break ABI", sources=["s1"])
        self.mem("revise", id="rule-1", expected_revision=1, status="verified", pinned=True)
        for i in range(4):
            self.mem(
                "note",
                id=f"page-{i}",
                kind="page",
                title=f"Topic map {i} " + ("x" * 60),
                topic=f"topic-{i}",
                body="Summary map",
                sources=["s1"],
                status="verified",
            )

        full = self.mem("index")
        self.assertEqual(full["entries"][0]["id"], "rule-1")
        self.assertEqual(len(full["entries"]), 5)
        self.assertFalse(full["truncated"])
        self.assertEqual(full["counts"]["pinned"], 1)
        self.assertEqual(full["counts"]["pages"], 4)
        self.assertEqual(full["counts"]["candidates"], 1)

        # Truncation by max_entries and max_chars.
        by_count = self.mem("index", max_entries=2)
        self.assertEqual(len(by_count["entries"]), 2)
        self.assertTrue(by_count["truncated"])
        self.assertEqual(by_count["total_eligible"], 5)

        by_chars = self.mem("index", max_chars=260)
        self.assertTrue(by_chars["truncated"])
        self.assertLess(len(by_chars["entries"]), 5)
        self.assertEqual(by_chars["entries"][0]["id"], "rule-1")

    def test_fts5_hybrid_search_chinese_english_ranking_and_filters(self):
        # Entry A: candidate note mentioning container in body only.
        self.mem(
            "note",
            id="note-body",
            title="General build advice",
            topic="build",
            body="You can use the development container with shared build cache and 乐观锁 checks.",
            sources=["s1"],
        )
        # Entry B: verified page with container in title & Chinese tags/body.
        self.mem(
            "note",
            id="page-container",
            kind="page",
            title="开发容器测试指南 (Dev container testing)",
            topic="testing",
            body="所有单元测试必须在开发容器内执行，避免宿主机依赖漂移。",
            tags=["容器", "docker", "ci"],
            sources=["s2"],
            status="verified",
        )
        # Entry C: verified note with Chinese/English content in storage topic.
        self.mem(
            "note",
            id="note-storage",
            title="SQLite 乐观锁与回滚日志",
            topic="storage",
            body="多库事务必须保持 rollback journal 模式，不能使用 WAL。",
            tags=["sqlite", "锁"],
            sources=["s3"],
        )
        self.mem("revise", id="note-storage", expected_revision=1, status="verified")
        # Entry D: retired entry.
        self.mem("note", id="old-container", title="Old container guide", topic="testing", body="Deprecated", sources=["s0"])
        self.mem("revise", id="old-container", expected_revision=1, status="retired", retire_reason="Replaced")

        # Reordered multi-keyword English query ranks verified page with title match first.
        res = self.mem("search", query="testing container")
        self.assertEqual(res["entries"][0]["id"], "page-container")
        self.assertNotIn("old-container", [e["id"] for e in res["entries"]])

        # Prefix matching & FTS reserved word safety ("not", "and", "or").
        res_prefix = self.mem("search", query="contain")
        self.assertIn("page-container", [e["id"] for e in res_prefix["entries"]])
        res_reserved = self.mem("search", query="container and not or")
        self.assertIn("page-container", [e["id"] for e in res_reserved["entries"]])

        # Chinese multi-keyword & reordered query.
        res_cn = self.mem("search", query="单元测试 容器")
        self.assertEqual([e["id"] for e in res_cn["entries"]], ["page-container"])

        # Mixed Chinese + English query.
        res_mix = self.mem("search", query="rollback 乐观锁")
        self.assertEqual([e["id"] for e in res_mix["entries"]], ["note-storage"])

        # Single CJK char fallback finds entries containing "锁".
        res_single = self.mem("search", query="锁")
        self.assertIn("note-storage", [e["id"] for e in res_single["entries"]])
        self.assertIn("note-body", [e["id"] for e in res_single["entries"]])

        # Mid-word substring fallback finds "container" from "tainer".
        res_sub = self.mem("search", query="tainer")
        self.assertIn("page-container", [e["id"] for e in res_sub["entries"]])

        # Structured filters on search.
        self.assertEqual(
            [e["id"] for e in self.mem("search", query="container", kind="note")["entries"]],
            ["note-body"],
        )
        self.assertEqual(
            [e["id"] for e in self.mem("search", query="container", tag="DOCKER")["entries"]],
            ["page-container"],
        )
        self.assertEqual(
            [e["id"] for e in self.mem("search", query="container", status="retired")["entries"]],
            ["old-container"],
        )

        # Mixed single-CJK + English query finds BOTH standalone "锁" and compound "乐观锁" entries.
        self.mem(
            "note",
            id="note-standalone-lock",
            title="Container 锁 guide",
            topic="build",
            body="Use container with standalone 锁 tag.",
            tags=["锁"],
            sources=["s4"],
        )
        res_mixed_single = self.mem("search", query="锁 container")
        mixed_ids = [e["id"] for e in res_mixed_single["entries"]]
        self.assertIn("note-standalone-lock", mixed_ids)
        self.assertIn("note-body", mixed_ids)

    def test_topics_list_and_link_navigation(self):
        self.mem("note", id="n1", title="Note 1", topic="storage", body="Body 1", tags=["db"], sources=["s1"])
        self.mem("note", id="n2", title="Note 2", topic="storage", body="Body 2", links=["p1"], sources=["s2"])
        self.mem(
            "note",
            id="p1",
            kind="page",
            title="Storage Map",
            topic="storage",
            body="Map body",
            links=["n1", "missing-id"],
            sources=["s1"],
            status="verified",
        )
        self.mem("note", id="retired-ref", title="Old ref", topic="other", body="Old", links=["p1"], sources=["s0"])
        self.mem("revise", id="retired-ref", expected_revision=1, status="retired", retire_reason="Obsolete")

        topics = self.mem("topics")["topics"]
        self.assertEqual(len(topics), 1)
        self.assertEqual(topics[0]["topic"], "storage")
        self.assertEqual(topics[0]["pages"], 1)
        self.assertEqual(topics[0]["notes"], 2)

        listed = self.mem("list", topic="STORAGE", limit=2, offset=0)
        self.assertEqual(listed["total"], 3)
        self.assertTrue(listed["has_more"])
        self.assertEqual(listed["entries"][0]["id"], "p1")
        self.assertNotIn("body", listed["entries"][0])
        self.assertNotIn("sources", listed["entries"][0])

        got = self.mem("get", id="p1")
        self.assertEqual([x["id"] for x in got["linked_entries"]], ["n1", "missing-id"])
        self.assertFalse(got["linked_entries"][0]["missing"])
        self.assertTrue(got["linked_entries"][1]["missing"])
        # Active backlink n2 included; retired-ref excluded.
        self.assertEqual([x["id"] for x in got["backlinks"]], ["n2"])

    def test_dreaming_audit_surfaces_all_hygiene_issues(self):
        # 3 active notes in "ci" without a verified page -> topic_cluster.
        for i in range(3):
            self.mem("note", id=f"ci-{i}", title=f"CI pitfall {i}", topic="ci", body=f"Detail {i}", sources=["s1"])

        # Verified note not linked to any verified page -> unlinked_verified_notes.
        self.mem("note", id="unlinked-v", title="Standalone", topic="misc", body="Fact", sources=["s1"])
        self.mem("revise", id="unlinked-v", expected_revision=1, status="verified")

        # Retired target without reason, referenced by an active page -> broken_links & retired_without_reason.
        self.mem("note", id="old-target", title="Old", topic="misc", body="Old", sources=["s0"])
        self.mem("revise", id="old-target", expected_revision=1, status="retired", superseded_by="new-target")
        self.mem(
            "note",
            id="hub-page",
            kind="page",
            title="Hub",
            topic="misc",
            body="Hub map",
            links=["old-target", "ghost-id"],
            sources=["s1"],
            status="verified",
        )

        # Backdate ci-0 to trigger stale_entries and hub-page to trigger stale_verified_entries.
        db_path = self.artifact_root / PROJECT / "memory.sqlite3"
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE memory_revision SET written_at = '2020-01-01 00:00:00' WHERE entry_id IN ('ci-0', 'hub-page')"
            )

        report = self.mem("audit", stale_days=30, verified_stale_days=180, max_index_entries=1)
        self.assertEqual(report["counts"]["candidates"], 3)
        self.assertEqual(report["topic_clusters"][0]["topic"], "ci")
        self.assertEqual(report["topic_clusters"][0]["note_count"], 3)
        self.assertEqual(
            {(b["target_id"], b["reason"], b["superseded_by"]) for b in report["broken_links"]},
            {("old-target", "retired", "new-target"), ("ghost-id", "missing", None)},
        )
        self.assertEqual([e["id"] for e in report["stale_entries"]], ["ci-0"])
        self.assertEqual([e["id"] for e in report["stale_verified_entries"]], ["hub-page"])
        self.assertEqual([e["id"] for e in report["unlinked_verified_notes"]], ["unlinked-v"])
        self.assertEqual([e["id"] for e in report["retired_without_reason"]], ["old-target"])
        self.assertFalse(report["index_budget"]["over_budget"])

    def test_wal_journal_mode_is_rejected_on_write(self):
        self.mem("note", id="n1", title="Init", topic="ops", body="Body", sources=["s1"])
        db_path = self.artifact_root / PROJECT / "memory.sqlite3"
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        self.assertEqual(self.mem("get", id="n1")["entry"]["id"], "n1")
        with self.assertRaisesRegex(ValueError, "rollback journal mode"):
            self.mem("note", id="n2", title="Blocked", topic="ops", body="Body", sources=["s2"])

    def test_legacy_v1_database_reads_readonly_and_migrates_on_write(self):
        # Create a v1-format database (no memory_fts table, user_version=0, old JSON fields only).
        db_path = self.artifact_root / PROJECT / "memory.sqlite3"
        db_path.parent.mkdir(parents=True)
        with sqlite3.connect(db_path) as conn:
            conn.executescript("""
                CREATE TABLE memory_revision (
                    entry_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    data TEXT NOT NULL,
                    written_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (entry_id, revision)
                );
                CREATE VIEW current_memory AS
                    SELECT m.* FROM memory_revision AS m
                    WHERE NOT EXISTS (
                        SELECT 1 FROM memory_revision AS newer
                        WHERE newer.entry_id = m.entry_id AND newer.revision > m.revision
                    );
            """)
            legacy_data = {
                "title": "Legacy migration rule",
                "topic": "storage",
                "body": "Always keep the legacy guard intact.",
                "scope": "project",
                "applies_to": "",
                "sources": ["commit:abc"],
                "status": "verified",
                "pinned": True,
            }
            conn.execute(
                "INSERT INTO memory_revision (entry_id, revision, data) VALUES ('legacy-1', 1, ?)",
                (json.dumps(legacy_data),),
            )

        # Read-only operations work before migration.
        self.assertEqual(self.mem("index")["entries"][0]["id"], "legacy-1")
        self.assertEqual(self.mem("search", query="guard legacy")["entries"][0]["id"], "legacy-1")
        self.assertEqual(self.mem("get", id="legacy-1")["entry"]["kind"], "note")

        # First write auto-migrates FTS5 and indexes both old and new entries.
        self.mem("note", id="new-2", title="Fresh note", topic="storage", body="New detail", sources=["commit:def"])
        with sqlite3.connect(db_path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
            fts_ids = {row[0] for row in conn.execute("SELECT entry_id FROM memory_fts").fetchall()}
        self.assertEqual(fts_ids, {"legacy-1", "new-2"})
        self.assertEqual(self.mem("search", query="guard legacy")["entries"][0]["id"], "legacy-1")

    def test_cli_stdin_stdout_roundtrip(self):
        env = {**os.environ, "ARTIFACT_ROOT": str(self.artifact_root)}
        cmd = [sys.executable, "-B", str(SKILL / "scripts" / "memory.py")]
        proc = subprocess.run(
            cmd,
            input=json.dumps({
                "action": "note",
                "artifact_project": PROJECT,
                "id": "cli-1",
                "title": "CLI smoke",
                "topic": "ops",
                "body": "Verified via CLI.",
                "sources": ["thread://cli"],
            }),
            text=True,
            capture_output=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["entry"]["id"], "cli-1")


if __name__ == "__main__":
    unittest.main()
