"""Native Antigravity (`agy`) Client Adapter (`~/.gemini/config/plugins/second-brain/`)."""

from __future__ import annotations

from dataclasses import dataclass

from second_brain.clients._plugin_bundle import MCP_SERVER_KEY, PluginBundleAdapter
from second_brain.hooks import AGY_PRE_TOOL_MATCHER, HookClient

__all__ = [
    "AgyAdapter",
    "MCP_SERVER_KEY",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class AgyAdapter(PluginBundleAdapter):
    """Antigravity (`agy`) plugin bundle adapter (MCP + hooks + rules + 4 skills)."""

    name: str = "agy"
    rel_target_parts: tuple[str, ...] = (".gemini", "config", "plugins")
    pre_tool_matcher: str = AGY_PRE_TOOL_MATCHER
    include_stop_hook: bool = True
    hook_client: HookClient = HookClient.AGY
    temp_prefix: str = ".sb-agy."
