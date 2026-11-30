"""Basic persistent chat history, scoped to each player/NPC pair."""

import re
import sqlite3
from contextlib import closing
from heapq import nlargest
from pathlib import Path

from memory_lifecycle import active_visibility, lifecycle_snapshot, record_user_statement, source_is_active
from assistant_provenance import assistant_available, capture_context, inspect_snapshot, save_provenance


DEFAULT_DB_PATH = Path(__file__).resolve().with_name("conversation_memory.sqlite3")
RECENT_MESSAGE_LIMIT = 10
MAX_HISTORICAL_MESSAGES = 3
MAX_MEMORY_CHARS = 1500
MAX_EXCERPT_CHARS = 500

# Small English baseline: punctuation splits tokens; repeated words score once.
STOPWORDS = frozenset(
    "a an and are as at be been but by can could did do does for from had has "
    "have he her here hers him his how i if in into is it its me my of on or "
    "our ours please s say she should so some t tell than that the their them "
    "then there these they this those to us was we were what when where which "
    "who why will with would you your yours remember recall re ve ll don".split()
)
WORD_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)


def _keywords(text: str) -> set[str]:
    return {
        word for match in WORD_PATTERN.finditer(text)
        if len(word := match.group().casefold()) > 1 and word not in STOPWORDS
    }


def init_db(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Create the database and index if they do not already exist."""
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id TEXT NOT NULL,
                npc_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS messages_by_pair
            ON messages (player_id, npc_id, id)
            """
        )


def save_conversation(
    player_id: str,
    npc_id: str,
    user_message: str,
    npc_reply: str,
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    context_provenance: dict | None = None,
) -> None:
    """Commit both sides of a successful exchange together, or neither."""
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys=ON")
        statement = "INSERT INTO messages (player_id, npc_id, role, content) VALUES (?, ?, ?, ?)"
        user_id = connection.execute(statement, (player_id, npc_id, "user", user_message)).lastrowid
        assistant_id = connection.execute(statement, (player_id, npc_id, "assistant", npc_reply)).lastrowid
        record_user_statement(connection, player_id, npc_id, user_id, user_message)
        save_provenance(connection, player_id, npc_id, user_id, assistant_id, context_provenance)


def get_recent_messages(
    player_id: str,
    npc_id: str,
    limit: int = RECENT_MESSAGE_LIMIT,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, str]]:
    """Return the newest `limit` messages in oldest-to-newest order."""
    if limit < 0:
        raise ValueError("limit must be non-negative")

    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("BEGIN")
        return _get_recent_messages(connection, player_id, npc_id, limit)


def _get_recent_messages(
    connection: sqlite3.Connection, player_id: str, npc_id: str, limit: int
) -> list[dict[str, str]]:
    return [{"role": role, "content": content} for _, role, content in
            _recent_rows(connection, player_id, npc_id, limit)]


def _recent_rows(connection, player_id, npc_id, limit):
    rows = connection.execute(
        """
        SELECT id, role, content FROM messages
        WHERE player_id = ? AND npc_id = ?
        ORDER BY id DESC LIMIT ?
        """,
        (player_id, npc_id, limit),
    ).fetchall()

    visibility, memo = active_visibility(connection, player_id, npc_id), {}
    return [(source_id, role, content) for source_id, role, content in reversed(rows)
            if (role == "assistant" and assistant_available(connection, player_id, npc_id, source_id, visibility, memo))
            or (role == "user" and source_is_active(source_id, content, visibility))]


