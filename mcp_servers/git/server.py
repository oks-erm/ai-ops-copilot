"""
Git MCP Server — port 8002
Tools: git_log, git_diff, git_branches, git_status, git_show_commit
Operates on a configurable repo path (defaults to workspace root).
"""

import os
from pathlib import Path

import mcp.types as types
import uvicorn
from dotenv import load_dotenv
from mcp.server import Server

from mcp_servers import create_sse_app

load_dotenv()

REPO_PATH = Path(os.getenv("WORKSPACE_ROOT", "./data/workspace")).resolve()
PORT = int(os.getenv("GIT_MCP_PORT", "8002"))

server = Server("git-mcp")


def _get_repo():
    try:
        import git
        return git.Repo(REPO_PATH, search_parent_directories=True)
    except Exception as exc:
        raise RuntimeError(f"No Git repo found at {REPO_PATH}: {exc}")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="git_log",
            description="List recent Git commits with message, author, and date",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Max commits to return (default 20)"},
                    "branch": {"type": "string", "description": "Branch name (default HEAD)"},
                },
            },
        ),
        types.Tool(
            name="git_diff",
            description="Show diff between two commits or HEAD vs working tree",
            inputSchema={
                "type": "object",
                "properties": {
                    "from_ref": {"type": "string", "description": "Base ref/commit (default HEAD~1)"},
                    "to_ref": {"type": "string", "description": "Target ref/commit (default HEAD)"},
                },
            },
        ),
        types.Tool(
            name="git_branches",
            description="List all local and remote branches",
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="git_status",
            description="Show current repo status (modified, staged, untracked files)",
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="git_show_commit",
            description="Show details of a specific commit",
            inputSchema={
                "type": "object",
                "properties": {"sha": {"type": "string", "description": "Commit SHA or ref"}},
                "required": ["sha"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    try:
        repo = _get_repo()
    except RuntimeError as e:
        return [types.TextContent(type="text", text=str(e))]

    if name == "git_log":
        limit = int(arguments.get("limit", 20))
        branch = arguments.get("branch", "HEAD")
        try:
            commits = list(repo.iter_commits(branch, max_count=limit))
        except Exception as e:
            return [types.TextContent(type="text", text=f"Error: {e}")]
        lines = [
            f"{c.hexsha[:8]}  {c.committed_datetime.date()}  {c.author.name}  {c.summary}"
            for c in commits
        ]
        return [types.TextContent(type="text", text="\n".join(lines) or "No commits")]

    if name == "git_diff":
        from_ref = arguments.get("from_ref", "HEAD~1")
        to_ref = arguments.get("to_ref", "HEAD")
        try:
            diff = repo.git.diff(from_ref, to_ref)
        except Exception as e:
            diff = f"Error computing diff: {e}"
        return [types.TextContent(type="text", text=diff or "(no changes)")]

    if name == "git_branches":
        local = [h.name for h in repo.heads]
        remote = [r.name for r in repo.remote().refs] if repo.remotes else []
        text = "Local:\n" + "\n".join(f"  {b}" for b in local)
        if remote:
            text += "\nRemote:\n" + "\n".join(f"  {b}" for b in remote)
        return [types.TextContent(type="text", text=text)]

    if name == "git_status":
        status = repo.git.status()
        return [types.TextContent(type="text", text=status)]

    if name == "git_show_commit":
        sha = arguments["sha"]
        try:
            commit = repo.commit(sha)
            text = (
                f"SHA:     {commit.hexsha}\n"
                f"Author:  {commit.author.name} <{commit.author.email}>\n"
                f"Date:    {commit.committed_datetime}\n"
                f"Message: {commit.message.strip()}\n\n"
                f"{repo.git.show(sha, stat=True)}"
            )
        except Exception as e:
            text = f"Error: {e}"
        return [types.TextContent(type="text", text=text)]

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]


if __name__ == "__main__":
    uvicorn.run(create_sse_app(server), host="0.0.0.0", port=PORT)
