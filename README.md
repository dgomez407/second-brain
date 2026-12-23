# Second Brain (`sb`)

Local-first Markdown and Git knowledge management for developers working across code repositories and AI coding harnesses.

Second Brain v2 ships as a **zero-dependency, Python 3.14+ CLI (`sb`)** with a global workspace-aware stdio MCP server, SQLite FTS5 + 1-hop `[[wikilink]]` search, deterministic lifecycle hooks, and native Client Adapters for Antigravity (`agy`), Claude Code (`claude`), Codex (`codex`), Gemini CLI (`gemini`), and `miniagent`. Plain Markdown + Git remain the sole source of truth; `.second-brain/index.sqlite` is strictly a rebuildable local index.

## Prerequisites

- **Python 3.14+**
- **`uv`** for global CLI installation (run `uv tool update-shell` if `uv`'s tool bin directory is not on your `PATH`)
- **Git** for Vault version control, file-scoped auto-commits, and the `pre-commit` guard

Need to install on a disconnected machine? See [Offline & Air-Gapped Installation](#offline--air-gapped-installation).

## Quickstart

Clone this repository, install `sb` once globally, create a Vault, wire your AI harness, and attach your code repository (`~` paths work in both Bash and PowerShell):

```bash
# 1. Enter the repo and install `sb` globally (stdlib-only runtime)
cd second-brain
uv tool install .

# 2. Initialize and register a new Vault
sb init ~/my-vault --alias work --default

# 3. Install one or more native Client Adapters once globally
sb install --clients agy
# Multiple clients: sb install --clients agy,claude,codex,gemini,miniagent

# 4. Attach a code Workspace to the Vault and verify health
sb attach ~/code/my-app --vault work --project my-app
sb doctor --workspace ~/code/my-app
```

Restart or reload your AI harness after `sb install` so it picks up the newly registered MCP server and lifecycle hooks.

To upgrade `sb` later after pulling repository updates, run `uv tool install --force --reinstall --no-cache .` (or `uv tool install --editable .` during local development), and to remove the global CLI run `uv tool uninstall second-brain` (Vault notes and `~/.second-brain/registry.json` remain untouched). You do not need to `cd` into the repository—`.` simply points `uv` at the source directory containing `pyproject.toml`, so `uv tool install /path/to/second-brain` installs `sb` globally from anywhere.

> **Custom PyPI mirror / corporate CA:** If `uv tool install` needs an internal package index (to fetch the `hatchling` build backend), edit the placeholder [`uv.toml`](uv.toml) at the repo root (or pass `--default-index` / `UV_DEFAULT_INDEX` / `native-tls = true`). Alternatively, install a pre-built `.whl` to skip the package index completely (see [Offline & Air-Gapped Installation](#offline--air-gapped-installation)).

## Day-to-Day Usage in Your AI Harness

Once `sb doctor --workspace ~/code/my-app` passes, open `~/code/my-app` in your AI client and work normally:

1. **Start a session:**
   - **Antigravity (`agy`) & `miniagent`:** `PreInvocation` automatically injects a compact ~600-token **Brief** (`now.md`, recent `ADR-XXX` decisions, compact note index, and the resolved `workspace` path) on turn 1.
   - **Claude Code, Codex, and Gemini CLI:** Ask your assistant to *"resume from Second Brain"* (or *"check Second Brain for current focus"*), which calls `sb_resume`.
2. **Pull context before editing code:** Ask *"what decisions or playbooks touch `src/auth/`?"* (`sb_context_for_paths`) or *"search Second Brain for token rotation"* (`sb_search`, then `sb_read` on relevant notes).
3. **Capture durable knowledge and ingest sources:**
   - Drop immutable PDFs, specs, or transcripts into `<vault>/raw/` and ask your assistant to *"ingest `raw/spec.pdf` into Second Brain"* (`sb_read` + `sb_capture`).
   - Record architecture choices by asking *"record an ADR in Second Brain for switching to short-lived tokens"* (`sb_decide` appends a sequential `ADR-XXX` to `wiki/decisions.md` with repo path anchors).
4. **Save a handoff before wrapping up:** Ask *"checkpoint our progress to Second Brain"* (`sb_checkpoint`), which updates your active `now.md` with the current Git branch/HEAD, progress, and next step.

### Bundled Antigravity (`agy`) & `miniagent` Skills

Running `sb install --clients agy` or `sb install --clients miniagent` installs `rules/AGENTS.md` plus four ready-to-use skills inside the plugin's `skills/` directory:

- **`brief`:** Generate a concise working briefing from `now.md`, Git state, recent ADRs, and optional topic hits.
- **`ingest`:** Compile an immutable source file in `raw/` into cited atomic notes in `wiki/notes/`.
- **`consolidate`:** Review recent Breadcrumbs, Git commits, `inbox/` items, and stale code-anchored notes before promoting updates into `wiki/`.
- **`contradict`:** Audit a decision or claim against supporting `raw/` sources and code paths for conflicts or drift.

## Everyday CLI Workflows

### 1. Share one Vault across multiple code Workspaces

Pass a distinct `--project <slug>` per repo so each Workspace writes its own `wiki/projects/<slug>/now.md` instead of overwriting the root `now.md`:

```bash
sb attach ~/code/api-service --vault work --project api-service
sb attach ~/code/web-client --vault work --project web-client
sb list
```

Git worktrees are isolated by design—attach each checkout explicitly rather than silently inheriting a sibling checkout's binding. Re-running `sb attach` for an already-attached repo safely updates its `--vault`, `--project`, or `--auto-capture` setting in place.

### 2. Connect an existing Vault on another machine

If you clone an existing Git Vault onto a new machine, do not re-run `sb init` (it refuses to overwrite an existing v2 Vault). Pass the cloned Vault path directly to `sb attach` to auto-register it and attach your repo in one step:

```bash
git clone <your-vault-remote> ~/my-vault
sb attach ~/code/my-app --vault ~/my-vault --project my-app
sb doctor --workspace ~/code/my-app
```

> Note: Git does not clone `.git/hooks/pre-commit` automatically. MCP and `PreToolUse` guards still enforce `raw/` immutability and secret scanning, and you can inspect any missing protections with `sb doctor`.

### 3. Opt in to automatic Breadcrumb capture and weekly Consolidation Digests

Enable detached `Stop`-hook capture for a Workspace (`--auto-capture` is off by default), then run `sb consolidate` to review Breadcrumbs, recent Git commits, uncompiled `inbox/` items, and stale code-anchored notes before promoting durable knowledge into `wiki/`:

```bash
sb attach ~/code/my-app --vault work --project my-app --auto-capture
sb consolidate --workspace ~/code/my-app --days 7 --format md
```

### 4. Search notes from the terminal (BM25 or local hybrid vector search)

```bash
# Fast local FTS5 BM25 search with 1-hop [[wikilink]] neighbors
sb search "token rotation" --workspace ~/code/my-app --kind decision --limit 5

# Repeat --kind to match multiple types (note, project, playbook, decision, person, inbox)
sb search "deployment" --workspace ~/code/my-app --kind playbook --kind note

# Opt-in local hybrid search (BM25 + loopback cosine RRF)
sb search "token rotation" --workspace ~/code/my-app --hybrid
```

To enable `--hybrid`, configure a **loopback-only** local embedding endpoint (`ollama` or `openai`-compatible) in `<vault>/.second-brain/config.json`:

```json
{
  "auto_commit": true,
  "episodic_decay_days": 45,
  "semantic_enabled": true,
  "semantic_backend": "ollama",
  "semantic_endpoint": "http://127.0.0.1:11434",
  "semantic_model": "gemma4:e2b"
}
```

Replace `gemma4:e2b` with any local open-weights model (or `YOUR_MODEL`). Non-loopback endpoints and HTTP redirects are rejected fail-closed.

### 5. Configure a read-only MCP adapter (or update an existing install)

Expose only the 4 read tools (`sb_resume`, `sb_search`, `sb_context_for_paths`, `sb_read`) when connecting untrusted or review-only sessions:

```bash
sb install --clients claude --readonly
```

Re-running `sb install --clients <client>` updates the existing adapter in place (for example, switching between read-write and `--readonly`, or changing `--command`).

### 6. Inspect health or detach a Workspace

```bash
sb doctor --workspace ~/code/my-app
sb detach ~/code/my-app   # Removes the mapping only; Vault notes stay untouched
```

## Vault Layout (Knowledge Planes)

Every Vault is a plain Git repository compatible with Obsidian, VS Code, or any text editor:

| Plane | Path | Mutability & Purpose |
| :--- | :--- | :--- |
| **Raw Sources** | `raw/` | **Read-only** immutable evidence; blocked by `PreToolUse`, `paths.py`, and Git `pre-commit` |
| **Active Focus** | `now.md` or `wiki/projects/<slug>/now.md` | Working handoff updated via `sb_checkpoint` |
| **Semantic Graph** | `wiki/notes/`, `wiki/projects/`, `wiki/people/`, `wiki/decisions.md` | Curated Markdown notes and sequential `ADR-XXX` decisions with optional `paths:` / `commit:` anchors |
| **Playbooks** | `wiki/playbooks/` | Verified procedural recipes |
| **Staging** | `inbox/` | Uncompiled quick captures awaiting review |
| **User Preferences** | `memory.md` | **User-only**; never mutated by MCP tools |
| **Local Index** | `.second-brain/index.sqlite` | Gitignored, rebuildable SQLite WAL FTS5 index, optional embeddings, and decaying episodic Breadcrumbs |

## MCP Tool Surface (`sb mcp`)

`sb mcp` runs a single protocol-pure stdio JSON-RPC 2.0 server and resolves the target Vault in strict priority order: explicit `workspace` argument -> unambiguous MCP `roots/list` -> process `cwd` (failing closed if ambiguous or unattached).

| Tool | Mode | Purpose |
| :--- | :---: | :--- |
| `sb_resume` | Read | Return active `now.md`, repo Git status, recent ADRs, compact note index, and optional `focus` hits |
| `sb_search` | Read | BM25 (or `--hybrid` RRF) search with 1-hop `[[wikilink]]` neighbor titles |
| `sb_context_for_paths` | Read | Surface path-anchored notes, playbooks, and ADRs for edited repo files with Git staleness status |
| `sb_read` | Read | Read a contained Vault file with SHA-256 provenance and `untrusted_data` tagging for `raw/` and `inbox/` |
| `sb_checkpoint` | Write | Update active `now.md` with Git branch/HEAD context and file-scoped auto-commit |
| `sb_capture` | Write | Create or append schema-validated notes in `inbox/`, `wiki/notes/`, or `wiki/playbooks/` |
| `sb_decide` | Write | Append sequentially numbered `ADR-XXX` to `wiki/decisions.md` + `wiki/log.md` with repo path anchors |

Write tools scan outgoing text for secrets, fail closed if target files have uncommitted human edits, and commit only the exact written files via `git commit --only` (set `"auto_commit": false` in `.second-brain/config.json` to leave writes unstaged).

## Client Adapters & Lifecycle Hooks

Install one or more adapters globally via `sb install --clients <list>`:

| Client | Flag | Config Destination | MCP | Lifecycle Hooks & Extras |
| :--- | :--- | :--- | :---: | :--- |
| Antigravity | `agy` | `~/.gemini/config/plugins/second-brain/` | Yes | `PreInvocation` (Brief), `PreToolUse` (Guard), `Stop` (opt-in Capture), `rules/AGENTS.md`, 4 skills (`brief`, `ingest`, `consolidate`, `contradict`) |
| Claude Code | `claude` | `~/.claude/settings.json` | Yes | `PreToolUse` (Guard), `Stop` (opt-in Capture) |
| Codex | `codex` | `~/.codex/config.toml` | Yes | — |
| Gemini CLI | `gemini` | `~/.gemini/settings.json` | Yes | — |
| miniagent | `miniagent` | `~/.config/miniagent/plugins/second-brain/` | Yes | `PreInvocation` (Brief), `PreToolUse` (Guard), `rules/AGENTS.md`, 4 skills (`brief`, `ingest`, `consolidate`, `contradict`) |

## CLI Reference

Global flags accepted by interactive commands: `--json`, `--no-color`, `--ascii`, `--version`. Invalid or incompatible flag combinations exit with code `2` before mutating disk.

| Command | Description |
| :--- | :--- |
| `sb init <vault-path> [--alias <slug>] [--default] [--no-auto-commit] [--no-git]` | Scaffold a Vault (manifest v3), install the Git `pre-commit` guard, and register it |
| `sb attach <repo-path> --vault <alias\|path> [--project <slug>] [--auto-capture]` | Bind (or update) a code Workspace attachment; auto-registers an existing Vault path if not yet registered |
| `sb detach <repo-path>` | Remove a Workspace binding (leaves Vault files untouched) |
| `sb list` | Show registered Vaults and attached Workspaces |
| `sb doctor [--workspace <path>]` | Verify Python 3.14+, registry ACLs, Vault containment, Workspace resolution, and Client Adapters |
| `sb search <query> [--workspace <path>] [--kind <k>] [--limit N] [--no-neighbors] [--hybrid]` | Search Vault notes from the terminal (`--kind` is repeatable: `note`, `project`, `playbook`, `decision`, `person`, `inbox`) |
| `sb consolidate [--workspace <path>] [--days N] [--format md\|json]` | Emit a read-only Consolidation Digest |
| `sb build [output-path] [--shims] [--verify] [--source-date-epoch N]` | Build or verify a byte-reproducible portable `sb.pyz` zipapp (`SHA256SUMS.txt` + `SHA384SUMS.txt`) |
| `sb install --clients <agy,claude,codex,gemini,miniagent> [--readonly] [--command <bin>] [--target-dir <path>]` | Install or update native Client Adapters |
| `sb mcp [--readonly]` | Run the workspace-aware stdio MCP server |
| `sb hook <pre-invocation\|pre-tool\|stop> [--client agy\|claude]` | Lifecycle hook entry point invoked by client hook configs |

## Troubleshooting

- **`sb` is not recognized after `uv tool install .`:** Run `uv tool update-shell`, open a new terminal, and verify `sb --version`.
- **`ImportError` or stale/shadowed `sb` binary after updating:** Run `sb doctor` to inspect package integrity, `PYTHONPATH`, duplicate `sb` binaries on `PATH` (for example, an active `.venv`), and `uv` / `uv.toml` / TLS configuration, then force a clean rebuild with `uv tool install --force --reinstall --no-cache .`.
- **AI client does not show `sb_*` tools after `sb install`:** Restart or reload the AI client, then run `sb doctor --workspace ~/code/my-app` to confirm both the adapter config and Workspace attachment report `[PASS]`.
- **An MCP write (`sb_checkpoint`, `sb_capture`, `sb_decide`) fails with an uncommitted-edits error:** Second Brain refuses to overwrite a target file that has unstaged/uncommitted manual edits (for example, from Obsidian or VS Code). Commit or stash your edits inside the Vault first, or set `"auto_commit": false` in `<vault>/.second-brain/config.json`.

## Offline & Air-Gapped Installation

Nothing in `second-brain` requires compilation: `src/second_brain/` is 100% pure Python 3.14 standard library (`dependencies = []`, zero C or Rust extensions).

**The one offline catch:** `pyproject.toml` uses `hatchling` as its PEP 517 build backend. On a disconnected machine with a cold package cache, installing directly from a raw source checkout (`uv tool install .` or `pip install .`) fails because the installer tries to fetch `hatchling` (and its 4 pure-Python dependencies) from PyPI just to assemble the wheel.

Choose whichever offline deployment path fits your environment:

### Option 1: Single pre-built `.whl` (Recommended)

[`pyproject.toml`](pyproject.toml) configures `hatchling` (`[tool.hatch.build.targets.wheel]`) to build a single tiny, cross-platform wheel (`dist/second_brain-*-py3-none-any.whl`) that works on Windows, macOS, and Linux:

```bash
# Build the wheel with uv
uv build --wheel

# Or build with plain pip (add --no-build-isolation if offline with hatchling installed)
python -m pip wheel --no-deps --wheel-dir dist .
```

Copy that single `.whl` file to the target machine and install, upgrade, or uninstall it with zero build backend, `uv.toml`, compiler, or network access:

```bash
# Install with uv (installs `sb` globally on PATH)
uv tool install --offline --no-index ./second_brain-*.whl

# Upgrade / reinstall from a newer wheel with uv
uv tool install --force --reinstall --offline --no-index ./second_brain-*.whl

# Uninstall with uv (leaves Vaults and ~/.second-brain/registry.json untouched)
uv tool uninstall second-brain
```

```bash
# Install with plain pip (no uv required)
pip install --no-index --no-deps ./second_brain-*.whl

# Upgrade / reinstall from a newer wheel with pip
pip install --force-reinstall --no-index --no-deps ./second_brain-*.whl

# Uninstall with pip
pip uninstall -y second-brain
```

### Option 2: Stdlib-only `zipapp` (`sb.pyz`) or direct source run

If `uv` and `pip` are unavailable, build a **byte-reproducible** single-file `sb.pyz` bundle (honoring `SOURCE_DATE_EPOCH`, with `SHA256SUMS.txt`, `SHA384SUMS.txt`, and optional cross-platform `sb` / `sb.cmd` / `sb.ps1` shims)—or run directly from the checkout:

```bash
# Build reproducible dist/sb.pyz + checksum manifests (+ optional --shims)
sb build dist/sb.pyz --shims
sb build dist/sb.pyz --verify

# Or build directly from a raw checkout using only Python 3.14 stdlib
PYTHONPATH=src python -m second_brain build dist/sb.pyz --shims
python dist/sb.pyz doctor

# Or run directly from the checkout (POSIX / Bash)
PYTHONPATH=src python -m second_brain doctor
```

```powershell
# Run directly from the checkout (PowerShell)
$env:PYTHONPATH = "src"; python -m second_brain doctor
```

If you wire Client Adapters without `sb` on `PATH`, pass `--command <path-to-wrapper>` to `sb install`. Because `--command` must be a **single executable path** (not `"python sb.pyz"`), create a tiny wrapper script first:

```bash
#!/usr/bin/env sh
# Save as ~/bin/sb and run: chmod +x ~/bin/sb
exec python3.14 /path/to/sb.pyz "$@"
```

```cmd
@echo off
:: Save as C:\tools\sb.cmd
py -3.14 "C:\tools\sb.pyz" %*
```

Then register it with `sb install --clients agy --command /path/to/wrapper`.

### Option 3: Source-tree install via a local wheelhouse

If your workflow requires running `install .` from a raw source checkout offline, stage `hatchling` and its 4 pure-Python build dependencies (`packaging`, `pathspec`, `pluggy`, `trove-classifiers`) into a local directory and point the installer at it:

```bash
uv tool install --offline --find-links ./wheelhouse .
```

## Further Reading

- [Domain Glossary (`CONTEXT.md`)](CONTEXT.md)
- [Security Model & Controls (`SECURITY.md`)](SECURITY.md)
- [Changelog (`CHANGELOG.md`)](CHANGELOG.md)
