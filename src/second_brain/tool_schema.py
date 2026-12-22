"""Zero-SQLite harness tool classification and argument extraction shared by hooks and episodic capture."""

from __future__ import annotations

from typing import Any

__all__ = [
    "FILE_MUTATION_TOOLS",
    "SHELL_TOOLS",
    "extract_shell_command_arg",
    "extract_target_path_arg",
]

# Single canonical tool-call classification shared by `hooks.py` (hot path) and `episodic.py`
FILE_MUTATION_TOOLS: frozenset[str] = frozenset(
    {
        "write_file",
        "edit_file",
        "delete_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "create_file",
        "replace",
        "write",
        "edit",
        "multiedit",
        "notebookedit",
        "delete",
    }
)

SHELL_TOOLS: frozenset[str] = frozenset(
    {
        "run_command",
        "bash",
        "shell",
        "execute_command",
    }
)


def extract_target_path_arg(args: dict[str, Any]) -> str | None:
    """Extract a target file path from tool-call arguments across harness schemas."""
    for key in (
        "Path",
        "TargetFile",
        "file_path",
        "notebook_path",
        "path",
        "target_file",
        "FilePath",
    ):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def extract_shell_command_arg(args: dict[str, Any]) -> str | None:
    """Extract a shell command string from tool-call arguments across harness schemas."""
    for key in ("CommandLine", "command", "cmd"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None
