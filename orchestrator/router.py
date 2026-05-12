"""
Tool router — connects to all MCP servers and dispatches tool calls.
Tools are namespaced as '<server>__<tool_name>' (double underscore).
"""

import json
import os
from typing import Any

from mcp import ClientSession
from mcp.client.sse import sse_client


_SERVER_ENV_MAP = {
    "filesystem": "FILESYSTEM_MCP_URL",
    "git":        "GIT_MCP_URL",
    "database":   "DATABASE_MCP_URL",
    "terminal":   "TERMINAL_MCP_URL",
    "tasks":      "TASKS_MCP_URL",
    "memory":     "MEMORY_MCP_URL",
}

_DEFAULT_PORTS = {
    "filesystem": 8001,
    "git":        8002,
    "database":   8003,
    "terminal":   8004,
    "tasks":      8005,
    "memory":     8006,
}


class ToolRouter:
    """
    Loads tool manifests from all running MCP servers at startup.
    Exposes `tools` (Ollama-compatible list) and `call_tool(full_name, args)`.
    """

    def __init__(self):
        self.tools: list[dict] = []
        # full_name -> (server_name, base_url, mcp_tool_name)
        self._tool_map: dict[str, tuple[str, str, str]] = {}

    def _server_url(self, server_name: str) -> str:
        env_key = _SERVER_ENV_MAP[server_name]
        default = f"http://localhost:{_DEFAULT_PORTS[server_name]}"
        return os.getenv(env_key, default)

    async def initialize(self) -> None:
        """Connect to each MCP server and register its tools."""
        for server_name in _SERVER_ENV_MAP:
            url = self._server_url(server_name)
            try:
                loaded = await self._load_server_tools(server_name, url)
                self.tools.extend(loaded)
                print(f"[router] {server_name}: {len(loaded)} tools loaded from {url}")
            except Exception as exc:
                print(f"[router] WARNING: could not reach {server_name} MCP at {url}: {exc}")

    async def _load_server_tools(self, server_name: str, url: str) -> list[dict]:
        async with sse_client(f"{url}/sse") as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()

        ollama_tools = []
        for tool in result.tools:
            full_name = f"{server_name}__{tool.name}"
            self._tool_map[full_name] = (server_name, url, tool.name)
            ollama_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": full_name,
                        "description": f"[{server_name}] {tool.description or ''}",
                        "parameters": tool.inputSchema or {"type": "object", "properties": {}},
                    },
                }
            )
        return ollama_tools

    async def call_tool(self, full_name: str, arguments: dict) -> Any:
        if full_name not in self._tool_map:
            raise ValueError(f"Unknown tool: '{full_name}'. Available: {list(self._tool_map)}")

        _, url, tool_name = self._tool_map[full_name]

        async with sse_client(f"{url}/sse") as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments)

        return [c.text if hasattr(c, "text") else str(c) for c in result.content]

    def list_tool_names(self) -> list[str]:
        return list(self._tool_map.keys())
