"""Available-context provenance, never verified answer-level factual support."""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from memory_lifecycle import active_visibility, assistant_is_active, normalized, source_is_active, _writable_target

MAX_CONTEXT_EDGES = 32  # Current caps: 10 recent turns + 3 keywords + 16 summary sources.
ORIGINS = {"recent_user": "user", "historical_keyword": "user", "saved_summary": "user",
           "recent_assistant": "assistant"}


class ProvenanceError(ValueError):
    pass


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_fingerprint(sources):
    keys = ("source_message_id", "source_role", "origin", "source_sha256", "supplied_text_sha256")
    rows = sorted(tuple(source[key] for key in keys) for source in sources)
    return digest(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))


def has_provenance(connection):
    names = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
        "('assistant_response_context','assistant_context_sources')")}
    if names and len(names) != 2:
        raise ProvenanceError("Incomplete assistant-provenance schema")
    return bool(names)


def initialize_provenance(db_path):
    """Explicit additive opt-in on a disposable DB; no backfill of imagined history."""
    path = _writable_target(db_path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        existed = has_provenance(connection)
        connection.execute("""CREATE TABLE IF NOT EXISTS assistant_response_context (
            player_id TEXT NOT NULL, npc_id TEXT NOT NULL, assistant_message_id INTEGER NOT NULL,
            assistant_sha256 TEXT NOT NULL, current_user_id INTEGER NOT NULL,
            current_user_sha256 TEXT NOT NULL, captured_at TEXT NOT NULL,
            format_version INTEGER NOT NULL CHECK(format_version=1),
            basis TEXT NOT NULL CHECK(basis='available_context'),
            source_count INTEGER NOT NULL CHECK(source_count BETWEEN 0 AND 32),
            sources_sha256 TEXT NOT NULL,
            PRIMARY KEY(player_id,npc_id,assistant_message_id),
            CHECK(current_user_id>0 AND current_user_id<assistant_message_id)
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS assistant_context_sources (
            player_id TEXT NOT NULL, npc_id TEXT NOT NULL, assistant_message_id INTEGER NOT NULL,
            source_message_id INTEGER NOT NULL, source_role TEXT NOT NULL,
            origin TEXT NOT NULL, source_sha256 TEXT NOT NULL, supplied_text_sha256 TEXT NOT NULL,
            PRIMARY KEY(player_id,npc_id,assistant_message_id,source_message_id,origin),
            FOREIGN KEY(player_id,npc_id,assistant_message_id)
                REFERENCES assistant_response_context(player_id,npc_id,assistant_message_id),
            CHECK(source_message_id>0 AND source_message_id<assistant_message_id),
            CHECK((source_role='user' AND origin IN ('recent_user','historical_keyword','saved_summary'))
                OR (source_role='assistant' AND origin='recent_assistant'))
        )""")
    return {"status": "noop" if existed else "updated", "provenance_enabled": True}


def _message(connection, player, npc, message_id, role):
    if type(message_id) is not int or message_id < 1:
        raise ProvenanceError("A positive original message ID is required")
    row = connection.execute("SELECT content FROM messages WHERE id=? AND player_id=? AND npc_id=? AND role=?",
                             (message_id, player, npc, role)).fetchone()
    if row is None:
        raise ProvenanceError("Provenance message must have the correct role and exact player/NPC scope")
    return row[0]


def capture_context(connection, player, npc, question, recent_rows, memories, summary):
    """Capture only sources actually supplied by this SQLite read snapshot."""
    if not has_provenance(connection):
        return None
    visibility = active_visibility(connection, player, npc)
    edges = {}

    def add(source_id, role, origin, supplied):
        original = _message(connection, player, npc, source_id, role)
        if role == "user" and not source_is_active(source_id, original, visibility):
            raise ProvenanceError("An inactive user source entered captured context")
        if origin == "saved_summary":
            valid = normalized(original) == normalized(supplied)
        elif origin == "historical_keyword":
            valid = supplied in original
        else:
            valid = original == supplied
        if not valid:
            raise ProvenanceError("Supplied context did not match its original source")
        edges[source_id, origin] = {"source_message_id": source_id, "source_role": role,
                                   "origin": origin, "source_sha256": digest(original),
                                   "supplied_text_sha256": digest(supplied)}

    for source_id, role, content in recent_rows:
        add(source_id, role, "recent_user" if role == "user" else "recent_assistant", content)
    for memory in memories:
        add(memory["message_id"], "user", "historical_keyword", memory["content"])
    for entry in summary["entries"] if summary else []:
        for source_id in entry["source_message_ids"]:
            add(source_id, "user", "saved_summary", entry["statement"])
    if len(edges) > MAX_CONTEXT_EDGES:
        raise ProvenanceError("Context provenance exceeds the current source budget")
    return {"format_version": 1, "basis": "available_context", "player_id": player, "npc_id": npc,
            "current_user_sha256": digest(question), "captured_at": datetime.now(timezone.utc).isoformat(),
            "sources": list(edges.values())}


def save_provenance(connection, player, npc, user_id, assistant_id, capture):
    """Save with the exchange, or roll back the exchange. No model calls or migration."""
    if capture is None:
        return  # Manual/legacy writes must not invent an empty, complete capture.
    if not has_provenance(connection):
        raise ProvenanceError("Captured provenance schema disappeared before publication")
    user = _message(connection, player, npc, user_id, "user")
    reply = _message(connection, player, npc, assistant_id, "assistant")
    if (capture.get("format_version") != 1 or capture.get("basis") != "available_context"
            or capture.get("player_id") != player or capture.get("npc_id") != npc
            or capture.get("current_user_sha256") != digest(user) or user_id >= assistant_id):
        raise ProvenanceError("Context capture scope, version or current input failed validation")
    sources = capture.get("sources")
    if not isinstance(sources, list) or len(sources) > MAX_CONTEXT_EDGES:
        raise ProvenanceError("Invalid provenance source budget")
    for source in sources:
        source_id, role, origin = source["source_message_id"], source["source_role"], source["origin"]
        original = _message(connection, player, npc, source_id, role)
        if (source_id >= user_id or ORIGINS.get(origin) != role
                or source["source_sha256"] != digest(original)
                or not re.fullmatch(r"[0-9a-f]{64}", source["supplied_text_sha256"])):
            raise ProvenanceError("Provenance source changed or failed validation")
        if origin in {"recent_user", "recent_assistant"} and source["supplied_text_sha256"] != digest(original):
            raise ProvenanceError("Recent provenance must describe a complete supplied message")
    connection.execute("INSERT INTO assistant_response_context VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (player, npc, assistant_id, digest(reply), user_id, digest(user),
                        capture["captured_at"], 1, "available_context", len(sources), _source_fingerprint(sources)))
    connection.executemany("INSERT INTO assistant_context_sources VALUES (?,?,?,?,?,?,?,?)",
                           [(player, npc, assistant_id, s["source_message_id"], s["source_role"], s["origin"],
                             s["source_sha256"], s["supplied_text_sha256"]) for s in sources])


