"""Shared domain exception hierarchy for Second Brain v2."""

from __future__ import annotations

__all__ = ["SecondBrainError", "UsageError"]


class SecondBrainError(ValueError):
    """Base exception for all expected Second Brain domain, validation, and guardrail failures.

    Inherits from ``ValueError`` so callers catching ``ValueError`` remain compatible while
    delivery adapters (`cli.py`, `mcp_server.py`, `hooks.py`) can catch one domain base type.
    """


class UsageError(SecondBrainError):
    """Raised on invalid CLI/caller argument combinations (maps cleanly to CLI exit code 2)."""
