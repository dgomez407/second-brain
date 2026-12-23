# Second Brain

Local-first Markdown and Git knowledge management for developers working across code repositories and AI coding harnesses.

## Language

### Core Entities

**Vault**:
A plain-Markdown, Git-versioned directory that stores durable knowledge, immutable sources, and a rebuildable local search index.
_Avoid_: Knowledge base, repository (when referring to the vault rather than code), store

**Workspace**:
A code repository, Git worktree, or project folder where a developer works with an AI harness.
_Avoid_: Project folder, repo root, working directory (when referring to the attached target)

**Attachment**:
A machine-local binding mapping one Workspace to one Vault, optionally scoped to a named Project slug and opt-in episodic capture.
_Avoid_: Connection, link, mount, bridge

**Project**:
An optional lowercase-hyphen slug scoping active handoffs and notes inside a multi-workspace Vault so separate Workspaces do not overwrite each other.
_Avoid_: Topic, namespace, scope

### Knowledge Planes

**Plane**:
One of the distinct durability and mutability zones inside a Vault: `raw/` (immutable evidence), `inbox/` (uncompiled staging), `wiki/` (curated semantic notes, decisions, and procedural playbooks), `now.md` (working handoff), and `memory.md` (user-only preferences).
_Avoid_: Layer, tier, folder

**Control Plane**:
The protected Vault files and directories (`.git/`, `raw/`, `memory.md`, `AGENTS.md`, `rules/`, `.second-brain/`, and harness configuration directories) that agent tools may never mutate directly.
_Avoid_: System files, metadata folder, protected zone

**Brief**:
A compact Layer-1 working context (~600 tokens) combining active focus (`now.md`), recent `ADR-XXX` decisions, compact note titles, and the resolved Workspace path for turn-one recall.
_Avoid_: Summary, prompt dump, handoff blob

**Breadcrumb**:
A deterministic, secret-scrubbed record of files edited, commands executed, or explicit decision cues captured from a transcript into the Vault's decaying episodic buffer.
_Avoid_: Log entry, event, memory item

**Consolidation Digest**:
A read-only report clustering recent Breadcrumbs, recent Workspace commits, uncompiled `inbox/` items, and stale path-anchored notes for human-approved promotion into `wiki/`.
_Avoid_: Weekly review, synthesis report

### Integrations

**Client Adapter**:
A harness-specific configuration installer and health inspector that wires Second Brain MCP tools and lifecycle hooks into one AI coding client (`agy`, `claude`, `codex`, `gemini`, or `miniagent`).
_Avoid_: Connector, provider, plugin wrapper
