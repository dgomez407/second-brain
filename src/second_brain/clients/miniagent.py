"""Native miniagent Client Adapter (`~/.config/miniagent/plugins/second-brain/`)."""

from __future__ import annotations

from pathlib import Path

from second_brain.clients._common import ClientInstallResult, ClientStatus, resolve_home
from second_brain.clients.agy import (
    PLUGIN_NAME,
    inspect_plugin_bundle,
    install_plugin_bundle,
)
from second_brain.hooks import MINIAGENT_PRE_TOOL_MATCHER

__all__ = ["MiniagentAdapter"]

_REQUIRED_HOOK_EVENTS: tuple[str, ...] = ("PreInvocation", "PreToolUse")


class MiniagentAdapter:
    """miniagent AGY-compatible plugin bundle adapter (MCP + hooks + rules + 4 skills)."""

    name = "miniagent"

    def default_target(self, *, home_dir: Path | None = None) -> Path:
        return resolve_home(home_dir) / ".config" / "miniagent" / "plugins" / PLUGIN_NAME

    def install(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
        command: str = "sb",
        readonly: bool = False,
    ) -> ClientInstallResult:
        return install_plugin_bundle(
            client_name=self.name,
            default_target=self.default_target(home_dir=home_dir),
            pre_tool_matcher=MINIAGENT_PRE_TOOL_MATCHER,
            include_stop_hook=False,
            target=target,
            home_dir=home_dir,
            command=command,
            readonly=readonly,
            temp_prefix=".sb-miniagent.",
        )

    def inspect(
        self,
        *,
        target: Path | None = None,
        home_dir: Path | None = None,
    ) -> ClientStatus:
        return inspect_plugin_bundle(
            client_name=self.name,
            default_target=self.default_target(home_dir=home_dir),
            required_hook_events=_REQUIRED_HOOK_EVENTS,
            target=target,
            home_dir=home_dir,
        )
