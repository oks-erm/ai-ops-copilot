"""
Loop guard — prevents runaway agent execution.
Enforces iteration limits, token budgets, and detects repeated actions.
"""

from dataclasses import dataclass, field


@dataclass
class TaskState:
    iterations: int = 0
    token_count: int = 0
    recent_actions: list[str] = field(default_factory=list)


class LoopGuard:
    """
    Tracks per-task execution state and enforces safety limits.
    Call `tick()` before every agent iteration; call `add_tokens()` after LLM calls.
    """

    def __init__(self, max_iterations: int = 10, token_budget: int = 8000):
        self.max_iterations = max_iterations
        self.token_budget = token_budget
        self._states: dict[str, TaskState] = {}

    def _state(self, task_id: str) -> TaskState:
        if task_id not in self._states:
            self._states[task_id] = TaskState()
        return self._states[task_id]

    def tick(self, task_id: str) -> tuple[bool, str]:
        """
        Advance iteration counter.
        Returns (should_stop, reason). If should_stop is True, the agent must halt.
        """
        state = self._state(task_id)
        state.iterations += 1

        if state.iterations > self.max_iterations:
            return True, f"max iterations reached ({self.max_iterations})"
        if state.token_count >= self.token_budget:
            return True, f"token budget exhausted ({self.token_budget} tokens)"
        return False, ""

    def add_tokens(self, task_id: str, count: int) -> None:
        self._state(task_id).token_count += count

    def is_repeated_action(self, task_id: str, tool_name: str, args_key: str) -> bool:
        """Detect if this exact (tool, args) was already tried in the last 5 steps."""
        fingerprint = f"{tool_name}:{args_key}"
        state = self._state(task_id)
        if fingerprint in state.recent_actions[-5:]:
            return True
        state.recent_actions.append(fingerprint)
        return False

    def get_iterations(self, task_id: str) -> int:
        return self._state(task_id).iterations

    def get_token_count(self, task_id: str) -> int:
        return self._state(task_id).token_count

    def cleanup(self, task_id: str) -> None:
        self._states.pop(task_id, None)
