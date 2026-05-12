"""
Database MCP Server — port 8003
Tools: db_query, db_execute, db_list_tables, db_describe_table
Uses SQLite by default; swap connection string for Postgres.
"""

import json
import os
import sqlite3

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

DB_PATH = os.getenv("DB_PATH", "./data/ai_ops.db")
PORT = int(os.getenv("DATABASE_MCP_PORT", "8003"))

server = Server("database-mcp")


def _connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) if os.path.dirname(DB_PATH) else ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="db_query",
            description="Run a SELECT query and return results as JSON",
            inputSchema={
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "SELECT statement"},
                    "params": {"type": "array", "description": "Bind parameters", "items": {}},
                },
                "required": ["sql"],
            },
        ),
        types.Tool(
            name="db_execute",
            description="Execute an INSERT/UPDATE/DELETE statement",
            inputSchema={
                "type": "object",
                "properties": {
                    "sql": {"type": "string"},
                    "params": {"type": "array", "items": {}},
                },
                "required": ["sql"],
            },
        ),
        types.Tool(
            name="db_list_tables",
            description="List all tables in the database",
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="db_describe_table",
            description="Show columns and types of a table",
            inputSchema={
                "type": "object",
                "properties": {"table": {"type": "string"}},
                "required": ["table"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    conn = _connect()
    try:
        if name == "db_query":
            params = arguments.get("params", [])
            cur = conn.execute(arguments["sql"], params)
            rows = [dict(r) for r in cur.fetchall()]
            return [types.TextContent(type="text", text=json.dumps(rows, indent=2, default=str))]

        if name == "db_execute":
            params = arguments.get("params", [])
            cur = conn.execute(arguments["sql"], params)
            conn.commit()
            return [types.TextContent(type="text", text=f"OK — {cur.rowcount} row(s) affected")]

        if name == "db_list_tables":
            cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            tables = [r[0] for r in cur.fetchall()]
            return [types.TextContent(type="text", text="\n".join(tables) or "(no tables)")]

        if name == "db_describe_table":
            table = arguments["table"]
            cur = conn.execute(f"PRAGMA table_info('{table}')")  # noqa: S608 — table name from agent, not user input
            cols = [f"{r['name']} {r['type']}" for r in cur.fetchall()]
            return [types.TextContent(type="text", text="\n".join(cols) or f"Table '{table}' not found")]

    except Exception as exc:
        return [types.TextContent(type="text", text=f"DB error: {exc}")]
    finally:
        conn.close()

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
