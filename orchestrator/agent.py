"""
Core agent — the ReAct (Reason + Act) loop.
Receives a task, plans via Ollama, calls MCP tools, maintains memory.
Yields SSE-compatible dicts for real-time streaming.
"""

import json
import os
from typing import AsyncIterator

import ollama

from memory.store import MemoryStore
from observability.tracker import ObservabilityTracker
from .loop_guard import LoopGuard
from .router import ToolRouter
from .safety import SafetyLayer, PermissionLevel


SYSTEM_PROMPT = """You are an AI Operations Copilot — an autonomous agent that plans and executes engineering tasks.

You have access to tools for: filesystem operations, Git repository analysis, database queries,
terminal commands, task management, and shared memory.

RULES:
1. Think step-by-step before calling any tool.
2. Always check memory for previous work on this task to avoid duplicates.
3. Be concise in your reasoning — explain what you're doing and why.
4. If a tool fails, try an alternative approach rather than retrying the same call.
5. When done, summarize what was accomplished and store a completion note in memory.

MEMORY CONVENTION:
- Before starting, call memory__get with key = "task:<brief_description>"
- After completing, call memory__set with key = "task:<brief_description>", value = summary
"""


class Agent:
    def __init__(
        self,
        memory: MemoryStore,
        tracker: ObservabilityTracker,
        router: ToolRouter,
        loop_guard: LoopGuard,
        safety: SafetyLayer,
    ):
        self.memory = memory
        self.tracker = tracker
        self.router = router
        self.loop_guard = loop_guard
        self.safety = safety

        self._model = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
        self._base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self._client = ollama.AsyncClient(host=self._base_url)

    async def run(
        self, task_id: str, task: str, context: dict
    ) -> AsyncIterator[dict]:
        await self.memory.create_task(task_id, task)
        await self.tracker.record_reasoning(task_id, 0, f"Task received: {task}")

        yield {"type": "start", "task_id": task_id, "task": task}

        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
        ]

        # Inject caller-provided context
        if context:
            messages.append(
                {"role": "user", "content": f"Context: {json.dumps(context)}\n\nTask: {task}"}
            )
        else:
            messages.append({"role": "user", "content": task})

        tools = self.router.tools
        total_tokens = 0
        final_answer = ""

        for iteration in range(self.loop_guard.max_iterations + 1):
            should_stop, stop_reason = self.loop_guard.tick(task_id)
            if should_stop:
                await self.tracker.record_loop_guard(task_id, stop_reason)
                yield {"type": "loop_stop", "reason": stop_reason}
                break

            # ── LLM call ────────────────────────────────────────────────────
            t = self.tracker.timer()
            try:
                response = await self._client.chat(
                    model=self._model,
                    messages=messages,
                    tools=tools if tools else None,
                )
            except Exception as exc:
                yield {"type": "error", "message": f"LLM error: {exc}"}
                break

            llm_latency = t.elapsed_ms
            prompt_tokens = getattr(response, "prompt_eval_count", 0) or 0
            comp_tokens = getattr(response, "eval_count", 0) or 0
            total_tokens += prompt_tokens + comp_tokens

            self.loop_guard.add_tokens(task_id, prompt_tokens + comp_tokens)
            await self.tracker.record_llm_call(
                task_id, self._model, prompt_tokens, comp_tokens, llm_latency
            )

            msg = response.message
            reasoning_text = msg.content or ""

            if reasoning_text:
                await self.tracker.record_reasoning(task_id, iteration + 1, reasoning_text)
                yield {"type": "reasoning", "step": iteration + 1, "content": reasoning_text}

            # ── No tool calls → final answer ─────────────────────────────────
            if not msg.tool_calls:
                final_answer = reasoning_text
                yield {"type": "final", "content": final_answer}
                break

            # ── Process tool calls ───────────────────────────────────────────
            messages.append({"role": "assistant", "content": reasoning_text, "tool_calls": [
                {"function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ]})

            for tool_call in msg.tool_calls:
                tool_name: str = tool_call.function.name
                arguments: dict = tool_call.function.arguments or {}

                # Loop guard — repeated action detection
                args_key = json.dumps(arguments, sort_keys=True)
                if self.loop_guard.is_repeated_action(task_id, tool_name, args_key):
                    yield {
                        "type": "loop_stop",
                        "reason": f"repeated action detected: {tool_name}({args_key})",
                    }
                    messages.append({
                        "role": "tool",
                        "content": "This action was already performed. Try a different approach.",
                    })
                    continue

                # Safety check
                allowed, reason = self.safety.check(tool_name, arguments)
                if not allowed:
                    await self.tracker.record_action_blocked(task_id, tool_name, reason)
                    yield {"type": "blocked", "tool": tool_name, "reason": reason}
                    messages.append({"role": "tool", "content": f"Action blocked: {reason}"})
                    continue

                # Duplicate action check (cross-task)
                is_dup = await self.memory.check_duplicate_action(task_id, tool_name, arguments)
                if is_dup:
                    yield {
                        "type": "duplicate_skipped",
                        "tool": tool_name,
                        "message": "This exact action already succeeded earlier in this task.",
                    }
                    messages.append({"role": "tool", "content": "Already done — skipping duplicate."})
                    continue

                # Execute
                yield {"type": "tool_call", "tool": tool_name, "arguments": arguments}
                t2 = self.tracker.timer()
                try:
                    result = await self.router.call_tool(tool_name, arguments)
                    latency = t2.elapsed_ms
                    await self.tracker.record_tool_call(
                        task_id, tool_name, arguments, result, latency
                    )
                    yield {
                        "type": "tool_result",
                        "tool": tool_name,
                        "result": result,
                        "latency_ms": round(latency, 2),
                    }
                    messages.append({"role": "tool", "content": json.dumps(result)})
                except Exception as exc:
                    latency = t2.elapsed_ms
                    await self.tracker.record_failure(task_id, tool_name, str(exc), arguments)
                    yield {"type": "tool_error", "tool": tool_name, "error": str(exc)}
                    messages.append({"role": "tool", "content": f"Error: {exc}"})

        # ── Store completion in memory ────────────────────────────────────────
        summary = final_answer or "Task completed."
        await self.memory.update_task(
            task_id,
            status="completed",
            result=summary,
            iterations=self.loop_guard.get_iterations(task_id),
            token_count=total_tokens,
        )
        await self.memory.set_memory(
            key=f"task_result:{task_id}",
            value={"task": task, "summary": summary, "tokens": total_tokens},
            agent_id="copilot",
        )

        obs_summary = await self.tracker.get_task_summary(task_id)
        yield {"type": "done", "task_id": task_id, "summary": obs_summary}
        self.loop_guard.cleanup(task_id)
