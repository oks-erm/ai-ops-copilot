# AI Ops Copilot

A production-style local AI agent system. An autonomous copilot that receives engineering tasks, plans execution, delegates to MCP tools, maintains shared memory, prevents duplicate actions, and streams reasoning in real time.

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                  Browser Dashboard :8000                 │
└───────────────────────┬─────────────────────────────────┘
                        │ SSE stream
┌───────────────────────▼─────────────────────────────────┐
│              Orchestrator  (FastAPI + asyncio)           │
│   ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐  │
│   │  Agent   │ │ Planner  │ │ Safety   │ │LoopGuard │  │
│   │ (ReAct)  │ │          │ │  Layer   │ │          │  │
│   └────┬─────┘ └──────────┘ └──────────┘ └──────────┘  │
│        │  ToolRouter                                     │
└────────┼────────────────────────────────────────────────┘
         │  MCP SSE
    ┌────┴──────────────────────────────────────────┐
    │         MCP Servers (each on own port)        │
    │  :8001 Filesystem  :8004 Terminal             │
    │  :8002 Git         :8005 Tasks                │
    │  :8003 Database    :8006 Memory ← key         │
    └───────────────────────────────────────────────┘
         │
    ┌────┴────────────┐
    │  Ollama  :11434 │  (qwen2.5:7b / llama3 / deepseek)
    └─────────────────┘
```

## Stack

| Layer | Tech |
|---|---|
| LLM | Ollama (Qwen2.5, Llama3, DeepSeek) |
| Backend | Python · FastAPI · asyncio |
| Transport | MCP SSE (Server-Sent Events) |
| Storage | SQLite via aiosqlite |
| Frontend | Vanilla JS + HTMX |
| Container | Docker Compose |

## Quick Start

### Prerequisites
- Python 3.11+
- [Ollama](https://ollama.ai) installed and running

```bash
# 1. Clone & enter project
cd ai-ops-copilot

# 2. Create venv + install deps + copy .env
make install

# 3. Edit .env (change model, paths, etc.)
# Default model: qwen2.5:7b

# 4. Pull the model
make pull-model

# 5. Start everything
make start
```

Open **http://localhost:8000** → type a task → watch the agent reason and act.

### Docker (full stack)

```bash
cp .env.example .env
docker compose up -d
# Pull the model inside the container:
docker compose exec ollama ollama pull qwen2.5:7b
```

## MCP Servers

| Server | Port | Tools |
|---|---|---|
| Filesystem | 8001 | read_file, write_file, list_files, search_files, delete_file |
| Git | 8002 | git_log, git_diff, git_branches, git_status, git_show_commit |
| Database | 8003 | db_query, db_execute, db_list_tables, db_describe_table |
| Terminal | 8004 | run_command, run_script |
| Tasks | 8005 | create_task, list_tasks, update_task, delete_task, get_task |
| **Memory** | **8006** | memory_set/get/delete/list/search, **claim/check ownership** |

### Memory & Conflict Prevention

The Memory MCP server is the core differentiator for multi-agent systems:

```
Agent A: memory__memory_claim_ownership("deployment-config", agent_id="agent-a")
→ { "claimed": true }

Agent B: memory__memory_check_ownership("deployment-config")
→ { "owned": true, "owner": "agent-a", ... }
→ Agent B backs off — conflict avoided.
```

## Agent Loop

```
User task
  → Planner decomposes into steps
  → For each iteration:
      LLM (Ollama) reasons + selects tool
      LoopGuard checks iterations / token budget
      SafetyLayer validates action
      Memory checks for duplicate action
      ToolRouter calls correct MCP server via SSE
      Result fed back to LLM
      Observability logs everything
  → Final answer stored in memory
```

## API

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/task` | Submit a task |
| GET | `/api/stream/{task_id}` | SSE stream of agent events |
| GET | `/api/tasks` | List past tasks |
| GET | `/api/memory` | View shared memory |
| GET | `/api/observations` | Observability events |
| GET | `/api/tools` | Loaded tool list |
| GET | `/api/health` | Health check |

## VS Code Debugging

Each MCP server has its own launch config in `.vscode/launch.json`. The MCP servers are also registered in `.vscode/mcp.json` so you can use them directly in VS Code's MCP client.

## Example Tasks

```
"Summarize the last 10 Git commits"
"List all tasks with status todo and assign them to agent-1"
"Read the README and store a 2-sentence summary in memory"
"Check if deployment-config is owned by another agent"
"Run 'ls -la' in the workspace"
```

## Permission Levels

| Level | Allowed |
|---|---|
| `read_only` | filesystem reads, git, db queries, memory reads |
| `read_write` | + file writes, db mutations, memory writes, task management |
| `full` | + terminal execution (sandboxed in workspace) |
