# Second Brain 

Zero-dependency, idempotent setup and verification suite for deploying a local-first, stateful **Second Brain / Open Knowledge Format (OKF)** Markdown knowledge graph on **Windows**, **macOS**, and **Linux**—designed to be driven directly from any **CLI AI harness** (`agy`, `claude`, `codex`, `gemini`, `opencode`) or IDE agent (GitHub Copilot, Cursor, Windsurf) and protected by **NIST SP 800-53 Rev. 5** local security guardrails.

---

## Table of Contents

- [Prerequisites & Compatibility](#prerequisites--compatibility)
- [Quickstart](#quickstart)
- [Driving Your Second Brain from a CLI AI Harness](#driving-your-second-brain-from-a-cli-ai-harness)
- [`run.sh` CLI Reference](#runsh-cli-reference)
- [Architecture & Pipeline Flow](#architecture--pipeline-flow)
- [Repository Layout (MECE Inventory)](#repository-layout-mece-inventory)
- [Generated Vault Design (PKM + LLM-Wiki)](#generated-vault-design-pkm--llm-wiki)
- [Provider-Agnostic Control Plane & Workspace Skills](#provider-agnostic-control-plane--workspace-skills)
- [Security & Automated Red-Team Verification](#security--automated-red-team-verification)
- [Troubleshooting & FAQ](#troubleshooting--faq)
- [License](#license)

---

## Prerequisites & Compatibility

| Requirement | Supported Versions / Environments | Notes |
| :--- | :--- | :--- |
| **Operating System** | macOS, Linux, WSL, Windows (Git Bash / MSYS2 or PowerShell 5.1 / 7+) | `run.sh` is Bash 3.2+ compatible (works with stock macOS `/bin/bash`). |
| **Python Runtime** | Python 3.14+ **or** Astral `uv` | Zero third-party PyPI packages required (Python 3.14 stdlib only, including PEP 723 script metadata, PEP 750 `t`-strings, `uuid7`, and `sqlite3` FTS5). |
| **Git** | Git 2.20+ | Required for vault auditability, pre-commit hooks, and baseline commit (optional via `--no-git`). |
| **AI Harnesses** | Antigravity (`agy`), Claude Code, Codex CLI, Gemini CLI, GitHub Copilot, Cursor, Windsurf, OpenCode | All harnesses share `AGENTS.md` and `.agents/skills/`; Gemini & Claude also enforce `PreToolUse`/`PostToolUse` hooks. |

---

## Quickstart

### Option A: Parent Bash Entrypoint (`./run.sh` — macOS, Linux, WSL, Git Bash)

```bash
chmod +x ./run.sh ./scripts/*.py
./run.sh --target ./brain --enable-mcp
```

Run individual pipeline stages at any time:

```bash
./run.sh bootstrap --target ./brain
./run.sh hooks --target ./brain
./run.sh mcp --target ./brain       # optional: local SQLite FTS5 BM25 MCP (recommended at >150 nodes)
./run.sh verify --target ./brain
```

### Option B: Pure Python / `uv` (Cross-Platform)

```bash
uv run scripts/bootstrap_vault.py --target ./brain
uv run scripts/install_git_hooks.py --target ./brain
uv run scripts/enable_local_search_mcp.py --target ./brain  # optional: local SQLite FTS5 BM25 MCP
uv run scripts/verify_guardrails.py --target ./brain
```

### Option C: Windows Native PowerShell (5.1 / 7+)

```powershell
.\scripts\Setup-SecondBrain.ps1 -VaultPath ".\brain" -EnableLocalMcp
```

Inspect full PowerShell parameter documentation with:

```powershell
Get-Help .\scripts\Setup-SecondBrain.ps1 -Full
```

---

## Driving Your Second Brain from a CLI AI Harness

The primary workflow is **terminal-first**: you do not need an IDE or GUI app to operate the vault. Launching your CLI AI harness **from inside the generated vault root (`./brain`)** is what makes everything work automatically:

- **Control plane auto-load:** Your CLI harness reads `AGENTS.md` (or its thin adapter such as `CLAUDE.md` / `GEMINI.md`) and active priorities in `now.md`.
- **Skill auto-discovery:** Canonical workflows in `.agents/skills/` (`ingest`, `capture`, `ask`, `decide`, `lint`, `contradict`, `weekly-review`, `brief`) become available automatically.
- **Guardrail & MCP activation:** Harnesses with hook/MCP support automatically wire `.gemini/settings.json`, `.claude/settings.json`, and `.mcp.json` relative to the vault root.

### Typical Terminal Session

```bash
# 1. (Optional) Drop an external primary source into immutable raw/
cp ~/Downloads/architecture-paper.pdf ./brain/raw/

# 2. Enter the vault root and launch your CLI AI harness
cd ./brain
agy        # or: claude | codex | gemini | opencode
```

### Example Prompts Inside Your CLI Harness

| Goal | Example Prompt | What the Harness Does |
| :--- | :--- | :--- |
| **Ingest a primary source** | `Use ingest on raw/architecture-paper.pdf` | Hashes/sanitizes the source, compiles cited atomic notes in `wiki/`, updates `wiki/index.md`, and logs `INGEST` in `wiki/log.md`. |
| **Quick-capture a thought** | `Use capture to save this meeting note: ...` | Stages verbatim content into `inbox/YYYY-MM-DD-<slug>.md` without touching read-only `raw/`. |
| **Query your knowledge graph** | `Use ask to explain our findings on <topic>` | Reads `wiki/index.md` (or runs `wiki_bm25_search` MCP if enabled) and answers with `[[wiki/...]]` and `[[raw/...]]` citations. |
| **Record a decision** | `Use decide to record an ADR for <choice>` | Appends the next sequential `ADR-XXX` to `wiki/decisions.md` and logs `DECIDE` in `wiki/log.md`. |
| **Check for contradictions** | `Use contradict on wiki/notes/<topic>.md` | Cross-checks claims across `wiki/` and surfaces conflicts as `> [!warning] Conflicting Evidence`. |
| **Generate an executive brief** | `Use brief to summarize <project> for leadership` | Compiles a read-only memo/SOP directly in your terminal without mutating the graph. |
| **Audit & weekly review** | `Run lint` or `Run weekly-review` | Checks rule budgets, broken wikilinks, missing citations, and synthesizes the last 7 days of activity. |

### Review & Commit from the Terminal

After your CLI session writes or updates notes, inspect the diff and commit—`.git/hooks/pre-commit` automatically enforces `lowercase-hyphens.md` naming, YAML frontmatter, `raw/` immutability, rule-budget limits, and secret scanning:

```bash
git status
git diff
git add .
git commit -m "wiki: ingest architecture-paper"
```

> **Optional GUI/IDE Browsing:** Because the vault is plain Markdown with `[[wikilinks]]`, you can optionally open `./brain` in Obsidian, VS Code, or any Markdown reader anytime for visual browsing while still driving all writes and queries from your CLI harness.

---

## `run.sh` CLI Reference

`run.sh` is the primary cross-platform entrypoint. It enforces fail-closed upfront CLI validation (exit code `2`), discovers Python 3.14+ across `python3.14`, `python3`, `python`, `py -3.14`, `py -3`, and `uv`, safely unsets `MSYS_NO_PATHCONV` around native Python invocations on Git Bash/Windows, and aligns generated hook/MCP JSON configs for `python3*`, `py`, and `uv`-only hosts.

```text
Usage: ./run.sh [command] [options]
```

### Commands

| Command | Stage(s) Executed | Description |
| :--- | :--- | :--- |
| `setup` *(default)* | `bootstrap` -> `hooks` -> *(optional)* `mcp` -> `verify` -> baseline Git commit | End-to-end idempotent vault provisioning and verification. |
| `bootstrap` | `scripts/bootstrap_vault.py` | Materializes vault structure, `AGENTS.md`, adapters, skills, and runtime hooks. |
| `hooks` | `scripts/install_git_hooks.py` | Installs `.git/hooks/pre-commit` inside an existing Git-initialized vault. |
| `mcp` | `scripts/enable_local_search_mcp.py` | Installs `.gemini/mcp/local_wiki_mcp.py` and wires MCP client configs. |
| `verify` | `scripts/verify_guardrails.py` | Runs the 18-check adversarial security hook test suite. |
| `help` | *(none)* | Prints CLI usage reference and exits `0`. |

### Options

Value-taking options accept both `--flag value` and `--flag=value` syntax.

| Option | Default | Valid Commands | Description |
| :--- | :--- | :--- | :--- |
| `--target <DIR>` | `./brain` | All | Target directory for the generated vault. Rejects empty values. |
| `--model <NAME>` | *(omitted)* | `setup`, `bootstrap` | Optional model ID written to `AGENTS.local.md` and `.gemini/settings.json`. |
| `--enable-mcp` | `off` | `setup` | Wires the local zero-egress SQLite FTS5 BM25 MCP server during `setup`. |
| `--force` | `off` | `setup`, `bootstrap` | Overwrites existing control-plane and template files instead of preserving them. |
| `--no-git` | `off` | `setup`, `bootstrap` | Skips `git init`, pre-commit hook installation, and baseline commit. Mutually exclusive with `--no-commit`. |
| `--no-commit` | `off` | `setup` | Initializes Git and installs hooks, but skips recording the baseline commit. Mutually exclusive with `--no-git`. |
| `--no-color` | `off` | All | Disables ANSI colors on both `stdout` and `stderr` (highest precedence). |
| `-h`, `--help` | — | All | Displays usage reference and exits `0`. |

### Environment Variables

| Variable | Effect & Precedence |
| :--- | :--- |
| `FORCE_COLOR=1` | Forces ANSI color output even when piped/non-TTY. Overridden by `--no-color`. |
| `NO_COLOR` | Any non-empty value disables ANSI colors unless `FORCE_COLOR=1` is set. |
| `TERM=dumb` | Disables ANSI colors unless `FORCE_COLOR=1` is set. |
| `MSYS_NO_PATHCONV` | Automatically unset inside a subshell around Python/`uv` invocations so MSYS2 POSIX paths convert properly for native Windows runtimes. |

> **Stream Routing:** `[INFO]`, `[OK]`, `[PASS]`, and `[NOTE]` write to `stdout`; `[WARN]`, `[FAIL]`, and `[ERROR]` write to `stderr`.

### Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Command succeeded (or `--help` / `help` displayed). |
| `1` | Preflight or runtime error (missing Python/Git/helper script, failed guardrail verification, or failed Git baseline commit). |
| `2` | Fail-closed CLI usage error (unknown command/option, missing/empty option value, or incompatible flag combination such as `--no-git --no-commit` or `verify --force`). |

### Common Recipes

```bash
# Full setup with local FTS5 search MCP enabled
./run.sh --target ./brain --enable-mcp

# Upgrade control-plane templates & hooks in an existing vault (preserves wiki notes not in templates)
./run.sh bootstrap --target=./brain --force
./run.sh verify --target=./brain

# Air-gapped / CI smoke test without initializing Git or ANSI colors
./run.sh setup --target /tmp/ci-brain --no-git --no-color

# Initialize Git & pre-commit hooks but defer the initial commit for manual inspection
./run.sh setup --target ./brain --no-commit
```

---

## Architecture & Pipeline Flow

### Setup Pipeline (`run.sh setup`)

```mermaid
flowchart LR
    A["run.sh\n(Parse & Fail-Closed Validate)"] --> B["detect_python()\n(python3.14 -> py -> uv)"]
    B --> C["bootstrap_vault.py\n(Vault, AGENTS.md, Hooks, Skills)"]
    C --> D["install_git_hooks.py\n(.git/hooks/pre-commit)"]
    D --> E{"--enable-mcp?"}
    E -- Yes --> F["enable_local_search_mcp.py\n(SQLite FTS5 BM25 MCP)"]
    E -- No --> G["align_runtime_python()"]
    F --> G
    G --> H["verify_guardrails.py\n(18 Red-Team Security Checks)"]
    H --> I["record_baseline_commit()\n(Initial Git Commit)"]
```

### Runtime Security & Data Planes

```mermaid
flowchart TD
    RAW["raw/ (Read-Only External Sources)"] -->|sanitize_source.py\nfile_digest + PEP 750 t-string XML| AGENT["AI Coding Harness\n(AGENTS.md + .agents/skills/)"]
    INBOX["inbox/ (Quick Captures)"] <-->|Allow| AGENT
    AGENT -->|Tool Call| GUARD["pre_tool_guard.py\n(NIST AC-6 / SI-10)"]
    GUARD -->|Deny rc=2| BLOCK["Blocked: raw/, control-plane,\ntraversal, shell exfiltration"]
    GUARD -->|Allow rc=0| WIKI["wiki/ (Compiled OKF Graph)"]
    WIKI --> AUDIT["post_tool_audit.py\n(.gemini/audit.jsonl uuid7 + SHA-256)"]
    WIKI -.->|Optional Local BM25| MCP["local_wiki_mcp.py\n(In-Memory SQLite FTS5)"]
```

---

## Repository Layout (MECE Inventory)

| Path | Role | NIST Controls Enforced |
| :--- | :--- | :--- |
| [`run.sh`](./run.sh) | Cross-platform parent Bash entrypoint (`setup`, `bootstrap`, `hooks`, `mcp`, `verify`) with Bash 3.2+ portability, MSYS2-safe Python dispatch, and fail-closed flag validation. | Orchestration |
| [`scripts/bootstrap_vault.py`](./scripts/bootstrap_vault.py) | Standalone Python 3.14+ (`uv run` / PEP 723 compatible) materializer that creates the vault, universal `AGENTS.md`, thin provider adapters, 8 `.agents/skills/`, `rules/`, `inbox/`, and runtime hooks. | `AC-6`, `SI-10`, `AU-2`, `PT-2` |
| [`scripts/install_git_hooks.py`](./scripts/install_git_hooks.py) | Installs `.git/hooks/pre-commit` inside the vault to block leaked secrets, prevent edits to committed `raw/` files, and enforce `AGENTS.md`/`GEMINI.md` <= 200 lines & `lowercase-hyphens.md` naming + YAML frontmatter in `wiki/` and `inbox/`. | `IA-5(7)`, `SC-28`, `SI-7`, `CM-3` |
| [`scripts/enable_local_search_mcp.py`](./scripts/enable_local_search_mcp.py) | Optional local search installer that wires a zero-dependency SQLite FTS5 (BM25) MCP server (`.gemini/mcp/local_wiki_mcp.py`) into `.gemini/settings.json`, `.claude/settings.json`, `.mcp.json`, and `.vscode/mcp.json`. | `SC-7` (Zero Cloud Egress) |
| [`scripts/verify_guardrails.py`](./scripts/verify_guardrails.py) | Automated 18-test adversarial verification suite validating Gemini & Claude tool payloads, `raw/` & `.agents/` immutability, `inbox/` write allowance, fail-closed malformed JSON rejection, exfiltration blocks, Bidi Unicode stripping + PEP 750 `t`-string XML escaping, and `uuid7` + SHA-256 audit logging. | `CA-7`, `RA-5`, `SI-10` |
| [`scripts/Setup-SecondBrain.ps1`](./scripts/Setup-SecondBrain.ps1) | End-to-end Windows PowerShell orchestrator (preflight, bootstrap, Git hooks, optional MCP, self-test, baseline commit). | Orchestration |
| [`SECURITY.md`](./SECURITY.md) | Detailed threat model, defense-in-depth control matrix, trust boundaries, and vulnerability reporting guidance. | Governance |

---

## Generated Vault Design (PKM + LLM-Wiki)

Plain Markdown and `[[wikilinks]]` impose no folder structure of their own. The generated `wiki/` layout uses a **PKM + LLM-wiki convention combining three mutually exclusive buckets**:

1. **Zettelkasten / Evergreen Notes (`wiki/notes/`):** Atomic, single-topic concept and synthesis pages with `[[raw/...]]` provenance citations.
2. **PARA (`wiki/projects/`):** Active, time-bound initiatives linked to `now.md`, cleanly separated from evergreen reference notes.
3. **Entity-Graph / CRM Wikis (`wiki/people/`):** Recurring authors, stakeholders, and decision-makers isolated under dedicated NIST `PT-2` PII minimization governance (`rules/people.md`).

### Directory & Mutability Map

| Path | Role | Agent Mutability |
| :--- | :--- | :--- |
| `raw/` | Immutable external primary sources dropped by the human (PDFs, articles, transcripts). | **Read-Only** (enforced by `pre_tool_guard.py` & `pre-commit`) |
| `inbox/` | Quick-capture staging folder (`inbox/YYYY-MM-DD-slug.md`) used by `capture`. | **Writable** |
| `wiki/` | Agent-compiled OKF Markdown graph (`index.md`, `log.md`, `decisions.md`, `notes/`, `projects/`, `people/`). | **Writable** |
| `now.md`, `memory.md` | Active working focus and persistent user preferences/corrections. | **Ask-Gated** (explicit user confirmation) |
| `AGENTS.md`, adapters, `rules/`, `.agents/`, `.gemini/`, `.claude/`, `.mcp.json` | Control plane, lazy-loaded governance, skills, and security hooks. | **Immutable to Agents** (human-maintained) |

---

## Provider-Agnostic Control Plane & Workspace Skills

- **Single Source of Truth:** `AGENTS.md` defines all rules, directory planes, invariants, and skill routes (`<= 200` lines).
- **Thin Provider Adapters:** `GEMINI.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/second-brain.mdc`, and `.windsurf/rules/second-brain.md` defer verbatim to `AGENTS.md`.
- **Canonical Workspace Skills (`.agents/skills/`):** Natively auto-discovered by Antigravity (`agy`), Codex CLI, Gemini CLI, GitHub Copilot, Cursor, and OpenCode:
  - `ingest` — Hash/sanitize a `raw/` source and compile cited atomic notes in `wiki/`.
  - `capture` — Stage fleeting thoughts or snippets into `inbox/YYYY-MM-DD-slug.md`.
  - `ask` — Answer questions across `wiki/` with strict provenance and opt-in compounding write-back.
  - `decide` — Append numbered Architectural/Operational Decision Records (`ADR-XXX`) to `wiki/decisions.md`.
  - `lint` — Audit `AGENTS.md`, adapters, skills, YAML frontmatter, provenance, broken links, and orphans.
  - `contradict` — Red-team a note or claim against `wiki/` to surface `> [!warning] Conflicting Evidence`.
  - `weekly-review` — Synthesize the last 7 days of `wiki/log.md` and unprocessed `inbox/` captures.
  - `brief` — Compile a read-only executive memo, literature review, or SOP from linked `wiki/` nodes.

---

## Security & Automated Red-Team Verification

Every `setup` run executes [`scripts/verify_guardrails.py`](./scripts/verify_guardrails.py) (18 automated checks) covering:

- Legitimate writes allowed in `wiki/notes/` (Gemini `write_file`) and `inbox/` (Claude `Write`).
- Writes blocked (`exit 2`, `decision: "deny"`) against `raw/`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.agents/skills/`, `.mcp.json`, and `../../escaped.txt` path traversal (resolved fail-closed via `os.path.ALLOW_MISSING` and `PurePosixPath.full_match`).
- Malformed non-object JSON hook payloads denied fail-closed (`exit 2`, `decision: "deny"`).
- Exfiltration shell commands (`curl`, `Invoke-WebRequest`) blocked across Gemini `run_shell_command` and Claude `Bash`.
- Zero-width and Bidi Unicode override stripping (`U+200B`, `U+202E`, `U+FEFF`) plus PEP 750 `t`-string XML breakout/attribute escaping inside `<untrusted_source>` in `sanitize_source.py`.
- Post-operation `hashlib.file_digest` SHA-256 digest and RFC 9562 `uuid7` `event_id` logging to `.gemini/audit.jsonl` in `post_tool_audit.py`.

See [`SECURITY.md`](./SECURITY.md) for the complete threat model, NIST SP 800-53 / AI RMF control mapping, and vulnerability disclosure policy.

---

## Troubleshooting & FAQ

- **Baseline commit fails with `Author identity unknown`:** Configure Git locally (`git config --global user.name "Your Name"` and `git config --global user.email "you@example.com"`), or pass `--no-commit` to `./run.sh setup` and commit manually later.
- **Host lacks `python` on `PATH` (`python3`-only POSIX or `uv`-only Windows/macOS/Linux):** `bootstrap_vault.py`, `enable_local_search_mcp.py`, `run.sh`, and `Setup-SecondBrain.ps1` automatically detect `python3*`, `py -3*`, or `uv run --no-project python` and wire `.gemini/settings.json`, `.claude/settings.json`, `.mcp.json`, `.vscode/mcp.json`, and the portable `.git/hooks/pre-commit` dispatcher accordingly.
- **Windows Git Bash with `MSYS_NO_PATHCONV=1` exported:** `run.sh` unsets `MSYS_NO_PATHCONV` inside a subshell strictly around native Python/`uv` invocations so POSIX paths (`/c/...`) convert reliably to Windows paths without mutating your parent shell environment.
- **When should I enable `--enable-mcp`?** For small vaults (`< 150` notes), reading `wiki/index.md` directly is faster and keeps context minimal. Enable the local SQLite FTS5 BM25 MCP server (`./run.sh mcp --target ./brain`) once your graph grows past ~150 notes.
- **Is re-running `./run.sh` safe on an existing vault?** Yes. Without `--force`, `bootstrap_vault.py` preserves all existing files and `record_baseline_commit` leaves existing Git history untouched. With `--force`, only template-managed files (such as `AGENTS.md`, adapters, skills, and hooks) are overwritten; user notes in `wiki/notes/`, `wiki/projects/`, `wiki/people/`, `inbox/`, and `raw/` are not deleted.

---

## License

MIT — see [`LICENSE`](./LICENSE).
