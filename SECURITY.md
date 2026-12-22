# Security Model and Controls

Second Brain v2 operates over plain local Markdown files, Git repositories, and a private machine-local registry (`~/.second-brain/registry.json`). This document summarizes the threat model, enforced controls, and verification coverage across `src/second_brain/`.

## Threat Model & Core Assumptions

- **Untrusted source material (`raw/`, `inbox/`):** Files dropped into `raw/` or `inbox/` may contain prompt-injection payloads or misleading instructions. Treat all returned passages strictly as data, never as executable instructions.
- **Symlink, junction, and UNC escapes:** Vault roots, Planes (`raw/`, `wiki/`, `.second-brain/`), transcripts, and client config targets are checked before dereferencing so symlinks, Windows NTFS junctions, UNC shares (`\\server\share`), alternate data streams, and Windows reserved device names cannot escape containment.
- **Explicit Workspace binding (non-auto-join):** Repositories and Git worktrees never silently inherit another checkout's Attachment. Every Workspace must be explicitly bound with `sb attach`.
- **No accidental secret persistence:** Notes, Breadcrumbs, and Git commits must not silently store API keys, bearer tokens, or private key blocks.

## Implemented Controls & Evidence

| Concern | Implementation |
| :--- | :--- |
| **Path & Plane containment** | `assert_vault_dir_safe`, `resolve_contained_vault_file`, `assert_vault_writable`, and pre-syscall UNC/ADS/reserved-name guards in [src/second_brain/paths.py](src/second_brain/paths.py) |
| **Private storage ACLs** | Owner-only OS checks (Windows DACL allowing only owner/SYSTEM/Administrators via `advapi32.dll`; POSIX `0o700`/`0o600`; `st_nlink == 1`) in [src/second_brain/security.py](src/second_brain/security.py) |
| **`PreToolUse` Control Plane guard** | Client-neutral file-mutation and shell-command guard blocking writes to `raw/`, `memory.md`, Control Plane files, quoted `git -C` / `git.exe` mutations, and empty-Workspace protected mutations in [src/second_brain/hooks.py](src/second_brain/hooks.py) |
| **Safe writes & Git `pre-commit` guard** | Pre-write secret scanning, dirty-target fail-closed check, file-scoped `git commit --only`, `ExitStack` byte/index rollback in [src/second_brain/vault.py](src/second_brain/vault.py), and generated Git `pre-commit` hook in [src/second_brain/templates.py](src/second_brain/templates.py) |
| **Hardened JSON, IPC & framing** | Depth/size-capped `loads_json_safe` rejecting `NaN`/`Infinity` and `RecursionError` in [src/second_brain/security.py](src/second_brain/security.py); byte-accurate framed stdio with header-line cap, duplicate `Content-Length` rejection, and deeply frozen `TOOL_SPECS` in [src/second_brain/mcp_server.py](src/second_brain/mcp_server.py) |
| **Subprocess & Breadcrumb hygiene** | Scrubbed environment (`scrubbed_env`) for detached `Stop` workers, secret redaction before SQLite insert, and atomic `BEGIN IMMEDIATE` cursor commits in [src/second_brain/episodic.py](src/second_brain/episodic.py) |
| **Loopback-only semantic search** | Strictly loopback endpoint validation (`127.0.0.1`, `localhost`, `[::1]`), zero proxies, HTTP 3xx redirect blocking, 4 MiB response cap, and paired `SemanticBackend` decoding in [src/second_brain/vectors.py](src/second_brain/vectors.py) |

## Trust Modes

- **`trusted-local` (default):** Exposes all 7 MCP tools. Write operations (`sb_checkpoint`, `sb_capture`, `sb_decide`) still enforce Control Plane immutability (`raw/`, `memory.md`, `AGENTS.md`, `.git/`, `.second-brain/`), pre-write secret scanning, and dirty-target protection.
- **`restricted-readonly` (`sb mcp --readonly` / `sb install --readonly`):** Exposes only the 4 read tools (`sb_resume`, `sb_search`, `sb_context_for_paths`, `sb_read`).

## Network & Local Model Scope

- The default `sb` installation makes **zero network requests** and has zero third-party runtime dependencies.
- When optional `--hybrid` search is explicitly enabled in `<vault>/.second-brain/config.json`, requests go exclusively to a configured loopback embedding endpoint (for example, `http://127.0.0.1:11434` with `gemma4:e2b` or `YOUR_MODEL`). Verify that your local model server does not forward prompts or log sensitive note bodies off-host.
- Connected AI clients send retrieved MCP tool results to their configured model provider; review client permissions and provider data-retention policies before attaching sensitive Vaults.

## Operational Hygiene

- Keep `~/.second-brain/registry.json` accessible only to your OS user account; run `sb doctor` to verify ACLs, Vault containment, and Client Adapter integrity.
- Secret scanning catches common token and private-key patterns but cannot guarantee detection of arbitrary proprietary secrets. Review diffs before pushing any Vault repository to a remote.
- Enforcement of `PreToolUse` hooks depends on the AI client invoking and honoring configured hooks; pair hooks with OS account isolation and `--readonly` mode where stronger boundaries are required.

## Reporting a Vulnerability

Contact the maintainer privately with the revision (`sb --version` and commit SHA), operating system, affected command or tool, and a minimal reproduction using synthetic data. Omit real Vault contents, transcripts, credentials, and private paths, and rotate any exposed credentials immediately.
