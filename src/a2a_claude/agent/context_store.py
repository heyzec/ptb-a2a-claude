from __future__ import annotations

from psycopg_pool import AsyncConnectionPool

TABLE_NAME = "contexts"

LOAD_SQL = f"SELECT session_id FROM {TABLE_NAME} WHERE context_id = %s"
SAVE_SQL = f"""
INSERT INTO {TABLE_NAME} (context_id, session_id)
VALUES (%s, %s)
ON CONFLICT (context_id) DO UPDATE SET session_id = EXCLUDED.session_id
"""


class ContextStore:
    """Postgres-backed map from an A2A contextId to its Claude session_id."""

    _pool: AsyncConnectionPool

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def load(self, context_id: str) -> str | None:
        """The session_id for this context, or None if the context has no session yet."""
        async with self._pool.connection() as conn, conn.cursor() as cur:
            _ = await cur.execute(LOAD_SQL, (context_id,))
            row = await cur.fetchone()
        return row[0] if row else None

    async def save(self, context_id: str, session_id: str) -> None:
        """Set the session for this context, replacing any earlier one."""
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(SAVE_SQL, (context_id, session_id))
