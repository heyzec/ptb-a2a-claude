-- Storage for the library. Every statement is idempotent.

-- Claude transcripts (DbSessionStore)
CREATE TABLE IF NOT EXISTS transcript_entries (
    seq         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id  TEXT NOT NULL,
    subpath     TEXT NOT NULL DEFAULT '',
    entry       JSONB NOT NULL
);

-- contextId -> Claude session_id (executor)
CREATE TABLE IF NOT EXISTS contexts (
    context_id  TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL
);

-- A2A tasks (DbTaskStore)
CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    context_id  TEXT NOT NULL,
    state       TEXT NOT NULL,
    task        JSONB NOT NULL
);
