"""
Safety layer — permission boundaries and action validation.
Blocks destructive operations unless explicitly permitted.
"""

from enum import Enum


class PermissionLevel(str, Enum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"
    FULL = "full"


# Tools that modify state — require READ_WRITE or above
WRITE_TOOLS = {
    "filesystem__write_file",
    "database__execute",
    "memory__set",
    "memory__delete",
    "tasks__create_task",
    "tasks__update_task",
    "tasks__delete_task",
}

# Tools that execute code — require FULL permission
EXEC_TOOLS = {
    "terminal__run_command",
    "terminal__run_script",
}

# Always-blocked tool patterns (regardless of permission)
BLOCKED_PATTERNS = [
    "rm -rf",
    "drop table",
    "drop database",
    "format",
    "mkfs",
    "dd if=",
    "shutdown",
    "reboot",
]


class SafetyLayer:
    """
    Validates every tool call before execution.
    Returns (allowed: bool, reason: str).
    """

    def __init__(self, permission_level: PermissionLevel = PermissionLevel.READ_WRITE):
        self.permission_level = permission_level

    def check(self, tool_name: str, arguments: dict) -> tuple[bool, str]:
        # Exec tools need FULL permission
        if tool_name in EXEC_TOOLS:
            if self.permission_level != PermissionLevel.FULL:
                return False, f"tool '{tool_name}' requires FULL permission; current: {self.permission_level}"

            # Scan command argument for dangerous patterns
            cmd = " ".join(str(v) for v in arguments.values()).lower()
            for pattern in BLOCKED_PATTERNS:
                if pattern in cmd:
                    return False, f"command matches blocked pattern: '{pattern}'"

        # Write tools need READ_WRITE or above
        if tool_name in WRITE_TOOLS:
            if self.permission_level == PermissionLevel.READ_ONLY:
                return False, f"tool '{tool_name}' requires at least READ_WRITE permission"

        # Scan all string argument values for dangerous patterns
        for val in arguments.values():
            if isinstance(val, str):
                for pattern in BLOCKED_PATTERNS:
                    if pattern in val.lower():
                        return False, f"argument value matches blocked pattern: '{pattern}'"

        return True, ""
