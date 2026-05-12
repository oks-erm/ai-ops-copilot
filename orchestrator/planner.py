"""
Planner — breaks high-level tasks into concrete steps using Ollama.
Used as a pre-pass before the main agent loop when the task is complex.
"""

import os
import json
import ollama


PLANNER_PROMPT = """You are a task planner for an AI agent system.
Given a high-level task, decompose it into a numbered list of specific, concrete steps.
Each step should be actionable (use a tool or produce an output).
Return ONLY a JSON array of step strings. No explanation, no markdown.
Example: ["Check memory for previous runs", "List recent Git commits", "Summarize commit messages", "Store summary in memory"]
"""


class Planner:
    def __init__(self):
        self._model = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
        self._base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self._client = ollama.AsyncClient(host=self._base_url)

    async def plan(self, task: str) -> list[str]:
        """
        Returns a list of step strings for the given task.
        Falls back to a single-step plan if LLM fails or returns invalid JSON.
        """
        try:
            response = await self._client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": PLANNER_PROMPT},
                    {"role": "user", "content": task},
                ],
            )
            text = (response.message.content or "").strip()
            # Strip markdown code fences if present
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            steps = json.loads(text)
            if isinstance(steps, list) and steps:
                return [str(s) for s in steps]
        except Exception:
            pass
        return [task]
