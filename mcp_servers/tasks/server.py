"""
Tasks MCP Server — port 8005
Tools: create_task, list_tasks, update_task, delete_task, get_task
SQLite-backed task/planning board.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "./data/ai_ops.db")
PORT = int(os.getenv("TASKS_MCP_PORT", "8005"))

server = Server("tasks-mcp")


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""
        CREATE TABLE IF NOT EXISTS agent_tasks (
            id          TEXT PRIMARY KEY,
            title       TEXT NOT NULL,
            description TEXT,
            status      TEXT DEFAULT 'todo',
            priority    TEXT DEFAULT 'medium',
            owner       TEXT,
            due_date    TEXT,
            tags        TEXT DEFAULT '[]',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        )
    """)
    c.commit()
    return c


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="create_task",
            description="Create a new task on the planning board",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                    "owner": {"type": "string"},
                    "due_date": {"type": "string", "description": "ISO date string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title"],
            },
        ),
        types.Tool(
            name="list_tasks",
            description="List tasks, optionally filtered by status or owner",
            inputSchema={
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["todo", "in_progress", "done", "blocked"]},
                    "owner": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
        ),
        types.Tool(
            name="update_task",
            description="Update a task's fields (status, description, owner, etc.)",
            inputSchema={
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "status": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string"},
                    "owner": {"type": "string"},
                },
                "required": ["id"],
            },
        ),
        types.Tool(
            name="delete_task",
            description="Delete a task by ID",
            inputSchema={
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
        ),
        types.Tool(
            name="get_task",
            description="Get details of a specific task by ID",
            inputSchema={
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    conn = _conn()
    now = datetime.utcnow().isoformat()

    try:
        if name == "create_task":
            task_id = str(uuid.uuid4())[:8]
            conn.execute(
                """INSERT INTO agent_tasks
                   (id, title, description, priority, owner, due_date, tags, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    arguments["title"],
                    arguments.get("description", ""),
                    arguments.get("priority", "medium"),
                    arguments.get("owner", ""),
                    arguments.get("due_date", ""),
                    json.dumps(arguments.get("tags", [])),
                    now, now,
                ),
            )
            conn.commit()
            return [types.TextContent(type="text", text=f"Created task {task_id}: {arguments['title']}")]

        if name == "list_tasks":
            clauses, params = [], []
            if "status" in arguments:
                clauses.append("status = ?")
                params.append(arguments["status"])
            if "owner" in arguments:
                clauses.append("owner = ?")
                params.append(arguments["owner"])
            where = "WHERE " + " AND ".join(clauses) if clauses else ""
            limit = int(arguments.get("limit", 50))
            cur = conn.execute(
                f"SELECT * FROM agent_tasks {where} ORDER BY created_at DESC LIMIT ?",  # noqa: S608
                params + [limit],
            )
            rows = [dict(r) for r in cur.fetchall()]
            return [types.TextContent(type="text", text=json.dumps(rows, indent=2))]

        if name == "update_task":
            task_id = arguments.pop("id")
            arguments["updated_at"] = now
            sets = ", ".join(f"{k} = ?" for k in arguments)
            conn.execute(
                f"UPDATE agent_tasks SET {sets} WHERE id = ?",  # noqa: S608
                list(arguments.values()) + [task_id],
            )
            conn.commit()
            return [types.TextContent(type="text", text=f"Updated task {task_id}")]

        if name == "delete_task":
            conn.execute("DELETE FROM agent_tasks WHERE id = ?", (arguments["id"],))
            conn.commit()
            return [types.TextContent(type="text", text=f"Deleted task {arguments['id']}")]

        if name == "get_task":
            cur = conn.execute("SELECT * FROM agent_tasks WHERE id = ?", (arguments["id"],))
            row = cur.fetchone()
            if not row:
                return [types.TextContent(type="text", text=f"Task not found: {arguments['id']}")]
            return [types.TextContent(type="text", text=json.dumps(dict(row), indent=2))]

    except Exception as exc:
        return [types.TextContent(type="text", text=f"Error: {exc}")]
    finally:
        conn.close()

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
