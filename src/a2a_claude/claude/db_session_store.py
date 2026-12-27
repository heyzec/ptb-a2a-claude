from __future__ import annotations

from typing import override

from claude_agent_sdk import SessionKey, SessionStore, SessionStoreEntry
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

TABLE_NAME = "transcript_entries"

INSERT_SQL = (
    f"INSERT INTO {TABLE_NAME} (session_id, subpath, entry) VALUES (%s, %s, %s)"
)
SELECT_SQL = f"SELECT entry FROM {TABLE_NAME} WHERE session_id = %s AND subpath = %s ORDER BY seq"


class DbSessionStore(SessionStore):
    """Postgres implementation of Claude SDK's SessionStore protocol.
    Each session's transcript is saved into DB."""

    _pool: AsyncConnectionPool

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @override
    async def append(self, key: SessionKey, entries: list[SessionStoreEntry]) -> None:
        """Save new transcript entries for a session."""
        rows = [
            (key["session_id"], key.get("subpath", ""), Jsonb(entry))
            for entry in entries
        ]
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(INSERT_SQL, rows)

    @override
    async def load(self, key: SessionKey) -> list[SessionStoreEntry] | None:
        """Load all transcript entries of a session."""
        # We ignore project_key which the SDK derives from working dir.
        async with self._pool.connection() as conn, conn.cursor() as cur:
            _ = await cur.execute(
                SELECT_SQL, (key["session_id"], key.get("subpath", ""))
            )
            rows: list[tuple[SessionStoreEntry]] = await cur.fetchall()
        if not rows:
            return None
        return [entry for (entry,) in rows]
