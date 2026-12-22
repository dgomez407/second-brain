"""Claude Code Client Adapter (`~/.claude/settings.json`)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
from typing import Any

from second_brain.clients._common import (
    ClientInstallResult,
    ClientStatus,
    inspect_mcp_server_json,
    is_command_on_path,
    mcp_server_args,
    merge_mcp_server_json,
    quote_hook_cmd,
    resolve_file_target,
    resolve_home,
)
from second_brain.errors import SecondBrainError
from second_brain.hooks import CLAUDE_PRE_TOOL_MATCHER

__all__ = ["ClaudeAdapter"]

_SERVER_NAME = "second-brain"


def _is_sb_hook_entry(item: Any, subcommand: str, *, expected_cmd: str | None = None) -> bool:
    """Return True if *item* is a Second Brain-managed Claude hook entry for *subcommand*."""
    if not isinstance(item, dict):
        return False
    hooks_list = item.get("hooks")
    if not isinstance(hooks_list, list):
        return False
    # Recognize:
    # 1. Exact expected_cmd emitted by install()
    # 2. Any command carrying `--client claude` alongside `hook <subcommand>` (supports custom wrappers)
    # 3. Recognizable Second Brain executable (`sb`, `second-brain`, `second_brain`, `-m second_brain`)
    #    followed by `hook <subcommand>` (with optional `--client claude`)
    claude_flagged_re = re.compile(
        rf"(?:^|\s)hook\s+{re.escape(subcommand)}\s+--client\s+claude$",
        re.IGNORECASE,
    )
    sb_binary_re = re.compile(
        rf"""(?:^|[\s/\\'"`])(?:sb(?:\.exe|\.cmd|\.bat)?|second[-_]brain(?:\.exe)?|-m\s+second_brain)['"`]?\s+hook\s+{re.escape(subcommand)}(?:\s+--client\s+claude)?$""",
        re.IGNORECASE,
    )
    for entry in hooks_list:
        if not isinstance(entry, dict) or entry.get("type") != "command":
            continue
        cmd = entry.get("command")
        if not isinstance(cmd, str):
            continue
        stripped = cmd.strip()
        if (
            (expected_cmd is not None and stripped == expected_cmd)
            or claude_flagged_re.search(stripped)
            or sb_binary_re.search(stripped)
        ):
            return True
    return False


class ClaudeAdapter:
    """Claude Code MCP + hooks adapter."""

    name = "claude"

    def default_target(self, *, home_dir: Path | None = None) -> Path:
        return resolve_home(home_dir) / ".claude" / "settings.json"

    def install(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
        command: str = "sb",
        readonly: bool = False,
    ) -> ClientInstallResult:
        home = resolve_home(home_dir)
        dest = resolve_file_target(
            target,
            default_filename="settings.json",
            default_path=self.default_target(home_dir=home_dir),
        )
        mcp_args = mcp_server_args(readonly)
        pre_tool_cmd = quote_hook_cmd(command, "hook pre-tool --client claude")
        stop_cmd = quote_hook_cmd(command, "hook stop --client claude")

        def _merge_hooks(data: dict[str, Any]) -> None:
            hooks = data.get("hooks")
            if hooks is None:
                hooks = {}
                data["hooks"] = hooks
            if not isinstance(hooks, dict):
                raise SecondBrainError("Existing 'hooks' in Claude settings is not a JSON object.")

            pre_tool_list = hooks.get("PreToolUse")
            if pre_tool_list is None:
                pre_tool_list = []
                hooks["PreToolUse"] = pre_tool_list
            if not isinstance(pre_tool_list, list):
                raise SecondBrainError(
                    "Existing 'hooks.PreToolUse' in Claude settings is not a JSON array."
                )
            pre_tool_list[:] = [
                item
                for item in pre_tool_list
                if not _is_sb_hook_entry(item, "pre-tool", expected_cmd=pre_tool_cmd)
            ]
            pre_tool_list.append(
                {
                    "matcher": CLAUDE_PRE_TOOL_MATCHER,
                    "hooks": [{"type": "command", "command": pre_tool_cmd}],
                }
            )

            stop_list = hooks.get("Stop")
            if stop_list is None:
                stop_list = []
                hooks["Stop"] = stop_list
            if not isinstance(stop_list, list):
                raise SecondBrainError(
                    "Existing 'hooks.Stop' in Claude settings is not a JSON array."
                )
            stop_list[:] = [
                item
                for item in stop_list
                if not _is_sb_hook_entry(item, "stop", expected_cmd=stop_cmd)
            ]
            stop_list.append({"hooks": [{"type": "command", "command": stop_cmd}]})

        merge_mcp_server_json(
            dest,
            label="Claude settings",
            server_name=_SERVER_NAME,
            entry={"type": "stdio", "command": command, "args": mcp_args},
            mutate_extra=_merge_hooks,
            prefix=".sb-claude.",
            stop_at=home if target is None else None,
        )
        return ClientInstallResult(
            client=self.name,
            destination=dest,
            command=command,
            args=tuple(mcp_args),
            command_on_path=is_command_on_path(command),
        )

    def inspect(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
    ) -> ClientStatus:
        home = resolve_home(home_dir)
        dest = resolve_file_target(
            target,
            default_filename="settings.json",
            default_path=self.default_target(home_dir=home_dir),
        )

        def _inspect_hooks(data: dict[str, Any]) -> tuple[bool, Mapping[str, Any]]:
            hooks = data.get("hooks")
            pre_list = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
            stop_list = hooks.get("Stop") if isinstance(hooks, dict) else None
            has_pre_tool = isinstance(pre_list, list) and any(
                _is_sb_hook_entry(item, "pre-tool") for item in pre_list
            )
            has_stop = isinstance(stop_list, list) and any(
                _is_sb_hook_entry(item, "stop") for item in stop_list
            )
            return (
                bool(has_pre_tool and has_stop),
                {"pre_tool_hook": has_pre_tool, "stop_hook": has_stop},
            )

        return inspect_mcp_server_json(
            dest,
            client=self.name,
            server_name=_SERVER_NAME,
            inspect_extra=_inspect_hooks,
            stop_at=home if target is None else None,
        )
