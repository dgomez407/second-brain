#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""
enable_local_search_mcp.py — Installs & wires a zero-dependency local SQLite FTS5 (BM25)
Model Context Protocol (MCP) stdio server across Gemini (`.gemini/settings.json`),
Claude/CLI (`.mcp.json`, `.claude/settings.json`), and VS Code/Copilot (`.vscode/mcp.json`).
"""

from __future__ import annotations

from cli import vault_parser
import sys
from pathlib import Path

from lifecycle import install


def main() -> None:
    parser = vault_parser(__doc__)
    args = parser.parse_args()

    vault_root = Path(args.target).resolve()
    settings_path = vault_root / ".gemini" / "settings.json"
    if not settings_path.is_file():
        print(f"[ERROR] {settings_path} not found. Run bootstrap_vault.py first.", file=sys.stderr)
        sys.exit(1)

    try:
        install(vault_root, {}, enable_mcp=True)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise SystemExit(str(error)) from error
    print(f"[OK] Local search configured in {vault_root}")


if __name__ == "__main__":
    main()
