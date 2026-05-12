"""
Filesystem MCP Server — port 8001
Tools: read_file, write_file, list_files, search_files, delete_file
All paths are sandboxed inside WORKSPACE_ROOT.
"""

import os
from pathlib import Path

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

WORKSPACE_ROOT = Path(os.getenv("WORKSPACE_ROOT", "./data/workspace")).resolve()
PORT = int(os.getenv("FILESYSTEM_MCP_PORT", "8001"))

server = Server("filesystem-mcp")


def _safe_path(relative: str) -> Path:
    """Resolve path and ensure it stays inside WORKSPACE_ROOT."""
    resolved = (WORKSPACE_ROOT / relative).resolve()
    if not str(resolved).startswith(str(WORKSPACE_ROOT)):
        raise ValueError(f"Path '{relative}' escapes workspace root")
    return resolved


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="read_file",
            description="Read the contents of a file inside the workspace",
            inputSchema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative file path"}},
                "required": ["path"],
            },
        ),
        types.Tool(
            name="write_file",
            description="Write (create or overwrite) a file inside the workspace",
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        ),
        types.Tool(
            name="list_files",
            description="List files matching a glob pattern in the workspace",
            inputSchema={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Glob pattern (default '**/*')"},
                    "base": {"type": "string", "description": "Sub-directory to search in"},
                },
            },
        ),
        types.Tool(
            name="search_files",
            description="Search for a text string inside workspace files",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "pattern": {"type": "string", "description": "File glob filter"},
                },
                "required": ["query"],
            },
        ),
        types.Tool(
            name="delete_file",
            description="Delete a file from the workspace",
            inputSchema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

    if name == "read_file":
        p = _safe_path(arguments["path"])
        if not p.exists():
            return [types.TextContent(type="text", text=f"Error: not found: {arguments['path']}")]
        return [types.TextContent(type="text", text=p.read_text(encoding="utf-8", errors="replace"))]

    if name == "write_file":
        p = _safe_path(arguments["path"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(arguments["content"], encoding="utf-8")
        return [types.TextContent(type="text", text=f"OK — wrote {len(arguments['content'])} bytes to {arguments['path']}")]

    if name == "list_files":
        base = WORKSPACE_ROOT / arguments.get("base", "")
        pattern = arguments.get("pattern", "**/*")
        files = sorted(
            str(p.relative_to(WORKSPACE_ROOT))
            for p in base.glob(pattern)
            if p.is_file()
        )
        return [types.TextContent(type="text", text="\n".join(files) or "(empty)")]

    if name == "search_files":
        query = arguments["query"].lower()
        pattern = arguments.get("pattern", "**/*")
        hits: list[str] = []
        for p in WORKSPACE_ROOT.glob(pattern):
            if not p.is_file():
                continue
            try:
                for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
                    if query in line.lower():
                        hits.append(f"{p.relative_to(WORKSPACE_ROOT)}:{i}: {line.strip()}")
                        if len(hits) >= 100:
                            break
            except Exception:
                pass
        return [types.TextContent(type="text", text="\n".join(hits) or "No matches")]

    if name == "delete_file":
        p = _safe_path(arguments["path"])
        if p.exists():
            p.unlink()
            return [types.TextContent(type="text", text=f"Deleted {arguments['path']}")]
        return [types.TextContent(type="text", text=f"Not found: {arguments['path']}")]

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
