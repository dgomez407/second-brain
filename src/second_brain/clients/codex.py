"""OpenAI Codex CLI Client Adapter (`~/.codex/config.toml`)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib

from second_brain.clients._common import (
    ClientInstallResult,
    ClientStatus,
    assert_no_symlink_target,
    is_command_on_path,
    mcp_server_args,
    read_safe_file_bytes,
    resolve_file_target,
    resolve_home,
)
from second_brain.errors import SecondBrainError
from second_brain.fs import write_text_atomic

__all__ = ["CodexAdapter"]

_SERVER_NAME = "second-brain"
_BEGIN_MARKER = "# BEGIN second-brain managed"
_END_MARKER = "# END second-brain managed"
_BLOCK_RE = re.compile(
    rf"{re.escape(_BEGIN_MARKER)}.*?{re.escape(_END_MARKER)}\n?",
    re.DOTALL,
)


class CodexAdapter:
    """OpenAI Codex CLI TOML MCP adapter."""

    name = "codex"

    def default_target(self, *, home_dir: Path | None = None) -> Path:
        return resolve_home(home_dir) / ".codex" / "config.toml"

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
            default_filename="config.toml",
            default_path=self.default_target(home_dir=home_dir),
        )
        assert_no_symlink_target(
            dest,
            label="Codex config",
            expect_dir=False,
            stop_at=home if target is None else None,
        )

        existing = ""
        if dest.is_file():
            try:
                existing = dest.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                raise SecondBrainError(f"Existing Codex config.toml is not valid UTF-8: {exc}") from exc
            try:
                tomllib.loads(existing)
            except tomllib.TOMLDecodeError as exc:
                raise SecondBrainError(f"Existing Codex config.toml is invalid TOML: {exc}") from exc

        mcp_args = mcp_server_args(readonly)
        managed_block = (
            f"{_BEGIN_MARKER}\n"
            f"[mcp_servers.{_SERVER_NAME}]\n"
            f"command = {json.dumps(command, ensure_ascii=False)}\n"
            f"args = {json.dumps(mcp_args, ensure_ascii=False)}\n"
            f"{_END_MARKER}\n"
        )

        if _BLOCK_RE.search(existing):
            updated = _BLOCK_RE.sub(lambda _: managed_block, existing, count=1)
        else:
            sep = "\n" if existing and not existing.endswith("\n") else ""
            pad = "\n" if existing.strip() else ""
            updated = existing + sep + pad + managed_block

        try:
            tomllib.loads(updated)
        except tomllib.TOMLDecodeError as exc:
            raise SecondBrainError(f"Generated Codex config.toml failed TOML validation: {exc}") from exc

        write_text_atomic(dest, updated, prefix=".sb-codex.")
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
            default_filename="config.toml",
            default_path=self.default_target(home_dir=home_dir),
        )
        raw = read_safe_file_bytes(dest, stop_at=home if target is None else None)
        if raw is None:
            return ClientStatus(client=self.name, installed=False, destination=dest)
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return ClientStatus(client=self.name, installed=False, destination=dest)
        servers = data.get("mcp_servers")
        has_mcp = isinstance(servers, dict) and isinstance(servers.get(_SERVER_NAME), dict)
        return ClientStatus(client=self.name, installed=bool(has_mcp), destination=dest)
