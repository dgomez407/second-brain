"""Gemini CLI Client Adapter (`~/.gemini/settings.json`)."""

from __future__ import annotations

from pathlib import Path

from second_brain.clients._common import (
    ClientInstallResult,
    ClientStatus,
    inspect_mcp_server_json,
    is_command_on_path,
    mcp_server_args,
    merge_mcp_server_json,
    resolve_file_target,
    resolve_home,
)

__all__ = ["GeminiCliAdapter"]

_SERVER_NAME = "second-brain"


class GeminiCliAdapter:
    """Gemini CLI JSON MCP adapter."""

    name = "gemini"

    def default_target(self, *, home_dir: Path | None = None) -> Path:
        return resolve_home(home_dir) / ".gemini" / "settings.json"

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
        merge_mcp_server_json(
            dest,
            label="Gemini CLI settings",
            server_name=_SERVER_NAME,
            entry={"command": command, "args": mcp_args},
            prefix=".sb-gemini.",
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
        return inspect_mcp_server_json(
            dest,
            client=self.name,
            server_name=_SERVER_NAME,
            stop_at=home if target is None else None,
        )
