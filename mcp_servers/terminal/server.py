"""
Terminal MCP Server — port 8004
Tools: run_command, run_script
Sandboxed: commands run inside WORKSPACE_ROOT with a timeout.
Requires FULL permission level in the safety layer.
"""

import asyncio
import os
from pathlib import Path

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

WORKSPACE_ROOT = Path(os.getenv("WORKSPACE_ROOT", "./data/workspace")).resolve()
PORT = int(os.getenv("TERMINAL_MCP_PORT", "8004"))
CMD_TIMEOUT = int(os.getenv("CMD_TIMEOUT", "30"))

# Commands that are never allowed regardless of permission
BLOCKLIST = {"rm -rf", "sudo", "dd ", "mkfs", "shutdown", "reboot", "curl | sh", "wget | sh"}

server = Server("terminal-mcp")


def _is_blocked(cmd: str) -> bool:
    lower = cmd.lower()
    return any(b in lower for b in BLOCKLIST)


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="run_command",
            description="Run a shell command inside the sandboxed workspace directory",
            inputSchema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute"},
                    "timeout": {"type": "integer", "description": f"Timeout in seconds (default {CMD_TIMEOUT})"},
                },
                "required": ["command"],
            },
        ),
        types.Tool(
            name="run_script",
            description="Write a shell script to a temp file and execute it in the workspace",
            inputSchema={
                "type": "object",
                "properties": {
                    "script": {"type": "string", "description": "Shell script content"},
                    "timeout": {"type": "integer"},
                },
                "required": ["script"],
            },
        ),
    ]


async def _exec(cmd: str, cwd: Path, timeout: int) -> str:
    if _is_blocked(cmd):
        return f"BLOCKED: command matched security blocklist"
    try:
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(cwd),
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        output = stdout.decode(errors="replace").strip()
        return f"Exit {proc.returncode}\n{output}" if output else f"Exit {proc.returncode}"
    except asyncio.TimeoutError:
        return f"TIMEOUT: command exceeded {timeout}s"
    except Exception as exc:
        return f"ERROR: {exc}"


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    timeout = int(arguments.get("timeout", CMD_TIMEOUT))

    if name == "run_command":
        result = await _exec(arguments["command"], WORKSPACE_ROOT, timeout)
        return [types.TextContent(type="text", text=result)]

    if name == "run_script":
        import tempfile
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".sh", dir=WORKSPACE_ROOT, delete=False
        ) as f:
            f.write(arguments["script"])
            script_path = f.name
        result = await _exec(f"bash {script_path}", WORKSPACE_ROOT, timeout)
        os.unlink(script_path)
        return [types.TextContent(type="text", text=result)]

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
