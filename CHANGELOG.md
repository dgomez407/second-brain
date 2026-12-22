# Changelog

All notable changes to Second Brain v2 are documented here.
For historical v1 releases prior to the v2 architecture rewrite, see the Git history on `main`.

## [2.1.0] - 2026-12-22

### Added

- **Stdlib-only Python 3.14+ `sb` CLI (`src/second_brain/`):** Global package (`hatchling`) with `init`, `attach`, `detach`, `list`, `doctor`, `search`, `consolidate`, `install`, `mcp`, and `hook` subcommands, canonical 8-tag badge-only console output, and fail-closed exit code `2` on invalid flags.
- **Private Machine-Local Registry (`registry.py`, `security.py`):** Atomic lockfile-guarded `~/.second-brain/registry.json` with Windows DACL and POSIX `0o700` owner-only storage verification and non-auto-join Workspace/worktree bindings.
- **SQLite FTS5 + 1-Hop Graph Indexer (`db.py`, `indexer.py`, `frontmatter.py`):** Rebuildable `.second-brain/index.sqlite` in WAL mode with lazy mtime/SHA-256 sync, `[[wikilink]]` neighbor expansion, and fence-aware YAML frontmatter + `ADR-XXX` path/commit anchor extraction.
- **Workspace-Aware Stdio MCP Server (`mcp_server.py`, `workspace.py`):** Protocol-pure JSON-RPC 2.0 server exposing 7 typed tools (`sb_resume`, `sb_search`, `sb_context_for_paths`, `sb_read`, `sb_checkpoint`, `sb_capture`, `sb_decide`) with priority workspace resolution (`workspace` arg -> MCP `roots/list` -> `cwd`), `--readonly` mode, `TypedDict` result contracts, and deeply frozen `TOOL_SPECS`.
- **Dual-Client Lifecycle Hooks & Episodic Buffer (`hooks.py`, `tool_schema.py`, `episodic.py`, `consolidate.py`):** `PreInvocation` Layer-1 Brief injection, unified fail-closed `PreToolUse` `raw/` + Control Plane guard, opt-in `--auto-capture` detached `Stop` worker with `BEGIN IMMEDIATE` compare-and-advance cursor commits, and deterministic read-only Consolidation Digests.
- **Multi-Client Adapters (`clients/`):** Native installers and health inspectors for Antigravity (`agy`), Claude Code (`claude`), Codex (`codex`), Gemini CLI (`gemini`), and `miniagent` with fail-closed config merges and third-party hook preservation.
- **Opt-In Local Hybrid Search (`vectors.py`):** Strictly loopback (`127.0.0.1`/`localhost`/`[::1]`, no redirects) Ollama and OpenAI-compatible embedding client with RRF fusion over BM25 + cosine similarity.
- **Domain Glossary:** Added [CONTEXT.md](CONTEXT.md) (including `Control Plane`).

### Removed

- Retired the legacy v1 script/template tree (`scripts/`, `templates/`, `run.sh`) and the temporary v1→v2 upgrade bridge (`upgrade.py`, `sb upgrade`).
