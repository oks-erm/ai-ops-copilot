"""
Memory MCP Server — port 8006  ← MOST IMPORTANT
Shared state layer that prevents conflicting actions across agents.

Tools: memory_set, memory_get, memory_delete, memory_list, memory_search,
       memory_check_ownership, memory_claim_ownership

This is what makes a multi-agent setup advanced:
  Agent A claims ownership of 'deployment-config'
  Agent B checks ownership → sees Agent A → avoids conflict
"""

import json
import os
import sqlite3
from datetime import datetime

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "./data/ai_ops.db")
PORT = int(os.getenv("MEMORY_MCP_PORT", "8006"))

server = Server("memory-mcp")


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            key        TEXT UNIQUE NOT NULL,
            value      TEXT NOT NULL,
            metadata   TEXT DEFAULT '{}',
            agent_id   TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS ownership (
            resource   TEXT PRIMARY KEY,
            agent_id   TEXT NOT NULL,
            reason     TEXT,
            claimed_at TEXT NOT NULL,
            expires_at TEXT
        )
    """)
    c.commit()
    return c


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="memory_set",
            description="Store a value in shared memory under a key",
            inputSchema={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {},
                    "agent_id": {"type": "string"},
                    "metadata": {"type": "object"},
                },
                "required": ["key", "value"],
            },
        ),
        types.Tool(
            name="memory_get",
            description="Retrieve a value from shared memory by key",
            inputSchema={
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        ),
        types.Tool(
            name="memory_delete",
            description="Delete a key from shared memory",
            inputSchema={
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        ),
        types.Tool(
            name="memory_list",
            description="List all memory entries, optionally filtered by agent",
            inputSchema={
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "prefix": {"type": "string", "description": "Key prefix filter"},
                    "limit": {"type": "integer"},
                },
            },
        ),
        types.Tool(
            name="memory_search",
            description="Search memory values for a text string",
            inputSchema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        ),
        types.Tool(
            name="memory_claim_ownership",
            description="Claim exclusive ownership of a resource to prevent conflicting actions",
            inputSchema={
                "type": "object",
                "properties": {
                    "resource": {"type": "string", "description": "Resource identifier"},
                    "agent_id": {"type": "string"},
                    "reason": {"type": "string"},
                    "expires_at": {"type": "string", "description": "ISO datetime when claim expires"},
                },
                "required": ["resource", "agent_id"],
            },
        ),
        types.Tool(
            name="memory_check_ownership",
            description="Check if a resource is owned by another agent (conflict detection)",
            inputSchema={
                "type": "object",
                "properties": {"resource": {"type": "string"}},
                "required": ["resource"],
            },
        ),
        types.Tool(
            name="memory_release_ownership",
            description="Release ownership of a resource when done",
            inputSchema={
                "type": "object",
                "properties": {
                    "resource": {"type": "string"},
                    "agent_id": {"type": "string"},
                },
                "required": ["resource", "agent_id"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    conn = _conn()
    now = datetime.utcnow().isoformat()

    try:
        if name == "memory_set":
            conn.execute(
                """INSERT INTO memories (key, value, metadata, agent_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                     value=excluded.value, metadata=excluded.metadata,
                     agent_id=excluded.agent_id, updated_at=excluded.updated_at""",
                (
                    arguments["key"],
                    json.dumps(arguments["value"]),
                    json.dumps(arguments.get("metadata", {})),
                    arguments.get("agent_id"),
                    now, now,
                ),
            )
            conn.commit()
            return [types.TextContent(type="text", text=f"Stored key: {arguments['key']}")]

        if name == "memory_get":
            cur = conn.execute("SELECT value, agent_id, updated_at FROM memories WHERE key=?", (arguments["key"],))
            row = cur.fetchone()
            if not row:
                return [types.TextContent(type="text", text="null")]
            return [types.TextContent(type="text", text=json.dumps({
                "value": json.loads(row["value"]),
                "agent_id": row["agent_id"],
                "updated_at": row["updated_at"],
            }))]

        if name == "memory_delete":
            conn.execute("DELETE FROM memories WHERE key=?", (arguments["key"],))
            conn.commit()
            return [types.TextContent(type="text", text=f"Deleted: {arguments['key']}")]

        if name == "memory_list":
            clauses, params = [], []
            if "agent_id" in arguments:
                clauses.append("agent_id = ?")
                params.append(arguments["agent_id"])
            if "prefix" in arguments:
                clauses.append("key LIKE ?")
                params.append(arguments["prefix"] + "%")
            where = "WHERE " + " AND ".join(clauses) if clauses else ""
            limit = int(arguments.get("limit", 50))
            cur = conn.execute(
                f"SELECT key, value, agent_id, updated_at FROM memories {where} ORDER BY updated_at DESC LIMIT ?",  # noqa: S608
                params + [limit],
            )
            rows = [{"key": r["key"], "value": json.loads(r["value"]),
                     "agent_id": r["agent_id"], "updated_at": r["updated_at"]} for r in cur.fetchall()]
            return [types.TextContent(type="text", text=json.dumps(rows, indent=2))]

        if name == "memory_search":
            query = arguments["query"].lower()
            cur = conn.execute("SELECT key, value, agent_id FROM memories")
            hits = []
            for row in cur.fetchall():
                if query in row["value"].lower() or query in row["key"].lower():
                    hits.append({"key": row["key"], "value": json.loads(row["value"]), "agent_id": row["agent_id"]})
            return [types.TextContent(type="text", text=json.dumps(hits[:20], indent=2))]

        if name == "memory_claim_ownership":
            resource = arguments["resource"]
            # Check existing non-expired claim
            cur = conn.execute(
                "SELECT agent_id, claimed_at, expires_at FROM ownership WHERE resource=?", (resource,)
            )
            existing = cur.fetchone()
            if existing:
                exp = existing["expires_at"]
                if not exp or exp > now:
                    return [types.TextContent(type="text", text=json.dumps({
                        "claimed": False,
                        "owner": existing["agent_id"],
                        "claimed_at": existing["claimed_at"],
                        "message": f"Resource '{resource}' is already owned by {existing['agent_id']}",
                    }))]
            conn.execute(
                """INSERT INTO ownership (resource, agent_id, reason, claimed_at, expires_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(resource) DO UPDATE SET
                     agent_id=excluded.agent_id, reason=excluded.reason,
                     claimed_at=excluded.claimed_at, expires_at=excluded.expires_at""",
                (resource, arguments["agent_id"], arguments.get("reason", ""), now, arguments.get("expires_at")),
            )
            conn.commit()
            return [types.TextContent(type="text", text=json.dumps({
                "claimed": True, "resource": resource, "agent_id": arguments["agent_id"],
            }))]

        if name == "memory_check_ownership":
            resource = arguments["resource"]
            cur = conn.execute(
                "SELECT agent_id, reason, claimed_at, expires_at FROM ownership WHERE resource=?", (resource,)
            )
            row = cur.fetchone()
            if not row:
                return [types.TextContent(type="text", text=json.dumps({"owned": False, "resource": resource}))]
            exp = row["expires_at"]
            if exp and exp <= now:
                conn.execute("DELETE FROM ownership WHERE resource=?", (resource,))
                conn.commit()
                return [types.TextContent(type="text", text=json.dumps({"owned": False, "resource": resource, "note": "claim expired"}))]
            return [types.TextContent(type="text", text=json.dumps({
                "owned": True, "resource": resource,
                "owner": row["agent_id"], "reason": row["reason"], "claimed_at": row["claimed_at"],
            }))]

        if name == "memory_release_ownership":
            conn.execute(
                "DELETE FROM ownership WHERE resource=? AND agent_id=?",
                (arguments["resource"], arguments["agent_id"]),
            )
            conn.commit()
            return [types.TextContent(type="text", text=f"Released ownership of {arguments['resource']}")]

    except Exception as exc:
        return [types.TextContent(type="text", text=f"Error: {exc}")]
    finally:
        conn.close()

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
