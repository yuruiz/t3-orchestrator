"""Read, record, search, and audit a project's SQLite memory through a JSON CLI."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from uuid import uuid4


SCHEMA_VERSION = 2

MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_store.memory_revision (
    entry_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    data TEXT NOT NULL,
    written_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (entry_id, revision)
);
CREATE VIEW IF NOT EXISTS memory_store.current_memory AS
    SELECT m.* FROM memory_revision AS m
    WHERE NOT EXISTS (
        SELECT 1 FROM memory_revision AS newer
        WHERE newer.entry_id = m.entry_id AND newer.revision > m.revision
    );
CREATE VIRTUAL TABLE IF NOT EXISTS memory_store.memory_fts USING fts5(
    entry_id UNINDEXED,
    title,
    topic,
    tags,
    body,
    tokenize='unicode61 remove_diacritics 2'
);
"""

KINDS = ("note", "page")
SCOPES = ("project", "commit", "worktree", "environment")
STATUSES = ("candidate", "verified", "retired")
MEMORY_FIELDS = (
    "kind", "title", "topic", "body", "scope", "applies_to",
    "tags", "links", "sources", "status", "pinned",
    "superseded_by", "retire_reason",
)
MEMORY_READ_ACTIONS = ("index", "topics", "list", "search", "get", "audit")
MEMORY_WRITE_ACTIONS = ("note", "revise")

DEFAULT_INDEX_MAX_ENTRIES = 24
DEFAULT_INDEX_MAX_CHARS = 4000

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def string(value, field, limit, optional=False):
    if isinstance(value, str) and len(value) <= limit and (optional or value.strip()):
        return value.strip()
    raise ValueError(f"{field} must be a string up to {limit} characters")


def optional_string(value, field, limit):
    if value is None:
        return None
    return string(value, field, limit)


def integer(value, field, minimum, maximum=2**63 - 1):
    if type(value) is int and minimum <= value <= maximum:
        return value
    raise ValueError(f"{field} must be an integer from {minimum} to {maximum}")


def boolean(value, field):
    if isinstance(value, bool):
        return value
    raise ValueError(f"{field} must be a boolean")


