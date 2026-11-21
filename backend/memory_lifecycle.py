"""Explicit, non-destructive lifecycle metadata; old databases stay read-compatible."""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from retention_policy import personal_evidence


class LifecycleError(ValueError):
    pass


_CLAIM = re.compile(r"^(my\s+[^.!?\n]{1,100}?)\s+(?:is|are)\s+([^.!?\n]+)[.!]?$", re.I)
_CORRECTION = re.compile(r"^(?:correction|actually|update)(?:\s*[:,]\s*|\s+)", re.I)
_MIND_CHANGE = re.compile(r"^i(?:['’]ve|\s+have)?\s+changed\s+my\s+mind[.!,:]?\s+", re.I)


def normalized(text):
    return " ".join(text.casefold().split())


def personal_claim(text):
    """Only complete simple assertions; an explicit marker is needed to supersede."""
    if len(text) > 600 or not personal_evidence(text).eligible:
        return None
    text = text.strip()
    prefix = _CORRECTION.match(text) or _MIND_CHANGE.match(text)
    clean = text[prefix.end():] if prefix else text
    match = _CLAIM.fullmatch(clean)
    if not match:
        return None
    topic, value = match.groups()
    now = re.match(r"now\s+(.+)", value, re.I)
    if now:
        value = now.group(1)
    elif re.search(r"\s+now$", value, re.I):
        now = True
        value = re.sub(r"\s+now$", "", value, flags=re.I)
    value = value.rstrip(".!").strip()
    again = bool(re.search(r"\s+again$", value, re.I))
    if again:
        value = re.sub(r"\s+again$", "", value, flags=re.I)
    if not value or re.search(r"\b(?:not|never|no\s+longer|maybe|perhaps|if|whether|or|and)\b", value, re.I):
        return None
    return normalized(topic), normalized(value), bool(prefix or now or again)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def has_lifecycle(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_lifecycle'"
    ).fetchone() is not None


def _writable_target(db_path):
    from memory_store import DEFAULT_DB_PATH

    path = Path(db_path).expanduser().resolve()
    demo = DEFAULT_DB_PATH.parent.parent.parent / "npc-memory-browser-demo" / "demo.sqlite3"
    for protected in [DEFAULT_DB_PATH, demo]:
        if path == protected.resolve() or (path.exists() and protected.exists() and path.samefile(protected)):
            raise LifecycleError("Original and existing browser-demo databases are protected; use a disposable database")
    if not path.is_file():
        raise LifecycleError("An existing disposable conversation database is required")
    return path


