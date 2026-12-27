from __future__ import annotations

from typing import override

from a2a.server.context import ServerCallContext
from a2a.server.tasks import TaskStore
from a2a.types import ListTasksRequest, ListTasksResponse, Task, TaskState
from google.protobuf.json_format import MessageToDict, ParseDict
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

TABLE_NAME = "tasks"

SAVE_SQL = f"""
INSERT INTO {TABLE_NAME} (id, context_id, state, task)
VALUES (%s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET state = EXCLUDED.state, task = EXCLUDED.task
"""
GET_SQL = f"SELECT task FROM {TABLE_NAME} WHERE id = %s"
LIST_SQL = f"SELECT task FROM {TABLE_NAME} WHERE (%s::text IS NULL OR context_id = %s)"
DELETE_SQL = f"DELETE FROM {TABLE_NAME} WHERE id = %s"


class DbTaskStore(TaskStore):
    """Postgres implementation of A2A's TaskStore interface.
    Each task is saved into DB as one row."""

    _pool: AsyncConnectionPool

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @override
    async def save(self, task: Task, context: ServerCallContext) -> None:
        """Saves or updates a task in the DB."""
        row = (
            task.id,
            task.context_id,
            TaskState.Name(task.status.state),
            Jsonb(MessageToDict(task)),
        )
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(SAVE_SQL, row)

    @override
    async def get(self, task_id: str, context: ServerCallContext) -> Task | None:
        """Retrieves a task from the DB by ID."""
        async with self._pool.connection() as conn, conn.cursor() as cur:
            _ = await cur.execute(GET_SQL, (task_id,))
            row = await cur.fetchone()
        if row is None:
            return None
        return _task(row[0])

    @override
    async def list(
        self, params: ListTasksRequest, context: ServerCallContext
    ) -> ListTasksResponse:
        """Retrieves a list of tasks from the DB, filtered by params.
        Paging is not supported."""
        context_id = params.context_id or None
        async with self._pool.connection() as conn, conn.cursor() as cur:
            _ = await cur.execute(LIST_SQL, (context_id, context_id))
            rows: list[tuple[dict]] = await cur.fetchall()
        tasks = [_task(raw) for (raw,) in rows]
        return ListTasksResponse(
            tasks=tasks, total_size=len(tasks), page_size=len(tasks)
        )

    @override
    async def delete(self, task_id: str, context: ServerCallContext) -> None:
        """Deletes a task from the DB by ID."""
        async with self._pool.connection() as conn, conn.cursor() as cur:
            _ = await cur.execute(DELETE_SQL, (task_id,))


def _task(raw: dict) -> Task:
    task = Task()
    ParseDict(raw, task)
    return task