def _read_record(connection, player, npc, assistant_id):
    reply = _message(connection, player, npc, assistant_id, "assistant")
    if not has_provenance(connection):
        return None
    row = connection.execute("SELECT assistant_sha256,current_user_id,current_user_sha256,captured_at,format_version,basis,source_count,sources_sha256 "
                             "FROM assistant_response_context WHERE player_id=? AND npc_id=? AND assistant_message_id=?",
                             (player, npc, assistant_id)).fetchone()
    edges = connection.execute("SELECT source_message_id,source_role,origin,source_sha256,supplied_text_sha256 "
                               "FROM assistant_context_sources WHERE player_id=? AND npc_id=? AND assistant_message_id=? "
                               "ORDER BY source_message_id,origin", (player, npc, assistant_id)).fetchall()
    if row is None:
        if edges:
            raise ProvenanceError("Orphaned assistant provenance edges")
        return None
    user = _message(connection, player, npc, row[1], "user")
    if (row[0] != digest(reply) or row[2] != digest(user) or row[1] >= assistant_id
            or row[4] != 1 or row[5] != "available_context" or len(edges) > MAX_CONTEXT_EDGES
            or row[6] != len(edges)):
        raise ProvenanceError("Saved assistant provenance failed validation")
    sources = []
    for source_id, role, origin, source_hash, supplied_hash in edges:
        content = _message(connection, player, npc, source_id, role)
        if (source_id >= row[1] or ORIGINS.get(origin) != role or source_hash != digest(content)
                or not re.fullmatch(r"[0-9a-f]{64}", supplied_hash)
                or (origin in {"recent_user", "recent_assistant"} and supplied_hash != source_hash)):
            raise ProvenanceError("Saved provenance source failed validation")
        sources.append({"source_message_id": source_id, "source_role": role, "origin": origin,
                        "source_sha256": source_hash, "supplied_text_sha256": supplied_hash, "content": content})
    if row[7] != _source_fingerprint(sources):
        raise ProvenanceError("Saved provenance source set failed validation")
    return {"assistant_message_id": assistant_id, "current_user_id": row[1], "current_user_statement": user,
            "captured_at": row[3], "format_version": 1, "basis": "available_context",
            "answer_support_verified": False, "sources": sources}