def validate_artifact_project(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", value) is None:
        raise ValueError("artifact_project must be the project name used by the artifact CLI")
    return value


def decode_entry_fields(row):
    raw = json.loads(row["data"])
    return {
        "kind": raw.get("kind", "note"),
        "title": raw["title"],
        "topic": raw["topic"],
        "body": raw["body"],
        "scope": raw["scope"],
        "applies_to": raw.get("applies_to", ""),
        "tags": raw.get("tags", []),
        "links": raw.get("links", []),
        "sources": raw["sources"],
        "status": raw["status"],
        "pinned": raw["pinned"],
        "superseded_by": raw.get("superseded_by"),
        "retire_reason": raw.get("retire_reason"),
    }


def decode_entry(row):
    if row is None:
        return None
    return {
        "id": row["entry_id"],
        "revision": row["revision"],
        "written_at": row["written_at"],
        **decode_entry_fields(row),
    }


def compact_summary(entry):
    return {
        "id": entry["id"],
        "kind": entry["kind"],
        "title": entry["title"],
        "topic": entry["topic"],
        "status": entry["status"],
    }


def metadata_view(entry):
    return {
        "id": entry["id"],
        "revision": entry["revision"],
        "written_at": entry["written_at"],
        "kind": entry["kind"],
        "title": entry["title"],
        "topic": entry["topic"],
        "scope": entry["scope"],
        "applies_to": entry["applies_to"],
        "tags": entry["tags"],
        "links": entry["links"],
        "status": entry["status"],
        "pinned": entry["pinned"],
        "superseded_by": entry["superseded_by"],
        "retire_reason": entry["retire_reason"],
    }


def validate_string_list(value, field, min_len, max_len, item_limit, *, dedup_ci=False):
    if not isinstance(value, list) or not min_len <= len(value) <= max_len:
        raise ValueError(f"{field} must contain {min_len} to {max_len} items")
    seen = set()
    cleaned = []
    for item in value:
        text = string(item, field, item_limit)
        key = text.lower() if dedup_ci else text
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    return cleaned


def validate_entry(data, *, entry_id=None):
    kind = data.get("kind", "note")
    if kind not in KINDS:
        raise ValueError("kind must be note or page")
    entry = {
        "kind": kind,
        "title": string(data.get("title"), "title", 240),
        "topic": string(data.get("topic"), "topic", 160),
        "body": string(data.get("body"), "body", 12000),
    }
    scope = data["scope"] if "scope" in data else "project"
    if scope not in SCOPES:
        raise ValueError("scope must be project, commit, worktree, or environment")
    status = data.get("status", "candidate")
    if status not in STATUSES:
        raise ValueError("status must be candidate, verified, or retired")
    pinned = data.get("pinned", False)
    if not isinstance(pinned, bool) or (pinned and (scope != "project" or status != "verified")):
        raise ValueError("only verified project-wide entries may be pinned")

    sources_raw = data.get("sources")
    if not isinstance(sources_raw, list) or not 1 <= len(sources_raw) <= 24:
        raise ValueError("sources must contain 1 to 24 evidence pointers")
    sources = [string(source, "source", 2048) for source in sources_raw]

    tags = validate_string_list(data.get("tags", []), "tags", 0, 16, 64, dedup_ci=True)
    links = validate_string_list(data.get("links", []), "links", 0, 32, 160)
    if entry_id is not None and entry_id in links:
        raise ValueError("entry cannot link to itself")

    superseded_by = optional_string(data.get("superseded_by"), "superseded_by", 160)
    retire_reason = optional_string(data.get("retire_reason"), "retire_reason", 500)
    if status != "retired" and (superseded_by is not None or retire_reason is not None):
        raise ValueError("superseded_by and retire_reason are only valid for retired entries")
    if entry_id is not None and superseded_by == entry_id:
        raise ValueError("entry cannot be superseded by itself")

    entry.update(
        scope=scope,
        applies_to=string(data.get("applies_to", ""), "applies_to", 1000, optional=scope == "project"),
        tags=tags,
        links=links,
        sources=sources,
        status=status,
        pinned=pinned,
        superseded_by=superseded_by,
        retire_reason=retire_reason,
    )
    return entry


def tokenize_text(text):
    """Tokenize mixed English/code identifiers and CJK bigrams for FTS5."""
    tokens = []
    for match in _TOKEN_RE.finditer(text.lower()):
        part = match.group(0)
        if part.isascii():
            tokens.append(part)
        elif len(part) == 1:
            tokens.append(part)
        else:
            for index in range(len(part) - 1):
                tokens.append(part[index:index + 2])
    return " ".join(tokens)


def build_fts_queries(query):
    """Build (and_query, or_query, raw_parts, has_single_cjk) for hybrid search."""
    fts_terms = []
    seen_terms = set()
    raw_parts = []
    has_single_cjk = False
    for match in _TOKEN_RE.finditer(query.lower()):
        part = match.group(0)
        raw_parts.append(part)
        if part.isascii():
            term = f'"{part}"*' if len(part) >= 2 else f'"{part}"'
            if term not in seen_terms:
                seen_terms.add(term)
                fts_terms.append(term)
        elif len(part) == 1:
            has_single_cjk = True
            term = f'"{part}"'
            if term not in seen_terms:
                seen_terms.add(term)
                fts_terms.append(term)
        else:
            for index in range(len(part) - 1):
                term = f'"{part[index:index + 2]}"'
                if term not in seen_terms:
                    seen_terms.add(term)
                    fts_terms.append(term)
    if not fts_terms:
        return None, None, raw_parts, has_single_cjk
    and_query = " AND ".join(fts_terms)
    or_query = " OR ".join(fts_terms) if len(fts_terms) > 1 else None
    return and_query, or_query, raw_parts, has_single_cjk


def upsert_fts(db, entry_id, entry):
    db.execute("DELETE FROM memory_store.memory_fts WHERE entry_id = ?", (entry_id,))
    db.execute(
        """INSERT INTO memory_store.memory_fts (entry_id, title, topic, tags, body)
           VALUES (?, ?, ?, ?, ?)""",
        (
            entry_id,
            tokenize_text(entry["title"]),
            tokenize_text(entry["topic"]),
            tokenize_text(" ".join(entry["tags"])),
            tokenize_text(entry["body"]),
        ),
    )


def rebuild_fts(db):
    db.execute("DELETE FROM memory_store.memory_fts")
    rows = db.execute("SELECT * FROM memory_store.current_memory").fetchall()
    for row in rows:
        upsert_fts(db, row["entry_id"], decode_entry_fields(row))


def has_fts_table(db):
    return db.execute(
        "SELECT 1 FROM memory_store.sqlite_master WHERE type = 'table' AND name = 'memory_fts'"
    ).fetchone() is not None


def get_entry(db, entry_id, revision=None):
    if revision is None:
        return db.execute(
            "SELECT * FROM memory_store.current_memory WHERE entry_id = ?", (entry_id,),
        ).fetchone()
    return db.execute(
        "SELECT * FROM memory_store.memory_revision WHERE entry_id = ? AND revision = ?",
        (entry_id, revision),
    ).fetchone()


def load_all_current(db):
    rows = db.execute("SELECT * FROM memory_store.current_memory").fetchall()
    return [decode_entry(row) for row in rows]


def parse_filters(args, *, allow_pinned=False):
    filters = {}
    if "kind" in args and args["kind"] is not None:
        if args["kind"] not in KINDS:
            raise ValueError("kind must be note or page")
        filters["kind"] = args["kind"]
    if "status" in args and args["status"] is not None:
        if args["status"] not in STATUSES:
            raise ValueError("status must be candidate, verified, or retired")
        filters["status"] = args["status"]
    filters["include_retired"] = boolean(args.get("include_retired", False), "include_retired")
    if "topic" in args and args["topic"] is not None:
        filters["topic"] = string(args["topic"], "topic", 160).lower()
    if "tag" in args and args["tag"] is not None:
        filters["tag"] = string(args["tag"], "tag", 64).lower()
    if "scope" in args and args["scope"] is not None:
        if args["scope"] not in SCOPES:
            raise ValueError("scope must be project, commit, worktree, or environment")
        filters["scope"] = args["scope"]
    if allow_pinned and "pinned" in args and args["pinned"] is not None:
        filters["pinned"] = boolean(args["pinned"], "pinned")
    return filters


def matches_filters(entry, filters):
    if "status" in filters:
        if entry["status"] != filters["status"]:
            return False
    elif not filters["include_retired"] and entry["status"] == "retired":
        return False
    if "kind" in filters and entry["kind"] != filters["kind"]:
        return False
    if "topic" in filters and entry["topic"].lower() != filters["topic"]:
        return False
    if "tag" in filters and not any(tag.lower() == filters["tag"] for tag in entry["tags"]):
        return False
    if "scope" in filters and entry["scope"] != filters["scope"]:
        return False
    if "pinned" in filters and entry["pinned"] is not filters["pinned"]:
        return False
    return True


def entry_counts(entries):
    active = [e for e in entries if e["status"] != "retired"]
    return {
        "active": len(active),
        "pages": sum(1 for e in active if e["kind"] == "page"),
        "notes": sum(1 for e in active if e["kind"] == "note"),
        "candidates": sum(1 for e in active if e["status"] == "candidate"),
        "verified": sum(1 for e in active if e["status"] == "verified"),
        "retired": len(entries) - len(active),
        "pinned": sum(1 for e in active if e["pinned"]),
    }


def build_index(entries, max_entries, max_chars):
    eligible = [
        e for e in entries
        if e["status"] == "verified" and e["scope"] == "project" and (e["pinned"] or e["kind"] == "page")
    ]
    eligible.sort(key=lambda e: (not e["pinned"], e["kind"] != "page", e["id"]))
    # Secondary stable sort by written_at DESC while preserving priority order:
    eligible.sort(key=lambda e: e["written_at"], reverse=True)
    eligible.sort(key=lambda e: (not e["pinned"], e["kind"] != "page"))

    selected = []
    overflow_ids = []
    used_chars = 0
    for entry in eligible:
        item = {
            "id": entry["id"],
            "revision": entry["revision"],
            "kind": entry["kind"],
            "title": entry["title"],
            "topic": entry["topic"],
            "pinned": entry["pinned"],
        }
        item_chars = len(json.dumps(item, ensure_ascii=False))
        if len(selected) >= max_entries or (selected and used_chars + item_chars > max_chars):
            overflow_ids.append(entry["id"])
            continue
        selected.append(item)
        used_chars += item_chars

    return {
        "entries": selected,
        "truncated": bool(overflow_ids),
        "total_eligible": len(eligible),
        "overflow_ids": overflow_ids,
    }


def layer_multiplier(entry):
    if entry["status"] == "verified":
        base = 1.35 if entry["kind"] == "page" else 1.20
    elif entry["status"] == "candidate":
        base = 1.05 if entry["kind"] == "page" else 1.00
    else:
        base = 0.60
    if entry["pinned"]:
        base *= 1.10
    return base


def rank_key(tier, score, entry):
    return (
        tier,
        score,
        entry["status"] == "verified",
        entry["kind"] == "page",
        entry["pinned"],
        entry["written_at"],
        # Ascending entry_id as final deterministic tie-breaker is handled separately via sort stability
    )


def search_entries(db, args):
    query = string(args.get("query"), "query", 240)
    limit = integer(args.get("limit", 10), "limit", 1, 50)
    filters = parse_filters(args)

    all_entries = load_all_current(db)
    by_id = {e["id"]: e for e in all_entries if matches_filters(e, filters)}
    if not by_id:
        return {"entries": []}

    and_query, or_query, raw_parts, has_single_cjk = build_fts_queries(query)
    scored = {}  # entry_id -> (tier, weighted_score)

    if has_fts_table(db) and and_query:
        def run_fts(fts_expr, tier):
            rows = db.execute(
                """SELECT entry_id, bm25(memory_fts, 0.0, 5.0, 4.0, 4.0, 1.0) AS score
                   FROM memory_store.memory_fts
                   WHERE memory_fts MATCH ?""",
                (fts_expr,),
            ).fetchall()
            for row in rows:
                entry = by_id.get(row["entry_id"])
                if entry is None or row["entry_id"] in scored:
                    continue
                relevance = max(-float(row["score"]), 0.0) + 1e-3
                scored[entry["id"]] = (tier, relevance * layer_multiplier(entry))

        run_fts(and_query, tier=2)
        if has_single_cjk and raw_parts:
            for entry in by_id.values():
                if entry["id"] in scored:
                    continue
                title_l = entry["title"].lower()
                topic_l = entry["topic"].lower()
                tags_l = " ".join(entry["tags"]).lower()
                body_l = entry["body"].lower()
                haystack = f"{title_l} {topic_l} {tags_l} {body_l}"
                if all(part in haystack for part in raw_parts):
                    weight = (
                        sum(5.0 for part in raw_parts if part in title_l)
                        + sum(4.0 for part in raw_parts if part in topic_l)
                        + sum(4.0 for part in raw_parts if part in tags_l)
                        + sum(1.0 for part in raw_parts if part in body_l)
                    ) or 1.0
                    scored[entry["id"]] = (2, weight * layer_multiplier(entry))
        if not scored and or_query:
            run_fts(or_query, tier=1)
    elif raw_parts:
        # Read-only fallback for legacy v1 databases without memory_fts.
        query_tokens = [tok for tok in tokenize_text(query).split() if tok]
        and_hits = {}
        or_hits = {}
        for entry in by_id.values():
            title_toks = tokenize_text(entry["title"]).split()
            topic_toks = tokenize_text(entry["topic"]).split()
            tag_toks = tokenize_text(" ".join(entry["tags"])).split()
            body_toks = tokenize_text(entry["body"]).split()
            fields = ((title_toks, 5.0), (topic_toks, 4.0), (tag_toks, 4.0), (body_toks, 1.0))
            matched_terms = 0
            raw_score = 0.0
            for qtok in query_tokens:
                term_score = 0.0
                for ftoks, weight in fields:
                    if any(ft == qtok or (qtok.isascii() and len(qtok) >= 2 and ft.startswith(qtok)) for ft in ftoks):
                        term_score += weight
                if term_score > 0:
                    matched_terms += 1
                    raw_score += term_score
            if matched_terms == len(query_tokens) and query_tokens:
                and_hits[entry["id"]] = (2, raw_score * layer_multiplier(entry))
            elif matched_terms:
                or_hits[entry["id"]] = (1, raw_score * layer_multiplier(entry))
        scored = and_hits or or_hits

    # Substring fallback for single-CJK-char queries or mid-word/symbol queries not caught by FTS.
    if not scored or (has_single_cjk and len(raw_parts) == 1):
        qlower = query.lower()
        for entry in by_id.values():
            if entry["id"] in scored:
                continue
            title_l = entry["title"].lower()
            topic_l = entry["topic"].lower()
            tags_l = " ".join(entry["tags"]).lower()
            body_l = entry["body"].lower()
            haystack = f"{title_l} {topic_l} {tags_l} {body_l}"
            matched = qlower in haystack or (
                raw_parts and all(part in haystack for part in raw_parts)
            )
            if matched:
                weight = (
                    (5.0 if qlower in title_l else 0.0)
                    + (4.0 if qlower in topic_l else 0.0)
                    + (4.0 if qlower in tags_l else 0.0)
                    + (1.0 if qlower in body_l else 0.0)
                ) or 1.0
                scored[entry["id"]] = (0, weight * layer_multiplier(entry))

    candidates = [(by_id[entry_id], tier, score) for entry_id, (tier, score) in scored.items()]
    candidates.sort(key=lambda item: item[0]["id"])
    candidates.sort(key=lambda item: rank_key(item[1], item[2], item[0]), reverse=True)
    return {"entries": [item[0] for item in candidates[:limit]]}


def list_entries(db, args):
    filters = parse_filters(args, allow_pinned=True)
    limit = integer(args.get("limit", 20), "limit", 1, 100)
    offset = integer(args.get("offset", 0), "offset", 0, 100000)

    entries = [e for e in load_all_current(db) if matches_filters(e, filters)]
    entries.sort(key=lambda e: e["id"])
    entries.sort(key=lambda e: e["written_at"], reverse=True)
    entries.sort(key=lambda e: (not e["pinned"], e["kind"] != "page", e["status"] != "verified"))
    page = entries[offset:offset + limit]
    return {
        "entries": [metadata_view(e) for e in page],
        "total": len(entries),
        "has_more": offset + len(page) < len(entries),
    }


def list_topics(db, args):
    include_retired = boolean(args.get("include_retired", False), "include_retired")
    entries = load_all_current(db)
    grouped = {}
    for entry in entries:
        if not include_retired and entry["status"] == "retired":
            continue
        key = entry["topic"].lower()
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "topic": entry["topic"],
                "total": 0,
                "pages": 0,
                "notes": 0,
                "verified": 0,
                "candidates": 0,
                "pinned": 0,
                "latest_written_at": entry["written_at"],
            }
            grouped[key] = bucket
        bucket["total"] += 1
        bucket["pages" if entry["kind"] == "page" else "notes"] += 1
        if entry["status"] == "verified":
            bucket["verified"] += 1
        elif entry["status"] == "candidate":
            bucket["candidates"] += 1
        if entry["pinned"]:
            bucket["pinned"] += 1
        if entry["written_at"] > bucket["latest_written_at"]:
            bucket["latest_written_at"] = entry["written_at"]
            bucket["topic"] = entry["topic"]

    topics = list(grouped.values())
    topics.sort(key=lambda item: item["topic"].lower())
    topics.sort(key=lambda item: (item["pages"], item["verified"], item["total"]), reverse=True)
    return {"topics": topics}


