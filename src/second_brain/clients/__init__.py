"""Unified ClientAdapter registry (`agy`, `claude`, `codex`, `gemini`, `miniagent`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from second_brain.clients._common import ClientAdapter, ClientInstallResult, ClientStatus
from second_brain.clients.agy import AgyAdapter
from second_brain.clients.claude import ClaudeAdapter
from second_brain.clients.codex import CodexAdapter
from second_brain.clients.gemini_cli import GeminiCliAdapter
from second_brain.clients.miniagent import MiniagentAdapter
from second_brain.errors import UsageError

__all__ = [
    "CLIENTS",
    "SUPPORTED_CLIENTS",
    "ClientAdapter",
    "ClientInstallResult",
    "ClientStatus",
    "inspect_all_clients",
    "install_clients",
]

_ADAPTERS: dict[str, ClientAdapter] = {
    "agy": AgyAdapter(),
    "claude": ClaudeAdapter(),
    "codex": CodexAdapter(),
    "gemini": GeminiCliAdapter(),
    "miniagent": MiniagentAdapter(),
}

CLIENTS: Mapping[str, ClientAdapter] = MappingProxyType(_ADAPTERS)
SUPPORTED_CLIENTS: tuple[str, ...] = tuple(CLIENTS.keys())


def install_clients(
    names: Sequence[str],
    *,
    target: Path | None = None,
    home_dir: Path | None = None,
    command: str = "sb",
    readonly: bool = False,
) -> list[ClientInstallResult]:
    """Install one or more registered client adapters through the single ``ClientAdapter`` seam."""
    deduped = list(dict.fromkeys(n.strip().lower() for n in names if n.strip()))
    if not deduped:
        raise UsageError(
            f"Specify at least one client ({', '.join(SUPPORTED_CLIENTS)})."
        )
    unsupported = [c for c in deduped if c not in CLIENTS]
    if unsupported:
        raise UsageError(
            f"Unsupported client(s): {', '.join(unsupported)} "
            f"(supported: {', '.join(SUPPORTED_CLIENTS)})."
        )
    if target is not None and len(deduped) > 1:
        raise UsageError(
            "A custom target path cannot be combined with multiple clients; install one client at a time."
        )

    return [
        CLIENTS[name].install(
            target=target,
            home_dir=home_dir,
            command=command,
            readonly=readonly,
        )
        for name in deduped
    ]


def inspect_all_clients(*, home_dir: Path | None = None) -> dict[str, ClientStatus]:
    """Return read-only health status for every registered client adapter."""
    return {name: adapter.inspect(home_dir=home_dir) for name, adapter in CLIENTS.items()}
