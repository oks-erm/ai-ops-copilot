import time
from typing import Any

from memory.store import MemoryStore


class ObservabilityTracker:
    """
    Wraps MemoryStore to provide structured observability events.
    Tracks token usage, latency, failures, loops, and agent reasoning steps.
    """

    def __init__(self, store: MemoryStore):
        self._store = store
        # In-memory counters per task_id
        self._token_totals: dict[str, int] = {}
        self._call_counts: dict[str, int] = {}
        self._failure_counts: dict[str, int] = {}

    # ── LLM call tracking ─────────────────────────────────────────────────────

    async def record_llm_call(
        self,
        task_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: float,
    ) -> None:
        total = prompt_tokens + completion_tokens
        self._token_totals[task_id] = self._token_totals.get(task_id, 0) + total

        await self._store.log_observation(
            task_id,
            "llm_call",
            {
                "model": model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total,
                "latency_ms": round(latency_ms, 2),
                "cumulative_tokens": self._token_totals[task_id],
            },
        )

    # ── Tool call tracking ────────────────────────────────────────────────────

    async def record_tool_call(
        self,
        task_id: str,
        tool_name: str,
        arguments: dict,
        result: Any,
        latency_ms: float,
    ) -> None:
        self._call_counts[task_id] = self._call_counts.get(task_id, 0) + 1

        await self._store.log_tool_call(
            task_id, tool_name, arguments, result, latency_ms, status="success"
        )
        await self._store.log_observation(
            task_id,
            "tool_call",
            {
                "tool": tool_name,
                "arguments": arguments,
                "latency_ms": round(latency_ms, 2),
                "call_count": self._call_counts[task_id],
            },
        )

    async def record_failure(
        self, task_id: str, tool_name: str, error: str, arguments: dict | None = None
    ) -> None:
        self._failure_counts[task_id] = self._failure_counts.get(task_id, 0) + 1

        await self._store.log_tool_call(
            task_id, tool_name, arguments or {}, None, 0, status="error", error=error
        )
        await self._store.log_observation(
            task_id,
            "tool_failure",
            {
                "tool": tool_name,
                "error": error,
                "failure_count": self._failure_counts[task_id],
            },
        )

    # ── Reasoning step tracking ───────────────────────────────────────────────

    async def record_reasoning(self, task_id: str, step: int, content: str) -> None:
        await self._store.log_observation(
            task_id,
            "reasoning",
            {"step": step, "content": content[:500]},  # truncate for storage
        )

    async def record_action_blocked(
        self, task_id: str, tool_name: str, reason: str
    ) -> None:
        await self._store.log_observation(
            task_id, "action_blocked", {"tool": tool_name, "reason": reason}
        )

    async def record_loop_guard(self, task_id: str, reason: str) -> None:
        await self._store.log_observation(
            task_id, "loop_guard", {"reason": reason}
        )

    # ── Summary helpers ───────────────────────────────────────────────────────

    def get_token_total(self, task_id: str) -> int:
        return self._token_totals.get(task_id, 0)

    def get_call_count(self, task_id: str) -> int:
        return self._call_counts.get(task_id, 0)

    def get_failure_count(self, task_id: str) -> int:
        return self._failure_counts.get(task_id, 0)

    async def get_observations(self, limit: int = 100) -> list[dict]:
        return await self._store.get_observations(limit=limit)

    async def get_task_summary(self, task_id: str) -> dict:
        obs = await self._store.get_task_observations(task_id)
        return {
            "task_id": task_id,
            "total_tokens": self._token_totals.get(task_id, 0),
            "tool_calls": self._call_counts.get(task_id, 0),
            "failures": self._failure_counts.get(task_id, 0),
            "events": len(obs),
        }

    @staticmethod
    def timer() -> "_Timer":
        return _Timer()


class _Timer:
    def __init__(self):
        self._start = time.perf_counter()

    @property
    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._start) * 1000