def get_with_links(db, args):
    entry_id = string(args.get("id"), "id", 160)
    revision = args.get("revision")
    if revision is not None:
        revision = integer(revision, "revision", 1)
    entry = decode_entry(get_entry(db, entry_id, revision))
    if entry is None:
        return {"entry": None, "linked_entries": [], "backlinks": []}

    all_current = load_all_current(db)
    by_id = {item["id"]: item for item in all_current}

    linked_entries = []
    for target_id in entry["links"]:
        target = by_id.get(target_id)
        if target is None:
            linked_entries.append({"id": target_id, "missing": True})
        else:
            linked_entries.append({**compact_summary(target), "missing": False})

    backlink_items = [
        item for item in all_current
        if item["status"] != "retired" and entry_id in item["links"]
    ]
    backlink_items.sort(key=lambda item: item["id"])
    backlink_items.sort(key=lambda item: item["written_at"], reverse=True)
    backlink_items.sort(key=lambda item: (item["kind"] != "page", item["status"] != "verified"))
    return {
        "entry": entry,
        "linked_entries": linked_entries,
        "backlinks": [compact_summary(item) for item in backlink_items],
    }


def parse_timestamp(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def audit_memory(db, args):
    stale_days = integer(args.get("stale_days", 30), "stale_days", 1, 3650)
    verified_stale_days = integer(args.get("verified_stale_days", 180), "verified_stale_days", 1, 3650)
    max_entries = integer(args.get("max_index_entries", DEFAULT_INDEX_MAX_ENTRIES), "max_index_entries", 1, 100)
    max_chars = integer(args.get("max_index_chars", DEFAULT_INDEX_MAX_CHARS), "max_index_chars", 200, 32000)
    limit = integer(args.get("limit", 20), "limit", 1, 100)

    all_entries = load_all_current(db)
    by_id = {e["id"]: e for e in all_entries}
    active = [e for e in all_entries if e["status"] != "retired"]
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=stale_days)
    verified_cutoff = now - timedelta(days=verified_stale_days)

    pending_candidates = [e for e in active if e["status"] == "candidate"]
    pending_candidates.sort(key=lambda e: (e["written_at"], e["id"]))

    # Topics with >= 3 active notes and no verified page.
    notes_by_topic = {}
    verified_page_topics = {
        e["topic"].lower() for e in active if e["kind"] == "page" and e["status"] == "verified"
    }
    for entry in active:
        if entry["kind"] == "note":
            key = entry["topic"].lower()
            notes_by_topic.setdefault(key, {"topic": entry["topic"], "note_ids": []})["note_ids"].append(entry["id"])
    topic_clusters = [
        {"topic": info["topic"], "note_count": len(info["note_ids"]), "note_ids": sorted(info["note_ids"])}
        for key, info in notes_by_topic.items()
        if len(info["note_ids"]) >= 3 and key not in verified_page_topics
    ]
    topic_clusters.sort(key=lambda item: (-item["note_count"], item["topic"].lower()))

    broken_links = []
    for entry in sorted(active, key=lambda e: e["id"]):
        for target_id in entry["links"]:
            target = by_id.get(target_id)
            if target is None:
                broken_links.append({
                    "from_id": entry["id"],
                    "from_title": entry["title"],
                    "target_id": target_id,
                    "reason": "missing",
                    "superseded_by": None,
                })
            elif target["status"] == "retired":
                broken_links.append({
                    "from_id": entry["id"],
                    "from_title": entry["title"],
                    "target_id": target_id,
                    "reason": "retired",
                    "superseded_by": target["superseded_by"],
                })

    stale_entries = []
    stale_verified_entries = []
    for entry in active:
        written = parse_timestamp(entry["written_at"])
        if written is None:
            continue
        if written < cutoff and (
            entry["status"] == "candidate" or entry["scope"] in ("commit", "worktree")
        ):
            stale_entries.append(entry)
        elif (
            written < verified_cutoff
            and entry["status"] == "verified"
            and entry["scope"] in ("project", "environment")
        ):
            stale_verified_entries.append(entry)
    stale_entries.sort(key=lambda e: (e["written_at"], e["id"]))
    stale_verified_entries.sort(key=lambda e: (e["written_at"], e["id"]))

    verified_pages = [e for e in active if e["kind"] == "page" and e["status"] == "verified"]
    page_ids = {e["id"] for e in verified_pages}
    page_linked_ids = {target for page in verified_pages for target in page["links"]}
    unlinked_verified_notes = [
        e for e in active
        if e["kind"] == "note" and e["status"] == "verified"
        and e["id"] not in page_linked_ids
        and not (page_ids & set(e["links"]))
    ]
    unlinked_verified_notes.sort(key=lambda e: (e["written_at"], e["id"]))

    retired_without_reason = [
        e for e in all_entries if e["status"] == "retired" and not e["retire_reason"]
    ]
    retired_without_reason.sort(key=lambda e: (e["written_at"], e["id"]))

    idx = build_index(all_entries, max_entries, max_chars)

    def audit_item(entry):
        return {
            "id": entry["id"],
            "revision": entry["revision"],
            "written_at": entry["written_at"],
            "kind": entry["kind"],
            "title": entry["title"],
            "topic": entry["topic"],
            "scope": entry["scope"],
            "status": entry["status"],
        }

    return {
        "counts": entry_counts(all_entries),
        "pending_candidates": [audit_item(e) for e in pending_candidates[:limit]],
        "topic_clusters": topic_clusters[:limit],
        "broken_links": broken_links[:limit],
        "stale_entries": [audit_item(e) for e in stale_entries[:limit]],
        "stale_verified_entries": [audit_item(e) for e in stale_verified_entries[:limit]],
        "unlinked_verified_notes": [audit_item(e) for e in unlinked_verified_notes[:limit]],
        "retired_without_reason": [audit_item(e) for e in retired_without_reason[:limit]],
        "index_budget": {
            "max_entries": max_entries,
            "max_chars": max_chars,
            "eligible_count": idx["total_eligible"],
            "shown_count": len(idx["entries"]),
            "over_budget": idx["truncated"],
            "overflow_ids": idx["overflow_ids"][:limit],
        },
    }