def _create_schema(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS memory_lifecycle (
        player_id TEXT NOT NULL, npc_id TEXT NOT NULL, source_message_id INTEGER NOT NULL,
        source_sha256 TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('active','suppressed','superseded')),
        protected INTEGER NOT NULL CHECK (protected IN (0,1)),
        superseded_by_id INTEGER, registered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        reason TEXT NOT NULL,
        PRIMARY KEY (player_id,npc_id,source_message_id),
        CHECK (state != 'superseded' OR superseded_by_id IS NOT NULL),
        CHECK (superseded_by_id IS NULL OR superseded_by_id > source_message_id)
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS memory_lifecycle_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, player_id TEXT NOT NULL, npc_id TEXT NOT NULL,
        source_message_id INTEGER NOT NULL, action TEXT NOT NULL,
        previous_state TEXT, state TEXT NOT NULL, protected INTEGER NOT NULL,
        superseded_by_id INTEGER, reason TEXT NOT NULL, created_at TEXT NOT NULL
    )""")


def _source(connection, player, npc, source_id):
    if type(source_id) is not int or source_id < 1:
        raise LifecycleError("A positive original user-message ID is required")
    row = connection.execute(
        "SELECT content FROM messages WHERE id=? AND player_id=? AND npc_id=? AND role='user'",
        (source_id, player, npc),
    ).fetchone()
    if row is None:
        raise LifecycleError("Source must be a user message belonging to this exact player/NPC pair")
    return row[0]


def _metadata(connection, player, npc, source_id):
    row = connection.execute(
        "SELECT state, protected, superseded_by_id, source_sha256 FROM memory_lifecycle "
        "WHERE player_id=? AND npc_id=? AND source_message_id=?", (player, npc, source_id),
    ).fetchone()
    if row and row[3] != _digest(_source(connection, player, npc, source_id)):
        raise LifecycleError(f"Lifecycle source {source_id} failed validation")
    if row and row[2] is not None:
        replacement = _source(connection, player, npc, row[2])
        replacement_hash = connection.execute(
            "SELECT source_sha256 FROM memory_lifecycle WHERE player_id=? AND npc_id=? AND source_message_id=?",
            (player, npc, row[2]),
        ).fetchone()
        old_claim = personal_claim(_source(connection, player, npc, source_id))
        new_claim = personal_claim(replacement)
        if (row[0] == "active" or row[2] <= source_id or replacement_hash is None
                or replacement_hash[0] != _digest(replacement) or not old_claim or not new_claim
                or not new_claim[2] or old_claim[0] != new_claim[0] or old_claim[1] == new_claim[1]):
            raise LifecycleError(f"Lifecycle correction reference for source {source_id} failed validation")
    return row


def _event(connection, player, npc, source_id, action, previous, state, protected, replacement, reason, now):
    connection.execute("INSERT INTO memory_lifecycle_events "
                       "(player_id,npc_id,source_message_id,action,previous_state,state,protected,superseded_by_id,reason,created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (player, npc, source_id, action, previous, state, protected, replacement, reason, now))


def _register(connection, player, npc, source_id, content):
    if _metadata(connection, player, npc, source_id):
        return False
    now = _now()
    connection.execute("INSERT INTO memory_lifecycle VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (player, npc, source_id, _digest(content), "active", 0, None, now, now, "registered"))
    _event(connection, player, npc, source_id, "register", None, "active", 0, None, "registered", now)
    return True


def _set(connection, player, npc, source_id, state, protected, replacement, action, reason):
    row = _metadata(connection, player, npc, source_id)
    if row[:3] == (state, protected, replacement):
        return False
    now = _now()
    connection.execute("UPDATE memory_lifecycle SET state=?, protected=?, superseded_by_id=?, updated_at=?, reason=? "
                       "WHERE player_id=? AND npc_id=? AND source_message_id=?",
                       (state, protected, replacement, now, reason, player, npc, source_id))
    _event(connection, player, npc, source_id, action, row[0], state, protected, replacement, reason, now)
    return True


def record_user_statement(connection, player, npc, source_id, content):
    """Called inside the exchange transaction only after explicit schema opt-in."""
    if not has_lifecycle(connection) or not _register(connection, player, npc, source_id, content):
        return
    claim = personal_claim(content)
    if not claim or not claim[2]:
        return
    older = connection.execute("SELECT id,content FROM messages WHERE player_id=? AND npc_id=? "
                               "AND role='user' AND id<? ORDER BY id", (player, npc, source_id)).fetchall()
    for old_id, old_text in older:
        old_claim = personal_claim(old_text)
        if old_claim and old_claim[0] == claim[0] and old_claim[1] != claim[1]:
            _register(connection, player, npc, old_id, old_text)
            row = _metadata(connection, player, npc, old_id)
            if row[2] is None:  # Preserve previous correction links rather than rewriting history.
                state = "suppressed" if row[0] == "suppressed" else "superseded"
                _set(connection, player, npc, old_id, state, row[1], source_id,
                     "supersede", "explicit personal correction")


def initialize_lifecycle(player_id, npc_id, db_path):
    """Explicit additive migration and chronological enrollment for one exact pair."""
    path = _writable_target(db_path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        _create_schema(connection)
        before = connection.total_changes
        for source_id, content in connection.execute(
            "SELECT id,content FROM messages WHERE player_id=? AND npc_id=? AND role='user' ORDER BY id",
            (player_id, npc_id),
        ).fetchall():
            record_user_statement(connection, player_id, npc_id, source_id, content)
        changed = connection.total_changes != before
    return {"status": "updated" if changed else "noop", "schema_enabled": True}


def active_visibility(connection, player_id, npc_id):
    """Read-only, same-transaction visibility. Empty metadata means legacy active."""
    if not has_lifecycle(connection):
        return frozenset(), frozenset()
    blocked_ids, blocked_texts = set(), set()
    for source_id, in connection.execute(
        "SELECT source_message_id FROM memory_lifecycle WHERE player_id=? AND npc_id=?",
        (player_id, npc_id),
    ).fetchall():
        row = _metadata(connection, player_id, npc_id, source_id)
        if row[0] != "active":
            blocked_ids.add(source_id)
            if row[0] == "suppressed":
                blocked_texts.add(normalized(_source(connection, player_id, npc_id, source_id)))
    # Manual suppression covers existing exact copies; supersession concerns
    # original IDs, so a later explicit return to the same value remains usable.
    if blocked_texts:
        for source_id, content in connection.execute(
            "SELECT id,content FROM messages WHERE player_id=? AND npc_id=? AND role='user'",
            (player_id, npc_id),
        ):
            if normalized(content) in blocked_texts:
                blocked_ids.add(source_id)
    return frozenset(blocked_ids), frozenset(blocked_texts)


def source_is_active(source_id, content, visibility):
    ids, texts = visibility
    return source_id not in ids and normalized(content) not in texts


def assistant_is_active(message_id, visibility):
    """Earlier replies cannot have consumed a later hidden source.

    Later replies have incomplete provenance, so retain conservative withholding.
    Duplicate-source IDs are already included in the visibility cutoff.
    """
    return not visibility[0] or message_id < min(visibility[0])


def _validate_active_summary(connection, player, npc):
    # Runtime import avoids a module cycle and adds no migration/write.
    from summary_store import SummaryError, _read_summary, summary_context

    try:
        summary_context(_read_summary(connection, player, npc),
                        visibility=active_visibility(connection, player, npc))
    except SummaryError as error:
        raise LifecycleError(f"Lifecycle change rejected: {error}") from error


def change_memory(player_id, npc_id, source_id, operation, db_path, *, reason="developer request", replacement_id=None):
    """Explicit metadata change. Protection prevents expiry, not deliberate suppression."""
    if operation not in {"suppress", "restore", "protect", "unprotect", "supersede"}:
        raise LifecycleError("Unknown lifecycle operation")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise LifecycleError("A nonempty reason of at most 500 characters is required")
    path = _writable_target(db_path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if not has_lifecycle(connection):
            raise LifecycleError("Initialize lifecycle metadata explicitly first")
        content = _source(connection, player_id, npc_id, source_id)
        registered = _register(connection, player_id, npc_id, source_id, content)
        state, protected, replacement, _hash = _metadata(connection, player_id, npc_id, source_id)
        if operation == "suppress":
            state = "suppressed"
        elif operation == "restore":
            state = "superseded" if replacement else "active"
        elif operation in {"protect", "unprotect"}:
            protected = int(operation == "protect")
        else:
            new_text = _source(connection, player_id, npc_id, replacement_id)
            old_claim, new_claim = personal_claim(content), personal_claim(new_text)
            if (replacement_id <= source_id or not old_claim or not new_claim or not new_claim[2]
                    or old_claim[0] != new_claim[0] or old_claim[1] == new_claim[1]):
                raise LifecycleError("Replacement must be a later explicit correction of the same personal claim")
            if replacement and replacement != replacement_id:
                raise LifecycleError("An existing supersession link cannot be rewritten")
            if not source_is_active(replacement_id, new_text, active_visibility(connection, player_id, npc_id)):
                raise LifecycleError("Replacement must be active")
            _register(connection, player_id, npc_id, replacement_id, new_text)
            state = "suppressed" if state == "suppressed" else "superseded"
            replacement = replacement_id
        changed = _set(connection, player_id, npc_id, source_id, state, protected, replacement, operation, reason) or registered
        _validate_active_summary(connection, player_id, npc_id)
    return {"status": "updated" if changed else "noop", "source_message_id": source_id,
            "state": state, "protected": bool(protected), "superseded_by_id": replacement}


def expire_memories(player_id, npc_id, db_path, *, older_than_days=None, source_ids=(), now=None):
    """Opt-in developer sweep; never expires recognized personal facts or protected rows.

    Age measures metadata enrollment, not the unknown original conversation date.
    Both an age threshold and explicitly reviewed candidate source IDs are required.
    No timer, startup hook, or chat request calls this function.
    """
    if older_than_days is None or not source_ids:
        return {"status": "disabled", "suppressed_source_ids": []}
    if type(older_than_days) is not int or older_than_days < 1:
        raise LifecycleError("Expiry age must be a positive number of days")
    path = _writable_target(db_path)
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise LifecycleError("Expiry time must be timezone-aware")
    cutoff = instant - timedelta(days=older_than_days)
    suppressed = []
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if not has_lifecycle(connection):
            raise LifecycleError("Initialize lifecycle metadata explicitly first")
        for source_id in sorted(set(source_ids)):
            content = _source(connection, player_id, npc_id, source_id)
            metadata = _metadata(connection, player_id, npc_id, source_id)
            if metadata is None:
                raise LifecycleError("Expiry candidates must first be explicitly enrolled")
            if metadata[0] != "active" or metadata[1]:
                continue
            registered = connection.execute("SELECT registered_at FROM memory_lifecycle "
                                            "WHERE player_id=? AND npc_id=? AND source_message_id=?",
                                            (player_id, npc_id, source_id)).fetchone()[0]
            if datetime.fromisoformat(registered) < cutoff and not personal_evidence(content).eligible:
                _set(connection, player_id, npc_id, source_id, "suppressed", 0, None,
                     "expire", "opt-in non-personal enrollment-age expiry")
                suppressed.append(source_id)
    return {"status": "updated" if suppressed else "noop", "suppressed_source_ids": suppressed}


def inspect_lifecycle(player_id, npc_id, db_path):
    """Read-only archive inspection, including implicit active rows and audit events."""
    uri = Path(db_path).expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection, connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        return lifecycle_snapshot(connection, player_id, npc_id)


def lifecycle_snapshot(connection, player_id, npc_id):
    enabled = has_lifecycle(connection)
    visibility = active_visibility(connection, player_id, npc_id)
    entries = []
    for source_id, content in connection.execute(
        "SELECT id,content FROM messages WHERE player_id=? AND npc_id=? AND role='user' ORDER BY id",
        (player_id, npc_id),
    ).fetchall():
        row = _metadata(connection, player_id, npc_id, source_id) if enabled else None
        entries.append({"source_message_id": source_id, "statement": content,
                        "state": row[0] if row else "active", "protected": bool(row[1]) if row else False,
                        "superseded_by_id": row[2] if row else None,
                        "available_for_context": source_is_active(source_id, content, visibility)})
    events = []
    if enabled:
        columns = ("event_id", "source_message_id", "action", "previous_state", "state", "protected",
                   "superseded_by_id", "reason", "created_at")
        events = [dict(zip(columns, row)) for row in connection.execute(
            "SELECT id,source_message_id,action,previous_state,state,protected,superseded_by_id,reason,created_at "
            "FROM memory_lifecycle_events WHERE player_id=? AND npc_id=? ORDER BY id", (player_id, npc_id))]
    return {"player_id": player_id, "npc_id": npc_id, "enabled": enabled, "entries": entries, "events": events,
            "assistant_history_withheld": bool(visibility[0]),
            "assistant_history_cutoff_id": min(visibility[0]) if visibility[0] else None,
            "automatic_expiry_enabled": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--player-id", required=True)
    parser.add_argument("--npc-id", required=True)
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("init")
    commands.add_parser("inspect")
    for operation in ["suppress", "restore", "protect", "unprotect", "supersede"]:
        command = commands.add_parser(operation)
        command.add_argument("--source-id", type=int, required=True)
        command.add_argument("--reason", default="developer request")
        if operation == "supersede":
            command.add_argument("--replacement-id", type=int, required=True)
    expiry = commands.add_parser("expire")
    expiry.add_argument("--older-than-days", type=int)
    expiry.add_argument("--source-id", type=int, action="append", default=[])
    args = parser.parse_args()
    try:
        if args.operation == "init":
            result = initialize_lifecycle(args.player_id, args.npc_id, args.db)
        elif args.operation == "inspect":
            result = inspect_lifecycle(args.player_id, args.npc_id, args.db)
        elif args.operation == "expire":
            result = expire_memories(args.player_id, args.npc_id, args.db,
                                     older_than_days=args.older_than_days, source_ids=args.source_id)
        else:
            result = change_memory(args.player_id, args.npc_id, args.source_id, args.operation, args.db,
                                   reason=args.reason, replacement_id=getattr(args, "replacement_id", None))
    except (LifecycleError, sqlite3.Error) as error:
        parser.exit(1, f"Lifecycle operation failed; transaction rolled back: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
