"""Shared ClientAdapter protocol, unified result Value Objects, and JSON/command helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
from types import MappingProxyType
from typing import Any, Protocol

from second_brain.errors import SecondBrainError
from second_brain.fs import write_text_atomic
from second_brain.paths import is_symlink_or_junction
from second_brain.security import loads_json_safe

__all__ = [
    "ClientAdapter",
    "ClientInstallResult",
    "ClientStatus",
    "assert_no_symlink_target",
    "inspect_mcp_server_json",
    "is_command_on_path",
    "mcp_server_args",
    "merge_mcp_server_json",
    "quote_hook_cmd",
    "read_safe_file_bytes",
    "resolve_file_target",
    "resolve_home",
]


@dataclass(frozen=True, slots=True)
class ClientInstallResult:
    """Unified immutable installation result across all client adapters."""

    client: str
    destination: Path
    command: str
    args: tuple[str, ...]
    command_on_path: bool
    written_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "client": self.client,
            "destination": str(self.destination),
            "command": self.command,
            "args": list(self.args),
            "command_on_path": self.command_on_path,
        }
        if self.written_files:
            out["written_files"] = list(self.written_files)
        return out


@dataclass(frozen=True, slots=True)
class ClientStatus:
    """Unified read-only health status returned by every client adapter."""

    client: str
    installed: bool
    destination: Path
    details: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not isinstance(self.details, MappingProxyType):
            object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def to_dict(self) -> dict[str, Any]:
        normalized = {
            k: (dict(v) if isinstance(v, Mapping) else v)
            for k, v in self.details.items()
        }
        return {
            "client": self.client,
            "installed": self.installed,
            "destination": str(self.destination),
            **normalized,
        }


class ClientAdapter(Protocol):
    """Unified seam implemented by each concrete client adapter (`agy`, `claude`, `codex`, `gemini`)."""

    @property
    def name(self) -> str: ...

    def default_target(self, *, home_dir: Path | None = None) -> Path: ...

    def install(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
        command: str = "sb",
        readonly: bool = False,
    ) -> ClientInstallResult: ...

    def inspect(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
    ) -> ClientStatus: ...


def resolve_home(home_dir: Path | None = None) -> Path:
    return (home_dir or Path.home()).resolve()


def resolve_file_target(
    target: Path | None,
    *,
    default_filename: str,
    default_path: Path,
) -> Path:
    """Normalize an optional file-or-directory override WITHOUT dereferencing symlinks."""
    if target is None:
        return Path(os.path.abspath(str(default_path.expanduser())))
    candidate = Path(os.path.abspath(str(target.expanduser())))
    if is_symlink_or_junction(candidate):
        return candidate
    if candidate.is_dir() or (not os.path.lexists(candidate) and not candidate.suffix):
        return candidate / default_filename
    return candidate


def _parent_chain_has_symlink(target: Path, *, stop_at: Path | None = None) -> Path | None:
    """Return the first symlinked/junctioned parent directory of *target*, walking from *stop_at*."""
    anchor = stop_at if stop_at is not None else resolve_home()
    try:
        rel_parts = target.relative_to(anchor).parts
    except ValueError:
        rel_parts = ()

    if rel_parts:
        cur = anchor
        for part in rel_parts[:-1]:
            cur = cur / part
            if os.path.lexists(cur) and is_symlink_or_junction(cur):
                return cur
        return None

    # Target sits outside `anchor` (e.g., custom --target-dir): inspect up to 4 non-root parents
    cur = target.parent
    for _ in range(4):
        if cur == cur.parent:
            break
        if os.path.lexists(cur) and is_symlink_or_junction(cur):
            return cur
        cur = cur.parent
    return None


def assert_no_symlink_target(
    target: Path,
    *,
    label: str,
    expect_dir: bool = False,
    stop_at: Path | None = None,
) -> None:
    """Reject symlinked/junctioned targets and intermediate symlinked parent directories."""
    bad_parent = _parent_chain_has_symlink(target, stop_at=stop_at)
    if bad_parent is not None:
        raise SecondBrainError(f"{label} parent directory must not be a symlink: {bad_parent}")

    if os.path.lexists(target):
        if is_symlink_or_junction(target):
            kind = "directory" if expect_dir else "regular file"
            raise SecondBrainError(f"{label} target must be a {kind} (not symlink): {target}")
        if expect_dir and not target.is_dir():
            raise SecondBrainError(f"{label} target must be a regular directory (not file): {target}")
        if not expect_dir and not target.is_file():
            raise SecondBrainError(f"{label} target must be a regular file (not directory): {target}")


def mcp_server_args(readonly: bool) -> list[str]:
    """Return canonical MCP server CLI arguments for all client adapters."""
    return ["mcp", "--readonly"] if readonly else ["mcp"]


def quote_hook_cmd(command: str, subargs: str) -> str:
    quoted = f'"{command}"' if (" " in command and not command.startswith('"')) else command
    return f"{quoted} {subargs}"


def is_command_on_path(command: str) -> bool:
    return bool(shutil.which(command)) or Path(command).is_file()


def read_safe_file_bytes(target: Path, *, stop_at: Path | None = None) -> bytes | None:
    """Return raw bytes of *target* ONLY if it is a symlink-safe regular file, else ``None``."""
    if _parent_chain_has_symlink(target, stop_at=stop_at) is not None:
        return None
    if is_symlink_or_junction(target) or not target.is_file():
        return None
    try:
        return target.read_bytes()
    except OSError:
        return None


def _load_json_settings(target: Path, *, label: str, stop_at: Path | None = None) -> dict[str, Any]:
    assert_no_symlink_target(target, label=label, expect_dir=False, stop_at=stop_at)
    if not target.is_file():
        return {}
    loaded = loads_json_safe(target.read_bytes())
    if not isinstance(loaded, dict):
        raise SecondBrainError(f"Expected JSON object in {label}: {target}")
    return loaded


def merge_mcp_server_json(
    target: Path,
    *,
    label: str,
    server_name: str,
    entry: dict[str, Any],
    mutate_extra: Callable[[dict[str, Any]], None] | None = None,
    prefix: str = ".sb-client.",
    stop_at: Path | None = None,
) -> None:
    data = _load_json_settings(target, label=label, stop_at=stop_at)
    mcp_servers = data.get("mcpServers")
    if mcp_servers is None:
        mcp_servers = {}
        data["mcpServers"] = mcp_servers
    if not isinstance(mcp_servers, dict):
        raise SecondBrainError(f"Existing 'mcpServers' in {label} is not a JSON object.")
    mcp_servers[server_name] = entry
    if mutate_extra is not None:
        mutate_extra(data)
    write_text_atomic(target, json.dumps(data, indent=2, ensure_ascii=False) + "\n", prefix=prefix)


def inspect_mcp_server_json(
    target: Path,
    *,
    client: str,
    server_name: str,
    inspect_extra: Callable[[dict[str, Any]], tuple[bool, Mapping[str, Any]]] | None = None,
    stop_at: Path | None = None,
) -> ClientStatus:
    raw = read_safe_file_bytes(target, stop_at=stop_at)
    if raw is None:
        return ClientStatus(client=client, installed=False, destination=target)
    try:
        data = loads_json_safe(raw)
    except SecondBrainError:
        return ClientStatus(client=client, installed=False, destination=target)
    if not isinstance(data, dict):
        return ClientStatus(client=client, installed=False, destination=target)

    servers = data.get("mcpServers")
    has_mcp = isinstance(servers, dict) and server_name in servers
    if inspect_extra is not None:
        extra_ok, extra_details = inspect_extra(data)
        details: dict[str, Any] = {"mcp": has_mcp, **extra_details}
        return ClientStatus(
            client=client,
            installed=bool(has_mcp and extra_ok),
            destination=target,
            details=details,
        )
    return ClientStatus(client=client, installed=bool(has_mcp), destination=target)