def save_note(db, args):
    """Store a new note (or page) in the caller's transaction."""
    entry_id = string(args.get("id", uuid4().hex), "id", 160)
    kind = args.get("kind", "note")
    if kind == "page":
        status = args.get("status", "candidate")
        if status == "retired":
            raise ValueError("new pages must start as candidate or verified")
        payload = {
            **args,
            "kind": "page",
            "status": status,
            "pinned": args.get("pinned", False),
            "superseded_by": None,
            "retire_reason": None,
        }
    else:
        payload = {
            **args,
            "kind": kind,
            "status": "candidate",
            "pinned": False,
            "superseded_by": None,
            "retire_reason": None,
        }
    entry = validate_entry(payload, entry_id=entry_id)
    current = get_entry(db, entry_id)
    if current is not None:
        first = decode_entry_fields(get_entry(db, entry_id, 1))
        if first == entry:
            return {"entry": decode_entry(current), "reused": True}
        raise ValueError(f"entry {entry_id} already exists at revision {current['revision']}")
    db.execute(
        "INSERT INTO memory_store.memory_revision (entry_id, revision, data) VALUES (?, 1, ?)",
        (entry_id, json.dumps(entry, ensure_ascii=False)),
    )
    upsert_fts(db, entry_id, entry)
    return {"entry": decode_entry(get_entry(db, entry_id))}