def get_chat_context(
    player_id: str,
    npc_id: str,
    query: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> tuple[list[dict[str, str]], list[dict[str, str | int]]]:
    """Phase 1 interface: read recent and keyword context from one snapshot."""
    history, memories, _summary = get_chat_context_with_summary(
        player_id, npc_id, query, db_path, include_summary=False
    )
    return history, memories


def get_chat_context_with_summary(
    player_id: str,
    npc_id: str,
    query: str,
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    include_summary: bool = True,
) -> tuple[list[dict[str, str]], list[dict[str, str | int]], dict | None]:
    """Read all enabled memory blocks from one snapshot, then close it."""
    with closing(sqlite3.connect(db_path)) as connection, connection:
        # Explicit BEGIN is needed: Python's legacy sqlite mode does not begin
        # a transaction for SELECT alone. The first SELECT fixes the snapshot.
        connection.execute("BEGIN")
        return _chat_context_snapshot(connection, player_id, npc_id, query, include_summary)


def _chat_context_snapshot(connection, player_id, npc_id, query, include_summary):
    summary = None
    history = _get_recent_messages(connection, player_id, npc_id, RECENT_MESSAGE_LIMIT)
    memories = _get_relevant_memories(
        connection, player_id, npc_id, query, MAX_HISTORICAL_MESSAGES, MAX_MEMORY_CHARS
    )
    if include_summary:
        # Local import keeps basic history initialization independent of summaries.
        from summary_store import _read_summary, normalized_statement, summary_context

        summary = summary_context(_read_summary(connection, player_id, npc_id), history,
                                  visibility=active_visibility(connection, player_id, npc_id))
        represented = [normalized_statement(m["content"]) for m in history if m["role"] == "user"]
        if summary:
            represented.extend(normalized_statement(e["statement"]) for e in summary["entries"])
        memories = [m for m in memories if normalized_statement(m["content"]) not in represented]
    return history, memories, summary


def get_generation_context(player_id, npc_id, query, db_path=DEFAULT_DB_PATH, *, include_summary=True):
    """Capture generation inputs and their IDs in one short read transaction.

    The legacy two- and three-value context interfaces remain unchanged. No
    transaction stays open during model generation; publication validates hashes.
    """
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("BEGIN")
        history, memories, summary = _chat_context_snapshot(connection, player_id, npc_id, query, include_summary)
        rows = _recent_rows(connection, player_id, npc_id, RECENT_MESSAGE_LIMIT)
        if history != [{"role": role, "content": content} for _, role, content in rows]:
            from assistant_provenance import ProvenanceError
            raise ProvenanceError("Captured history differs from supplied history")
        capture = capture_context(connection, player_id, npc_id, query, rows, memories, summary)
        return history, memories, summary, capture


def inspect_chat_context(player_id, npc_id, query, db_path, *, include_summary):
    """Read-only developer preview; all data belongs to one SQLite snapshot."""
    from summary_store import _read_summary, review_summary_retention

    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("BEGIN")
        _history, memories, summary = _chat_context_snapshot(
            connection, player_id, npc_id, query, include_summary
        )
        rows = connection.execute(
            "SELECT id, role, content FROM messages WHERE player_id=? AND npc_id=? ORDER BY id DESC LIMIT ?",
            (player_id, npc_id, RECENT_MESSAGE_LIMIT),
        ).fetchall()
        saved = _read_summary(connection, player_id, npc_id)
        lifecycle = lifecycle_snapshot(connection, player_id, npc_id)
        provenance = inspect_snapshot(connection, player_id, npc_id, [r[0] for r in reversed(rows) if r[1] == "assistant"])
    return {
        "player_id": player_id, "npc_id": npc_id, "query": query,
        "recent_messages": [dict(zip(("message_id", "role", "content"), row)) for row in reversed(rows)],
        "keyword_memories": memories, "summary_context": summary,
        "saved_summary": saved, "summary_context_enabled": include_summary,
        "summary_retention_review": review_summary_retention(saved),
        "active_recent_messages": _history,
        "memory_lifecycle": lifecycle,
        "assistant_context_provenance": provenance,
        "context_kind": "preview_for_next_request",
    }


def _memory_excerpt(content: str, keywords: set[str], budget: int) -> str:
    """Keep the best matching sentence and nearby context, verbatim and bounded."""
    if len(content) <= budget:
        return content

    # Basic sentence boundaries, not a language parser. Later sentences win
    # equal-overlap ties so an early topic mention cannot always dominate.
    sentences = list(re.finditer(r"[^.!?\n]+(?:[.!?]+|\n|$)", content))
    sentence = max(
        sentences,
        key=lambda part: (len(keywords & _keywords(part.group())), part.start()),
    )
    start, end = sentence.span()
    if end - start <= budget:
        index = sentences.index(sentence)
        if (index > 0
                and keywords & _keywords(sentences[index - 1].group())
                and end - sentences[index - 1].start() <= budget):
            start = sentences[index - 1].start()
        if (index + 1 < len(sentences)
                and keywords & _keywords(sentences[index + 1].group())
                and sentences[index + 1].end() - start <= budget):
            end = sentences[index + 1].end()
        return content[start:end].strip()

    # A sentence itself may exceed the cap. Compare short windows around every
    # matching token, rather than blindly keeping its first topic mention.
    starts = {
        max(start, min(part.start() - budget // 4, end - budget))
        for part in WORD_PATTERN.finditer(content, start, end)
        if part.group().casefold() in keywords
    }
    window_start = max(
        starts,
        key=lambda offset: (
            len(keywords & _keywords(content[offset:offset + budget])), offset
        ),
    )
    return content[window_start:window_start + budget]


def get_relevant_memories(
    player_id: str,
    npc_id: str,
    query: str,
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    limit: int = MAX_HISTORICAL_MESSAGES,
    max_chars: int = MAX_MEMORY_CHARS,
) -> list[dict[str, str | int]]:
    """Retrieve bounded excerpts of relevant older user statements, best first.

    Score distinct non-stopword overlap, breaking ties by newer insertion ID.
    Exclude the latest ten messages of either role before considering users.
    This reads existing history only; it never generates or persists memories.
    """
    if limit < 0 or max_chars < 0:
        raise ValueError("limit and max_chars must be non-negative")
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("BEGIN")
        return _get_relevant_memories(
            connection, player_id, npc_id, query, limit, max_chars
        )


def _get_relevant_memories(
    connection: sqlite3.Connection,
    player_id: str,
    npc_id: str,
    query: str,
    limit: int,
    max_chars: int,
) -> list[dict[str, str | int]]:
    keywords = _keywords(query)
    limit = min(limit, MAX_HISTORICAL_MESSAGES)
    remaining = min(max_chars, MAX_MEMORY_CHARS)
    if not keywords or not limit or not remaining:
        return []

    rows = connection.execute(
        """
        SELECT id, content FROM messages
        WHERE player_id = ? AND npc_id = ? AND role = 'user'
          AND id NOT IN (
              SELECT id FROM messages
              WHERE player_id = ? AND npc_id = ?
              ORDER BY id DESC LIMIT ?
          )
        """,
        (player_id, npc_id, player_id, npc_id, RECENT_MESSAGE_LIMIT),
    )
    visibility = active_visibility(connection, player_id, npc_id)
    # Stream the archive and retain only the best three candidates in memory.
    ranked = nlargest(
        limit,
        (
            (score, message_id, content)
            for message_id, content in rows
            if source_is_active(message_id, content, visibility)
            and (score := len(keywords & _keywords(content))) > 0
        ),
    )

    memories = []
    for _score, message_id, content in ranked:
        if not remaining:
            break
        budget = min(MAX_EXCERPT_CHARS, remaining)
        excerpt = _memory_excerpt(content, keywords, budget)
        memories.append({"message_id": message_id, "content": excerpt})
        remaining -= len(excerpt)
    return memories
