"""
FastAPI entry point for the AI Ops Copilot orchestrator.
Exposes REST + SSE API and serves the frontend.
"""

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from memory.store import MemoryStore
from observability.tracker import ObservabilityTracker
from .agent import Agent
from .loop_guard import LoopGuard
from .router import ToolRouter
from .safety import SafetyLayer, PermissionLevel

load_dotenv()

# ── Shared singletons ─────────────────────────────────────────────────────────

_memory: MemoryStore | None = None
_tracker: ObservabilityTracker | None = None
_router: ToolRouter | None = None
_agent: Agent | None = None
_active_tasks: dict[str, asyncio.Queue] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _memory, _tracker, _router, _agent

    db_path = os.getenv("DB_PATH", "./data/ai_ops.db")
    _memory = MemoryStore(db_path)
    await _memory.initialize()

    _tracker = ObservabilityTracker(_memory)

    _router = ToolRouter()
    await _router.initialize()

    _agent = Agent(
        memory=_memory,
        tracker=_tracker,
        router=_router,
        loop_guard=LoopGuard(
            max_iterations=int(os.getenv("MAX_ITERATIONS", "10")),
            token_budget=int(os.getenv("TOKEN_BUDGET", "8000")),
        ),
        safety=SafetyLayer(PermissionLevel.READ_WRITE),
    )

    yield

    await _memory.close()


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="AI Ops Copilot",
    version="1.0.0",
    description="Local autonomous agent system with MCP tools, memory, and observability",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="frontend/static"), name="static")


# ── Models ────────────────────────────────────────────────────────────────────

class TaskRequest(BaseModel):
    task: str
    context: dict = {}
    permission: str = "read_write"


class TaskResponse(BaseModel):
    task_id: str
    status: str
    stream_url: str


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root():
    with open("frontend/static/index.html") as f:
        return f.read()


@app.post("/api/task", response_model=TaskResponse)
async def submit_task(req: TaskRequest):
    task_id = str(uuid.uuid4())
    queue: asyncio.Queue = asyncio.Queue()
    _active_tasks[task_id] = queue

    # Adjust safety level per request
    perm = PermissionLevel(req.permission) if req.permission in PermissionLevel._value2member_map_ else PermissionLevel.READ_WRITE
    _agent.safety.permission_level = perm

    asyncio.create_task(_run_agent(task_id, req.task, req.context, queue))
    return TaskResponse(
        task_id=task_id,
        status="running",
        stream_url=f"/api/stream/{task_id}",
    )


async def _run_agent(task_id: str, task: str, context: dict, queue: asyncio.Queue) -> None:
    try:
        async for event in _agent.run(task_id, task, context):
            await queue.put(event)
    except Exception as exc:
        await queue.put({"type": "error", "message": str(exc)})
    finally:
        await queue.put(None)  # sentinel → close stream


@app.get("/api/stream/{task_id}")
async def stream_task(task_id: str):
    if task_id not in _active_tasks:
        raise HTTPException(404, detail="Task not found or already completed")

    queue = _active_tasks[task_id]

    async def generator() -> AsyncIterator[dict]:
        try:
            while True:
                event = await queue.get()
                if event is None:
                    _active_tasks.pop(task_id, None)
                    break
                yield {"data": json.dumps(event)}
        except asyncio.CancelledError:
            pass

    return EventSourceResponse(generator())


@app.get("/api/tasks")
async def list_tasks(limit: int = 20):
    return await _memory.list_tasks(limit=limit)


@app.get("/api/tasks/{task_id}/observations")
async def task_observations(task_id: str):
    return await _memory.get_task_observations(task_id)


@app.get("/api/memory")
async def list_memory(limit: int = 50):
    return await _memory.list_memories(limit=limit)


@app.delete("/api/memory/{key}")
async def delete_memory(key: str):
    await _memory.delete_memory(key)
    return {"deleted": key}


@app.get("/api/observations")
async def list_observations(limit: int = 100):
    return await _tracker.get_observations(limit=limit)


@app.get("/api/tools")
async def list_tools():
    return {"tools": _router.list_tool_names()}


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "active_tasks": len(_active_tasks),
        "tools_loaded": len(_router.tools),
        "model": os.getenv("OLLAMA_MODEL", "qwen2.5:7b"),
    }


def main():
    import uvicorn
    uvicorn.run(
        "orchestrator.main:app",
        host="0.0.0.0",
        port=int(os.getenv("ORCHESTRATOR_PORT", "8000")),
        reload=True,
    )


if __name__ == "__main__":
    main()
