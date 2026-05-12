import json
from datetime import datetime
from typing import Any

import aiosqlite


class MemoryStore:
    """
    SQLite-backed store for agent memory, tasks, tool call logs, and observations.
    Acts as the shared state layer — prevents duplicate actions across agents.
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.db: aiosqlite.Connection | None = None

    async def initialize(self) -> None:
        import os
        os.makedirs(os.path.dirname(self.db_path) if os.path.dirname(self.db_path) else ".", exist_ok=True)
        self.db = await aiosqlite.connect(self.db_path)
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self._create_tables()

    async def _create_tables(self) -> None:
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                key       TEXT UNIQUE NOT NULL,
                value     TEXT NOT NULL,
                metadata  TEXT DEFAULT '{}',
                agent_id  TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id           TEXT PRIMARY KEY,
                description  TEXT NOT NULL,
                status       TEXT DEFAULT 'pending',
                result       TEXT,
                iterations   INTEGER DEFAULT 0,
                token_count  INTEGER DEFAULT 0,
                started_at   TEXT,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS tool_calls (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id    TEXT NOT NULL,
                tool_name  TEXT NOT NULL,
                arguments  TEXT NOT NULL,
                result     TEXT,
                latency_ms REAL,
                status     TEXT DEFAULT 'success',
                error      TEXT,
                called_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS observations (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id    TEXT,
                event_type TEXT NOT NULL,
                data       TEXT NOT NULL,
                timestamp  TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tool_calls_task ON tool_calls(task_id);
            CREATE INDEX IF NOT EXISTS idx_observations_task ON observations(task_id);
        """)
        await self.db.commit()

    # ── Memory CRUD ───────────────────────────────────────────────────────────

    async def set_memory(
        self,
        key: str,
        value: Any,
        agent_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        now = datetime.utcnow().isoformat()
        await self.db.execute(
            """
            INSERT INTO memories (key, value, metadata, agent_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value      = excluded.value,
                metadata   = excluded.metadata,
                agent_id   = excluded.agent_id,
                updated_at = excluded.updated_at
            """,
            (key, json.dumps(value), json.dumps(metadata or {}), agent_id, now, now),
        )
        await self.db.commit()

    async def get_memory(self, key: str) -> Any | None:
        async with self.db.execute(
            "SELECT value FROM memories WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return json.loads(row[0]) if row else None

    async def delete_memory(self, key: str) -> None:
        await self.db.execute("DELETE FROM memories WHERE key = ?", (key,))
        await self.db.commit()

    async def list_memories(self, limit: int = 50) -> list[dict]:
        async with self.db.execute(
            """SELECT id, key, value, metadata, agent_id, created_at, updated_at
               FROM memories ORDER BY updated_at DESC LIMIT ?""",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "id": r[0], "key": r[1], "value": json.loads(r[2]),
                "metadata": json.loads(r[3]), "agent_id": r[4],
                "created_at": r[5], "updated_at": r[6],
            }
            for r in rows
        ]

    # ── Tasks ────────────────────────────────────────────────────────────────

    async def create_task(self, task_id: str, description: str) -> None:
        await self.db.execute(
            "INSERT OR IGNORE INTO tasks (id, description, status, started_at) VALUES (?, ?, 'running', ?)",
            (task_id, description, datetime.utcnow().isoformat()),
        )
        await self.db.commit()

    async def update_task(
        self,
        task_id: str,
        status: str,
        result: str | None = None,
        iterations: int = 0,
        token_count: int = 0,
    ) -> None:
        await self.db.execute(
            """UPDATE tasks SET status=?, result=?, iterations=?, token_count=?, completed_at=?
               WHERE id=?""",
            (status, result, iterations, token_count, datetime.utcnow().isoformat(), task_id),
        )
        await self.db.commit()

    async def list_tasks(self, limit: int = 20) -> list[dict]:
        async with self.db.execute(
            """SELECT id, description, status, result, iterations, token_count, started_at, completed_at
               FROM tasks ORDER BY started_at DESC LIMIT ?""",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "id": r[0], "description": r[1], "status": r[2], "result": r[3],
                "iterations": r[4], "token_count": r[5], "started_at": r[6], "completed_at": r[7],
            }
            for r in rows
        ]

    # ── Tool call log ─────────────────────────────────────────────────────────

    async def log_tool_call(
        self,
        task_id: str,
        tool_name: str,
        arguments: dict,
        result: Any,
        latency_ms: float,
        status: str = "success",
        error: str | None = None,
    ) -> None:
        await self.db.execute(
            """INSERT INTO tool_calls
               (task_id, tool_name, arguments, result, latency_ms, status, error, called_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id, tool_name, json.dumps(arguments),
                json.dumps(result), latency_ms, status, error,
                datetime.utcnow().isoformat(),
            ),
        )
        await self.db.commit()

    async def check_duplicate_action(
        self, task_id: str, tool_name: str, arguments: dict
    ) -> bool:
        """Return True if this exact tool+args succeeded earlier in this task."""
        async with self.db.execute(
            """SELECT COUNT(*) FROM tool_calls
               WHERE task_id=? AND tool_name=? AND arguments=? AND status='success'""",
            (task_id, tool_name, json.dumps(arguments)),
        ) as cur:
            row = await cur.fetchone()
            return row[0] > 0

    # ── Observations ──────────────────────────────────────────────────────────

    async def log_observation(self, task_id: str | None, event_type: str, data: dict) -> None:
        await self.db.execute(
            "INSERT INTO observations (task_id, event_type, data, timestamp) VALUES (?, ?, ?, ?)",
            (task_id, event_type, json.dumps(data), datetime.utcnow().isoformat()),
        )
        await self.db.commit()

    async def get_observations(self, limit: int = 100) -> list[dict]:
        async with self.db.execute(
            """SELECT id, task_id, event_type, data, timestamp
               FROM observations ORDER BY timestamp DESC LIMIT ?""",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "id": r[0], "task_id": r[1], "event_type": r[2],
                "data": json.loads(r[3]), "timestamp": r[4],
            }
            for r in rows
        ]

    async def get_task_observations(self, task_id: str) -> list[dict]:
        async with self.db.execute(
            "SELECT event_type, data, timestamp FROM observations WHERE task_id=? ORDER BY timestamp",
            (task_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [{"event_type": r[0], "data": json.loads(r[1]), "timestamp": r[2]} for r in rows]

    async def close(self) -> None:
        if self.db:
            await self.db.close()
