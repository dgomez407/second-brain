# Changelog

All notable changes to Second Brain v2 are documented here.
For historical v1 releases prior to the v2 architecture rewrite, see the Git history on `main`.

## [2.1.3] - 2026-12-23

### Fixed

- **Portable `sb.pyz` Shims, Verification, & Stop-Hook Worker (`packaging.py`, `hooks.py`):** Fixed `sb.cmd` exit-code propagation under `DisableDelayedExpansion` and custom `.pyz` fallback filenames; hardened `verify_pyz` with duplicate-member, traversal, size-cap, and UTF-8 checks plus directory-path parity with `build_pyz`; updated the detached `Stop` capture worker to spawn cleanly from `zipimport` zipapp archives.
- **Core Storage, Containment, & Shell Guards (`fs.py`, `paths.py`, `db.py`, `git_context.py`, `vault.py`, `templates.py`, `hooks.py`, `indexer.py`):** Applied executable file permissions atomically in `fs.py` before `os.replace`; unified OS-root-safe symlink ancestor validation in `paths.py`; wrapped SQLite failures in `VaultDatabaseError(SecondBrainError)`; degraded gracefully when `git` is absent (`returncode=127`); fixed unborn-HEAD unstaging after failed initial `sb init` commits; closed non-UTF-8 secret-scan bypasses in generated pre-commit hooks and sibling-relative/escaped-Windows-backslash/Windows-Python shell-guard gaps; moved `VaultIndex.sync` disk reads and Markdown parsing outside `BEGIN IMMEDIATE`.
- **Client Adapters, Hermetic Doctor, & CLI Seams (`clients/`, `doctor.py`, `cli.py`, `consolidate.py`, `workspace.py`):** Unified Antigravity (`agy`) and `miniagent` behind shared `PluginBundleAdapter` with pre-write symlink validation and derived hook-event invariants; required dict MCP server entries during `inspect()`; added fail-closed hermetic `DoctorContext` and Command-as-Data CLI dispatch with centralized `--days` and search argument validation; updated [CONTEXT.md](CONTEXT.md) to include `miniagent`.

## [2.1.2] - 2026-12-22

### Added

- **Reproducible Portable Zipapp Bundler (`packaging.py`, `sb build`):** Added `sb build [output-path] [--shims] [--verify] [--source-date-epoch N]` to produce byte-for-byte reproducible `sb.pyz` archives alongside `SHA256SUMS.txt`, `SHA384SUMS.txt`, and optional cross-platform launcher shims (`sb`, `sb.cmd`, `sb.ps1`) with zero external dependencies.

## [2.1.1] - 2026-12-22

### Added

- **Package & Install Diagnostics (`doctor.py`):** Extended `sb doctor` with automated `package` self-integrity verification (imports all `second_brain.*` modules and confirms a single package root), `install` environment checks (`PYTHONPATH` and duplicate/`.venv`-shadowed `sb` binaries on `PATH`), and `uv` diagnostics (`uv.toml` syntax/placeholder validation, missing `UV_CONFIG_FILE`/`SSL_CERT_FILE`, venv-scoped `uv`, and credential-redacted index reporting).
- **Placeholder `uv.toml`:** Added an all-commented root [`uv.toml`](uv.toml) template for custom PyPI mirrors and `native-tls = true` on corporate networks.

### Fixed

- **Actionable CLI `ImportError` Recovery (`cli.py`):** Catch broken or stale internal `second_brain.*` imports at the CLI boundary and report the offending module path, active `PYTHONPATH`/`VIRTUAL_ENV` context, and the exact reinstall command (`uv tool install --force --reinstall --no-cache .`).
- **Portable Pre-Commit Hook & `sb init` Warning (`templates.py`, `vault.py`):** Enforce strict LF (`\n`) line endings and a POSIX `/bin/sh` Python 3 fallback chain (baked executable -> `python3` -> `python` -> `py -3`, skipping Windows Store stubs) in generated `.git/hooks/pre-commit` hooks; restrict `sb init`'s `user.name`/`user.email` warning hint to actual Git missing-identity errors.
- **Wheel Lifecycle Docs (`README.md`):** Documented building (`uv build --wheel` / `pip wheel`), installing, upgrading, and uninstalling pre-built `.whl` files.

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
