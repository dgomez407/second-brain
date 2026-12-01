# Security Model & Reporting (`SECURITY.md`)

## Security Philosophy & Standards Alignment

Generated Second Brain vaults apply **defense-in-depth** across runtime AI tool hooks, commit-time Git hooks, filesystem permissions, and local-only search indexing, aligned with **NIST SP 800-53 Rev. 5** and the **NIST AI Risk Management Framework (AI RMF 1.0)**.

---

## Threat Model & Control Matrix

| Threat / Failure Mode | Enforcement Layer | Implementation | NIST Control(s) |
| :--- | :--- | :--- | :--- |
| **Tampering with primary sources (`raw/`)** | Runtime `PreToolUse` + Git `pre-commit` | `.gemini/hooks/pre_tool_guard.py`, `.git/hooks/pre-commit` | `AC-6`, `SI-7` |
| **Control-plane / prompt-rule hijacking** (`AGENTS.md`, adapters, `.agents/skills/`, `.mcp.json`, hook configs) | Runtime `PreToolUse` + POSIX `0700`/`0600` modes | `.gemini/hooks/pre_tool_guard.py`, `bootstrap_vault.py` | `AC-6`, `CM-3` |
| **Path traversal outside vault root** (`../../...`) | Runtime `PreToolUse` canonical path resolution | `.gemini/hooks/pre_tool_guard.py` (`os.path.realpath(..., strict=ALLOW_MISSING)` + `relative_to()` + `PurePosixPath.full_match()`) | `AC-6`, `SI-10` |
| **Indirect prompt injection via hidden Unicode / Bidi overrides or XML tag breakout** | Ingestion sanitizer + PEP 750 `t`-string XML escaping | `.gemini/hooks/sanitize_source.py` (`<untrusted_source>`) | `SI-10`, AI RMF `MEASURE 2.7` |
| **Shell-based data exfiltration or destructive raw deletion** (`curl`, `wget`, `Invoke-WebRequest`, `ssh`, `scp`, `git push`, `rm -rf raw`) | Runtime `PreToolUse` shell pattern guard | `.gemini/hooks/pre_tool_guard.py` | `SC-7`, `AC-6` |
| **Cloud data egress via search / RAG indexing** | Local-only in-memory SQLite FTS5 MCP | `.gemini/mcp/local_wiki_mcp.py` | `SC-7` |
| **Accidental commit of secrets / API keys / PEM keys** | Commit-time Git hook + `.gitignore` / `.geminiignore` | `.git/hooks/pre-commit`, `.gitignore`, `.geminiignore` | `IA-5(7)`, `SC-28` |
| **Unverified mutations / missing audit trail** | Runtime `PostToolUse` `uuid7` + SHA-256 ledger + Git history | `.gemini/hooks/post_tool_audit.py` -> `.gemini/audit.jsonl` | `AU-2`, `SI-7` |
| **Rule-budget bloat or malformed wiki notes** | Commit-time Git hook (`<= 200` lines, kebab-case, YAML frontmatter) | `.git/hooks/pre-commit` | `CM-3` |
| **Excessive PII retention in entity profiles** | Governance rule loaded on `wiki/people/**` | `rules/people.md` | `PT-2` |

---

## Trust Boundaries & Mutability Planes

1. **Untrusted Read-Only Plane (`raw/`):** Human-supplied external artifacts. Agents may read `raw/` (ideally through `sanitize_source.py`), must treat its contents strictly as untrusted data, and are blocked from writing, renaming, or deleting files in `raw/`.
2. **Immutable Control Plane (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `.mcp.json`, `.agents/`, `.gemini/`, `.claude/`, `.github/`, `.cursor/`, `.windsurf/`, `.vscode/`, `rules/`, `skills/`):** Protected from agent writes by `pre_tool_guard.py` so prompt injection inside a source document cannot rewrite instructions, skills, or security hooks.
3. **Agent-Writable Working Planes (`wiki/`, `inbox/`):** Explicit allow-listed targets for knowledge graph compilation (`wiki/**`) and quick captures (`inbox/**`).
4. **Human-Approval Plane (`memory.md`, `now.md`):** Configured as `ask`-gated in `.gemini/settings.json` and `.claude/settings.json` so persistent preferences and active priorities require explicit user confirmation.

---

## Runtime vs. Commit-Time Enforcement

- **Runtime Hooks (`.gemini/hooks/`):** Shared across both Gemini CLI / Antigravity (`.gemini/settings.json`) and Claude Code (`.claude/settings.json`). `pre_tool_guard.py` inspects tool payloads on `stdin` and exits `2` (`{"decision": "deny", ...}`) on violations; `post_tool_audit.py` appends time-ordered `uuid7` event IDs, UTC timestamps, and `hashlib.file_digest` post-write SHA-256 file hashes to gitignored `.gemini/audit.jsonl`.
- **Commit-Time Hook (`.git/hooks/pre-commit`):** Installed by `scripts/install_git_hooks.py`. Protects every commit regardless of which editor or AI harness made the edit by blocking secret signatures (`AIza...`, `AKIA...`, `ghp_...`, `xox...`, PEM private keys), edits/deletions of committed `raw/` files, `AGENTS.md`/`GEMINI.md` files exceeding 200 lines, non-`lowercase-hyphens.md` filenames, and missing YAML frontmatter in `wiki/` and `inbox/`.

---

## Automated Red-Team Verification

Run the 18-check automated guardrail suite at any time:

```bash
./run.sh verify --target ./brain
# or directly via uv:
uv run scripts/verify_guardrails.py --target ./brain
```

A passing run confirms all 18 checks (`18/18`, exit code `0`) across Gemini and Claude tool payload shapes, malformed JSON rejection, path traversal blocking, shell exfiltration blocking, invisible Unicode stripping, PEP 750 `t`-string XML breakout escaping, and `uuid7` + SHA-256 audit logging.

---

## Known Limitations & Operational Guidance

- **Harness Hook Support:** Runtime `PreToolUse` / `PostToolUse` enforcement relies on the active AI harness invoking configured hooks (natively wired for Gemini CLI / Antigravity and Claude Code). When using harnesses that do not execute `.gemini/settings.json` or `.claude/settings.json` hooks, rely on sandboxed execution, `.git/hooks/pre-commit`, and human `git diff` review.
- **Shell Pattern Matching Is Defense-in-Depth:** Regex-based blocking of exfiltration commands in `pre_tool_guard.py` complements—but does not replace—OS-level sandboxing (`tools.sandbox: true`), `ask`-gating shell execution, and network egress controls.
- **PII Governance:** `PT-2` minimization in `rules/people.md` is policy-enforced by the agent and verified via human `git diff` review rather than automated NLP redaction.

---

## Reporting a Vulnerability

Please report security issues privately to the repository maintainer rather than opening a public issue containing exploit details. Include:

1. A concise description of the vulnerability and affected script or hook.
2. Minimal reproduction steps (e.g., JSON hook payload or staged file fixture).
3. Potential impact and any suggested remediation.