def assistant_available(connection, player, npc, assistant_id, visibility, memo=None):
    """Conservative exposure filtering, including indirect assistant ancestors.

    Iterative traversal avoids recursion limits for long conversations. Chronology
    validation guarantees a DAG. Exposure is not evidence of factual dependence.
    """
    memo = {} if memo is None else memo
    stack = [(assistant_id, None)]
    while stack:
        message_id, ready_parents = stack.pop()
        if message_id in memo:
            continue
        if ready_parents is not None:
            memo[message_id] = all(memo[parent] for parent in ready_parents)
            continue
        record = _read_record(connection, player, npc, message_id)
        if record is None:
            memo[message_id] = assistant_is_active(message_id, visibility)
            continue
        if not source_is_active(record["current_user_id"], record["current_user_statement"], visibility):
            memo[message_id] = False
            continue
        if any(s["source_role"] == "user" and not source_is_active(s["source_message_id"], s["content"], visibility)
               for s in record["sources"]):
            memo[message_id] = False
            continue
        parents = list({s["source_message_id"] for s in record["sources"] if s["source_role"] == "assistant"})
        stack.append((message_id, parents))
        stack.extend((parent, None) for parent in parents if parent not in memo)
    return memo[assistant_id]


def inspect_snapshot(connection, player, npc, assistant_ids):
    visibility, memo = active_visibility(connection, player, npc), {}
    records = []
    for assistant_id in assistant_ids:
        record = _read_record(connection, player, npc, assistant_id)
        records.append({**(record or {"assistant_message_id": assistant_id, "basis": "legacy_unknown",
                                     "answer_support_verified": False}),
                        "available_for_context": assistant_available(connection, player, npc, assistant_id, visibility, memo)})
    return {"player_id": player, "npc_id": npc, "enabled": has_provenance(connection),
            "provenance_kind": "available_context_only", "records": records}


def inspect_provenance(player_id, npc_id, db_path, assistant_id=None):
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection, connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        ids = [assistant_id] if assistant_id is not None else [r[0] for r in connection.execute(
            "SELECT id FROM messages WHERE player_id=? AND npc_id=? AND role='assistant' ORDER BY id",
            (player_id, npc_id))]
        return inspect_snapshot(connection, player_id, npc_id, ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--player-id", required=True)
    parser.add_argument("--npc-id", required=True)
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("init")
    sub.add_parser("inspect").add_argument("--assistant-id", type=int)
    args = parser.parse_args()
    try:
        result = initialize_provenance(args.db) if args.operation == "init" else inspect_provenance(
            args.player_id, args.npc_id, args.db, args.assistant_id)
    except (ProvenanceError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Provenance operation failed: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
