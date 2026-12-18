#!/usr/bin/env python3.14
"""NIST SP 800-53 AC-6 & SI-10 PreToolUse Guard."""

import json
import os
import re
import sys
from pathlib import Path

if sys.version_info[:2] != (3, 14):
    raise SystemExit("Python 3.14.x is required.")


PROTECTED_EXACT = {
    "agents.md",
    "agents.local.md",
    "gemini.md",
    "gemini.local.md",
    "claude.md",
    "claude.local.md",
    ".geminiignore",
    ".gitignore",
    ".mcp.json",
}
PROTECTED_DIRS = (
    "raw/",
    ".second-brain/",
    ".agents/",
    ".gemini/",
    ".claude/",
    ".github/",
    ".cursor/",
    ".windsurf/",
    ".vscode/",
    "rules/",
    "skills/",
)
WRITE_TOOL_NAMES = {
    "write_file",
    "replace",
    "delete_file",
    "edit_file",
    "write",
    "edit",
    "multiedit",
    "notebookedit",
    "create_file",
    "delete",
}
BLOCKED_SHELL_PATTERNS = [
    r"\bcurl\b",
    r"\bwget\b",
    r"\bInvoke-WebRequest\b",
    r"\bInvoke-RestMethod\b",
    r"\biwr\b",
    r"\birm\b",
    r"\bnc\b",
    r"\bncat\b",
    r"\bssh\b",
    r"\bscp\b",
    r"\bgit\s+push\b",
    r"\brm\s+-[rf]+\s+raw",
    r"\bRemove-Item\b.*raw",
]


def deny(reason: str) -> None:
    msg = f"[NIST AC-6/SI-10] {reason}"
    print(json.dumps({"decision": "deny", "reason": msg}))
    print(msg, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    raw_stdin = sys.stdin.read().strip()
    try:
        payload = json.loads(raw_stdin)
    except (ValueError, RecursionError):
        deny("Malformed JSON input to PreToolUse hook.")

    if not isinstance(payload, dict):
        deny("Expected a JSON object.")
    if ({"tool_name", "toolName"} <= payload.keys()
            or {"tool_input", "toolInput"} <= payload.keys()):
        deny("Ambiguous tool fields.")
    tool_name = payload.get("tool_name", payload.get("toolName"))
    tool_input = payload.get("tool_input", payload.get("toolInput", {}))
    if not isinstance(tool_name, str) or not tool_name.strip() or not isinstance(tool_input, dict):
        deny("Expected a tool name and object input.")
    if tool_name != tool_name.strip():
        deny("Invalid tool name.")
    for field in ("file_path", "path", "target_file", "command", "cmd"):
        if field in tool_input:
            value = tool_input[field]
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                deny(f"Invalid {field} field.")
    vault_root = Path(os.environ.get("VAULT_ROOT", os.getcwd())).resolve()

    target_path_str = (
        tool_input.get("file_path")
        or tool_input.get("path")
        or tool_input.get("target_file")
        or ""
    )

    if tool_name.lower() in WRITE_TOOL_NAMES:
        if not target_path_str:
            deny("Missing write path.")
        resolved = (vault_root / target_path_str).resolve()
        try:
            rel_path = resolved.relative_to(vault_root)
        except ValueError:
            deny(f"Path traversal outside vault root blocked: {target_path_str}")

        rel_norm = str(rel_path).replace("\\", "/")
        if rel_norm.lower() in PROTECTED_EXACT:
            deny(f"Control-plane file '{rel_norm}' is immutable to the agent.")
        for prefix in PROTECTED_DIRS:
            if rel_norm.lower().startswith(prefix) or rel_norm.lower() == prefix.rstrip("/"):
                deny(f"Directory '{prefix}' is Read-Only for agent operations.")

    command_str = tool_input.get("command") or tool_input.get("cmd") or ""
    if any(k in tool_name.lower() for k in ("shell", "bash", "terminal", "command")):
        if not command_str:
            deny("Missing shell command.")
        for pattern in BLOCKED_SHELL_PATTERNS:
            if re.search(pattern, command_str, flags=re.IGNORECASE):
                deny(f"Blocked restricted shell command pattern: {pattern}")

    print(json.dumps({"decision": "allow"}))
    sys.exit(0)


if __name__ == "__main__":
    main()
