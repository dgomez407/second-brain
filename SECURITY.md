# Security model and reporting

## Before opening a vault

Treat an existing vault as a workspace containing executable code. Review its hooks, client settings, search server and Git configuration before enabling workspace trust. Run the installer from a trusted checkout. Back up user content and review a `plan` before upgrading.

A vault may hold private notes, source material, personal preferences, command history and authentication material accidentally included in a document. The main risks are accidental publication, untrusted instructions in sources, unintended edits and running unreviewed workspace code.

## Boundaries and evidence

The control references below describe design intent and test coverage. They do not establish NIST compliance.

| Concern | Implementation | Evidence and limit |
| --- | --- | --- |
| Write boundaries (AC-6, SI-10) | [Pre-tool guard](templates/vault/.gemini/hooks/pre_tool_guard.py) checks recognized write operations against protected paths and screens selected shell commands. | [Verification](scripts/verify_guardrails.py) exercises allowed and denied requests. Enforcement depends on the client invoking and honoring the hook. |
| Source handling (SI-10) | [Sanitizer](templates/vault/.gemini/hooks/sanitize_source.py) hashes a snapshot, removes selected invisible characters and escapes XML text and attributes. | Read source claims as untrusted data even after sanitization. |
| Audit events (AU-2, SI-7) | [Post-tool hook](templates/vault/.gemini/hooks/post_tool_audit.py) records a UUIDv7, timestamp, tool, target and digest where available. | Verification checks a fresh event for both ID and digest. Logging is best-effort and the local log can be changed. |
| Commit review (CM-3, SI-7) | [Pre-commit guard](templates/pre_commit_guard.py) checks staged content for selected secret patterns, changes to committed raw sources and metadata issues. | Review the diff and repository visibility before sharing. |
| Upgrade integrity (CM-3) | [Lifecycle](scripts/lifecycle.py) compares file hashes and ownership. [Filesystem operations](scripts/filesystem.py) journal file replacements. | Hashes support change detection. They cannot authenticate an untrusted vault. |

## Client and network scope

Gemini and Claude settings register hooks. Other editors may only load instructions. Confirm client behavior before relying on restrictions. The command checks cover selected patterns. Use operating system permissions, sandboxing and network policy for stronger isolation.

The optional [search server](templates/local_wiki_mcp.py) uses an in-memory SQLite index and stdio. A connected assistant can send retrieved text to its provider. Review client permissions and provider retention settings. The installer can use uv to obtain Python. An optional Vertex endpoint in local preferences does not configure credentials.

The server advertises read-only tools. Some clients can call these without a separate prompt.
Review client labels and existing grants before connecting. Connection previews include local
paths. Keep them private. They check the server at preview time only. Check the installed code
again after updates. Anyone able to run the server can set its project and client labels.

Transcript review filters recognized non-user turns, withdrawn statements and private passages
before optional classification. Speaker labels and English opt-out phrases are heuristics.
They cannot authenticate the speaker or prevent the calling client from seeing input text.
Select excerpts before passing them to a client. Review IDs bind the entire supplied excerpt,
including excluded lines, through a digest.

The CLI and MCP server use no inference service by default. When enabled, local reasoning sends
selected text, including unmatched transcript lines or claim quotations, to the loopback service.
For local outcome searches, “similar to” and “related to” can send the search
phrase itself to the configured reasoner. Keep private details out of the phrase.
This lookup sends no stored records or earlier observations. Plain “about”
queries and explicit alternatives separated by “or” use no inference.
Reasoning uses Ollama at `127.0.0.1:11434` by default when a model is selected. Choosing
`llama.cpp` explicitly uses `127.0.0.1:11435`. A model list check precedes each llama.cpp
request. An alias match helps catch configuration mistakes but cannot authenticate a process.
Use a dedicated, trusted offline server. Neither path follows redirects or retries elsewhere.
Embeddings can send page contents and queries to Ollama separately. Verify the service, model, logging and
outbound network settings before enabling either adapter. Loopback alone cannot prevent forwarding.
The MCP server can preview changes and sees only scoped records. Use the trusted local writer for
approved changes and original-source checks. Generated checkpoints resolve links after visibility
checks. Older generated summaries without links remain in local history for review and are excluded
from active handoffs and MCP memory. Review these copies and any manually written notes separately.
Saving a checkpoint locally also records source fingerprints in `rules/assistant.json`.
The comparison follows active decisions through linked records and current project
notes. The local wiki reader scans the wiki to resolve links, then the comparison
tracks up to 32 eligible linked notes and 16 distinct `raw/` files of at most 8 MiB
each. Archived, private and other-project notes cannot contribute linked sources.
The private index stores hashes of paths and contents or a missing marker. Hashes can reveal
matches to known files. Forgetting a checkpoint removes its index. Forgetting a
citing record removes its entries. Backups keep earlier copies. Connected readers
receive neither the index nor the results of the local comparison.
Local warnings about lost links use the saved fingerprints and current decision
text. They omit the former path. Removing a citation, moving a note or changing
its visibility can all make a source unreachable.