def project_memory(db, args):
    action = args.get("action")
    db.execute("BEGIN IMMEDIATE" if action in MEMORY_WRITE_ACTIONS else "BEGIN")
    if action == "note":
        return save_note(db, args)
    if action == "index":
        max_entries = integer(args.get("max_entries", DEFAULT_INDEX_MAX_ENTRIES), "max_entries", 1, 100)
        max_chars = integer(args.get("max_chars", DEFAULT_INDEX_MAX_CHARS), "max_chars", 200, 32000)
        all_entries = load_all_current(db)
        idx = build_index(all_entries, max_entries, max_chars)
        return {
            "entries": idx["entries"],
            "truncated": idx["truncated"],
            "total_eligible": idx["total_eligible"],
            "counts": entry_counts(all_entries),
        }
    if action == "topics":
        return list_topics(db, args)
    if action == "list":
        return list_entries(db, args)
    if action == "search":
        return search_entries(db, args)
    if action == "get":
        return get_with_links(db, args)
    if action == "audit":
        return audit_memory(db, args)

    entry_id = string(args.get("id"), "id", 160)
    current = get_entry(db, entry_id)
    revision = current["revision"] if current is not None else 0
    expected = integer(args.get("expected_revision"), "expected_revision", 1)
    if current is None or revision != expected:
        raise ValueError(f"revision conflict for {entry_id}: current revision is {revision}")
    previous = decode_entry_fields(current)
    changes = {field: args[field] for field in MEMORY_FIELDS if field in args}
    if (
        "status" in changes
        and changes["status"] != "retired"
        and previous["status"] == "retired"
    ):
        changes.setdefault("retire_reason", None)
        changes.setdefault("superseded_by", None)
    entry = validate_entry({**previous, **changes}, entry_id=entry_id)
    db.execute(
        "INSERT INTO memory_store.memory_revision (entry_id, revision, data) VALUES (?, ?, ?)",
        (entry_id, revision + 1, json.dumps(entry, ensure_ascii=False)),
    )
    upsert_fts(db, entry_id, entry)
    return {"entry": decode_entry(get_entry(db, entry_id))}


