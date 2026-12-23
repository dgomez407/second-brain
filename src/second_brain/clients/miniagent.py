"""Native miniagent Client Adapter (`~/.config/miniagent/plugins/second-brain/`)."""

from __future__ import annotations

from dataclasses import dataclass

from second_brain.clients._plugin_bundle import PluginBundleAdapter
from second_brain.hooks import MINIAGENT_PRE_TOOL_MATCHER, HookClient

__all__ = ["MiniagentAdapter"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MiniagentAdapter(PluginBundleAdapter):
    """miniagent AGY-compatible plugin bundle adapter (MCP + hooks + rules + 4 skills)."""

    name: str = "miniagent"
    rel_target_parts: tuple[str, ...] = (".config", "miniagent", "plugins")
    pre_tool_matcher: str = MINIAGENT_PRE_TOOL_MATCHER
    include_stop_hook: bool = False
    hook_client: HookClient = HookClient.AGY
    temp_prefix: str = ".sb-miniagent."