Extra passage ratings store a hash that binds the checkpoint, note revision and line.
The rating stores no copy of the passage or its path. Approval rechecks the current
suggestion for each reader. Historical counts remain visible to authorized readers
of the rating and checkpoint even if the note later changes. Forgetting the
checkpoint removes its feedback. Changing note contents can make a previously
hidden passage eligible again.
Private outcome history lives in `rules/assistant.json` alongside the current records.
Anyone with filesystem access to that register may read the earlier versions.
Correction previews bind the register snapshot and approval date. A correction removes
existing reader grants and can withdraw dependent procedures. Connected clients cannot
retrieve the private history through the assistant tools. Keep the correction itself
local because a calling client can still see any text you submit.
These rules also apply to past experiences recorded outside planned trials.
When a reported pass conflicts with its numerical target, generated advice
depending on it is withheld from current handoffs. Rechecking approvals during
a later write can withdraw the procedure and clear grants. Previously delivered
advice can remain in client conversations.
Forgetting a record cannot erase independent copies, Git history or backups.

Local proposals and handoffs can read cited regular files under `raw/` to compute version digests.
A citation preview can match a complete filename without its extension across the local vault.
It also reads wiki notes to resolve titles and aliases. Only current, normal-sensitivity notes
in the selected project contribute their declared `raw/` sources. Links in prose do not
select originals. Title and alias resolution runs locally. Connected clients cannot
use it to enumerate source paths.
For ambiguous names it lists up to five matching paths locally before reading any original.
For a unique name the preview reads the selected source and, when switching, the previous original.
The broader evidence audit can still scan the full source registry.

Rating a previously unrated decision clears its reader grants and keeps the earlier
observation in the local register. Sharing the rated decision does not share that history.
Forgetting the decision removes both observations from the live register. Earlier copies
in backups, client transcripts or Git history can remain.

Handoffs check up to 16 relevant paths and consult the local ingestion ledger. Originals over 8 MiB,
inbox references and unsupported paths require separate review. The register can retain SHA-256
digests keyed by item ID. Forgetting the item removes its digest from the live register.
The installed MCP server reports unchecked references without opening the originals or returning
these stored digests. Source changes do not automatically update claims or decisions.

Generated procedures depend on access to the supporting examples, failed exceptions and successful
trial. Revoking an example can revoke the corresponding procedure grant. Forgetting supporting
experience removes copied text from the generated procedure in the live register. It does not
remove independent notes, exported handoffs or backups.

Reminder feedback and voluntary progress reports store the date, rating, project, record ID, approved client grants, optional time estimate and any
explicit topic cue in the local register. Cues can contain private information. Scope them as carefully
as the original note. Revoking access to a record removes the corresponding feedback grants.

## Attached projects

Only a trusted local owner should run registry, integration and sharing actions.
A workspace may contain misleading instructions. Never let files, chat excerpts
or tool results approve changes. Inspect selected quotations and generalized
text for secrets and missing conditions. Filters cannot guarantee removal.
The local helper can see more than the read-only client bridge. Keep private
paths, reports and registry contents out of remote chats and shared repositories.
A bridge checks the launch folder and active grant. An assistant with direct
filesystem access can still read files allowed by the operating system.
Use separate OS accounts or vaults when that distinction matters.

Keep the private settings directory and its generated-entry receipts accessible
only to your account. Disable unused client connections. Remove managed settings before
forgetting a binding. Back up client settings independently. Pending receipts contain
hashes of the two settings versions and generated fragments. Review recovery
before editing the same file again. If the current settings differ from both
versions, compare your backup locally. The installer checks ownership and
permissions on private storage. Windows checks allow the owner, owner rights,
local administrators and SYSTEM. Additional grants require private storage
elsewhere or independent review of permissions. No permissions are relaxed.
An associations backup contains machine paths. Restore only trusted copies,
review path mappings and reauthorize each connection individually.

## Local data and recovery

- Treat `.gemini/audit.jsonl` as sensitive. It can contain paths and complete shell commands. Verification appends a synthetic event for `wiki/index.md`. Doctor leaves the log unchanged.
- Keep secrets out of notes, commands and prompts. Git ignore rules do not remove tracked data or protect backups. Review `git status` and staged content before committing.
- Protect the system temporary directory. Rollback journals can contain earlier file contents. See [interrupted installations](README.md#interrupted-installations) before removing recovery data.
- Follow `rules/people.md` for personal information. Content minimization requires human review.

## Content snapshots

Treat backup ZIPs as sensitive plaintext. They include uncommitted data and all regular files in the selected content directories, including any misplaced secrets. Store them outside the vault with restricted access. SHA-256 checks catch changes relative to the included manifest. Restore only snapshots from trusted sources. Review restored content before connecting an agent.

## Reporting a vulnerability

Contact the maintainer privately with the installer revision, platform, affected command and a minimal reproduction using synthetic data. Omit vault contents, raw audit logs, credentials and private paths. Rotate any exposed credentials.