def memory_path(artifact_root, artifact_project):
    artifact_project = validate_artifact_project(artifact_project)
    if artifact_root is None or not artifact_root.is_absolute():
        raise ValueError("set ARTIFACT_ROOT to the absolute directory used by the artifact CLI")
    artifact_root = artifact_root.resolve()
    if not artifact_root.is_dir():
        raise ValueError("the ARTIFACT_ROOT directory must exist")
    database = artifact_root / artifact_project / "memory.sqlite3"
    if database.resolve() != database:
        raise ValueError("project memory paths must not redirect through symbolic links")
    return database


def initialize_write_schema(db):
    journal_mode = db.execute("PRAGMA memory_store.journal_mode").fetchone()[0]
    if journal_mode not in {"delete", "truncate", "persist"}:
        raise ValueError("project memory database must use a rollback journal mode (not WAL)")
    db.execute("BEGIN IMMEDIATE")
    try:
        for statement in MEMORY_SCHEMA.strip().split(";"):
            stmt = statement.strip()
            if stmt:
                db.execute(stmt)
        version = db.execute("PRAGMA memory_store.user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            rebuild_fts(db)
            db.execute(f"PRAGMA memory_store.user_version = {SCHEMA_VERSION}")
        db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def attach_memory(db, database, *, write):
    """Attach a project database before beginning a transaction."""
    if db.in_transaction:
        raise ValueError("attach project memory before starting a transaction")
    if write or database.exists():
        if write:
            database.parent.mkdir(mode=0o700, exist_ok=True)
        mode = "rwc" if write else "ro"
        db.execute("ATTACH DATABASE ? AS memory_store", (database.as_uri() + "?mode=" + mode,))
        if write:
            initialize_write_schema(db)
            return
        if db.execute("SELECT 1 FROM memory_store.sqlite_master LIMIT 1").fetchone():
            return
        # A first writer can create the file before publishing the schema.
        db.execute("DETACH DATABASE memory_store")
    db.execute("ATTACH DATABASE ':memory:' AS memory_store")
    db.executescript(MEMORY_SCHEMA)


def invoke(artifact_root, arguments):
    if not isinstance(arguments, dict):
        raise ValueError("request must be a JSON object")
    action = arguments.get("action")
    if action not in (*MEMORY_READ_ACTIONS, *MEMORY_WRITE_ACTIONS):
        raise ValueError("unknown memory action")
    database = memory_path(artifact_root, arguments.get("artifact_project"))

    with closing(sqlite3.connect(":memory:", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        attach_memory(db, database, write=action in MEMORY_WRITE_ACTIONS)
        with db:
            return project_memory(db, arguments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    os.umask(0o077)
    artifact_root = os.environ.get("ARTIFACT_ROOT")
    try:
        result = invoke(Path(artifact_root) if artifact_root else None, json.load(sys.stdin))
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
