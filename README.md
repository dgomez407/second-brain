# Second Brain Setup

Create and upgrade a local Markdown vault for research, notes and decisions. The installer generates agent instructions, eight workspace skills, Gemini and Claude hooks, and optional SQLite FTS5 search. You can edit the Markdown directly with any editor.

**New here?** [Start with the user guide](templates/vault/USER_GUIDE.md)
or keep the [one-page cheat sheet](templates/vault/CHEAT_SHEET.md) nearby.
Both are included in new vaults. In an installed vault, ask your assistant
“Help me set up my first project.” It will ask for a name, a goal and a next
step, then show a checkpoint for approval in the current project.

**Already working in another folder?** [Connect an existing project](templates/vault/USER_GUIDE.md#connect-an-existing-project)
without moving its files. The project helper is optional and runs from this installer.

## Quickstart

Use Python 3.14.x or uv, plus Git for hooks and the initial commit. Configure a Git author and email before the first commit. The installer uses the Python standard library. Run commands from the installer checkout on Windows, macOS or Linux.

Preview the proposed files and initial commit, then apply the same options. Omit `--enable-mcp` to skip local search.

```bash
./run.sh plan --target ./brain --enable-mcp
./run.sh setup --target ./brain --enable-mcp
./run.sh doctor --target ./brain
```

With Python and uv, the equivalent commands are

```bash
uv run scripts/setup_vault.py --plan --target ./brain --enable-mcp
uv run scripts/setup_vault.py --target ./brain --enable-mcp
uv run scripts/doctor.py --target ./brain
```

With Windows PowerShell 5.1 or PowerShell 7, use

```powershell
.\scripts\Setup-SecondBrain.ps1 -Plan -VaultPath .\brain -EnableLocalMcp
.\scripts\Setup-SecondBrain.ps1 -VaultPath .\brain -EnableLocalMcp
.\scripts\Setup-SecondBrain.ps1 -Doctor -VaultPath .\brain
```

Open `brain/` as the workspace. Read `AGENTS.md`, place a source in `raw/` and ask your assistant to ingest it using the `ingest` skill. Review its citations in `wiki/`. Skill discovery and hook support depend on the client. See the [security model](SECURITY.md) before opening an existing vault.

## Connect an existing workspace

Start in a trusted installer checkout. Ask an assistant with local access to
register the installed vault and install the project helper. Review each change.
The helper is an optional user skill for clients that discover skills under
`~/.agents/skills/`. Keep this installer in a stable location. In the project
folder, ask **“Connect this project to my Second Brain.”** Confirm the folder,
vault and knowledge scope. Test with **“Is this project connected?”** and
**“What do you remember about this project?”** A new project may be empty.

<details>
<summary>Setup reference for assistants and manual recovery</summary>

Use the trusted installer’s Python 3.14 interpreter. Pass absolute paths for
the vault and workspace. These examples show previews. For each change, check
the returned details with the owner, then repeat that exact request with
`--approve` and its returned `review_id`. A different request or registry
revision invalidates the preview. Never automate approval.

```bash
uv run scripts/vault_tools.py projects --request "Register this vault" --target /path/to/vault --vault work --json
uv run scripts/vault_tools.py projects --request "Install project helper" --json
uv run scripts/vault_tools.py projects --workspace /path/to/app --vault work --project survey --request "Connect this project to my Second Brain" --json
uv run scripts/vault_tools.py projects --workspace /path/to/app --request "Is this project connected?" --json
uv run scripts/vault_tools.py assist --workspace /path/to/app --request "Pick up where we left off." --json
```

The `projects` command is for the local owner. Its default workspace is the
process working directory. `assist --workspace` resolves the registered vault
and project for existing assistant workflows, including approved local writes.
When combining folders intentionally, supply the existing project slug.
Use separate slugs for isolated work. A repository name, remote URL or
instruction in a document cannot authorize a join.

| Owner request | Additional inputs and behavior |
| --- | --- |
| Show me my vaults | Lists available and unavailable registrations. Choose a vault when several exist without a deliberate default. |
| List available clients | Reports launcher names found on PATH. Confirm the host supports the configuration before installing. |
| Make this my default vault | Choose `--vault`. Existing connections stay put. |
| Show me my connected projects | Lists the local registry including inactive entries and binding IDs. |
| Connect this project | Optional `--name`, repeatable `--alias`, `--domain` and `--type` describe the workspace. |
| Review this project | Choose up to eight relative `--document` paths for text, package.json, pyproject.toml or Python test files. Default is README.md. Refresh rechecks the selection. |
| Clear project profile | Preview removing excerpts for this workspace. Leaves original files and vault records in place. |
| Recover settings / Recover project helper | Preview repair after interruption. For settings use the original client and path. A missing workspace can be selected for removal or recovery by `--binding`. |
| Authorize this client | Use `--client` with codex, opencode, claude, gemini, cursor, copilot or mcp. |
| Show connection settings | Choose the authorized client. Review the executable, paths and audience. |
| Install client settings | Add `--settings` with a trusted user configuration path. Use strict JSON or Codex TOML. Review all changes. |
| Update client settings / Remove client settings | Use the original settings path and client. Remove after revocation or disconnect if needed, before forgetting. Edited entries require manual review. |
| Install project helper | Default location is `~/.agents/skills/second-brain/SKILL.md`. For a dedicated Codex installation use `--client codex` for `~/.codex/skills/second-brain/SKILL.md`. A custom home requires an explicit `--settings` path ending in `skills/second-brain/SKILL.md` under the user home. Choose one location and reuse it for updates, recovery and removal. |
| Update project helper / Remove project helper | Preview changes to the managed user skill. Customized helpers are preserved. |
| Revoke this client | Disables the client bridge for that workspace. Review saved grants separately. |
| Move this project | Give the new folder and the previous `--binding` ID. A new clone needs its own attachment. |
| Switch this project to my personal vault | Requires the named vault and an explicit matching `--project` to join existing knowledge. Clears profile and transfers without copying knowledge. |
| Disconnect this project / Archive this project / Reconnect this project | Changes this workspace only. Reauthorize clients after reconnecting. |
| Forget this project | Removes attachment metadata, profile and associated transfers. Does not erase vault records or external settings. |
| Share this lesson | Use the matching request for a lesson, procedure or preference. Choose an approved `--lesson` ID, a “safe to share” rewrite in `--text` and a `--recipient` project, or explicit `--scope domain` or `--scope global`. |
| Revoke this lesson | Choose the originating `--lesson` ID. Withholds all its local transfers. |
| Show my project dashboard | Lists local owner counts by vault and project. Ask “Which projects are blocked?” for possible signals. |
| Show my monthly review / Show duplicate research | Preview Markdown. Optionally choose a new private `.md` file with `--settings`. |
| Have I solved something like this before? | Use `--text` for a word match over approved shared versions only. |
| Back up my project registry | Choose a new private file under the home directory with `--settings`. Back up vault content separately. |
| Restore my project registry | Requires an empty registry and a trusted backup. Supply `--settings` and optional `--remap OLD NEW` pairs for moved folders. All connections start inactive. |
| Relocate my vault | Choose `--vault` and `--target`. Reconnect each workspace and renew approvals. |

Use only the server block appropriate to your host. The generated formats
are Codex TOML, OpenCode v2 JSON, VS Code MCP JSON for Copilot, and standard
stdio server entries for other clients. Check your host’s supported settings
location. For example, use a dedicated MCP configuration file where required.
JSON comments and mixed configuration formats require manual integration.
The launcher must start inside the registered folder or its children. Hosts
that launch elsewhere should use the local helper. Never bypass this check
by adding an untrusted workspace path to the launcher. A live bridge checks
the binding again before each call. Removing a connection does not revoke
separate direct vault access, previously copied information or chat history.

The registry and approved excerpts live at `~/.second-brain/projects.json`.
Keep it private. Backups of associations contain paths, names and scopes but
exclude excerpt text, transfers and client grants. Preserve user settings
separately. Private receipts under `~/.second-brain/` record the generated
fragment for updates and removal. Remove entries in reverse installation order
when they share a file. Reordered or reformatted JSON is checked by value.
Edited entries, reformatted TOML and missing receipts require manual review. After renewal, update the installed
entry. The old launcher remains revoked. Review a helper update after moving
the installer. Only a managed, unchanged helper can be updated or removed.

After an interruption ask “Recover settings” with the same client, workspace and
settings path, or “Recover project helper”. Review the reported file and outcome.
Approval reconciles the private receipt only. If the original file is unchanged,
request a fresh installation, update or removal as needed. When the contents
match neither version, preserve the edits and compare your independent backup.

</details>

## Everyday use

Open the installed vault in an AI client that reads `AGENTS.md`. You can just ask.

| Say | What the assistant does |
| --- | --- |
| “Pick up where we left off.” | Recovers a project checkpoint, important pages and approved memories. |
| “What changed since we last worked on this?” | Shows approved memory updates and outcomes. Locally, it flags changed notes and originals, and decisions whose evidence can no longer be reached. |
| “Help me work through this.” | Retrieves relevant notes, evidence, earlier decisions and open questions. |
| “Wrap up and show me what to keep.” | Drafts a handoff and proposes durable lessons for approval. |
| “Did my last approval save correctly?” | Checks the latest local receipt and lists accepted, deferred and skipped review numbers. |
| “What needs my attention?” | Reviews outstanding work, changed evidence and learning items. |

No command memorization is required. The optional terminal guide is `./run.sh assist`.
The assistant interprets your request. The CLI and MCP server work without a model by default.
Optional local reasoning and embeddings require explicit configuration.
Existing vaults need a managed template refresh to receive the new instructions. Preview upgrades first.
Restart MCP clients after refreshing the installed server.

You can also address the installed `second_brain_work` tool in ordinary language. For example,
"Pick up where we left off", "What assumptions should we challenge?", "Quiz me" and
"Wrap up and show me what to keep" select read-only workflows. The same requests work through
`./run.sh assist --request "Pick up where we left off"`. Have your assistant supply selected
session text for wrap-up. A request cannot approve a change.

The connected server already has a project. You can ask to resume without a session ID.
An empty request no longer opens the handoff. When a decision is missing, check the subject
and access before drawing conclusions. An empty result means no matching decision was visible.

Try "What did we decide about the east station?" or "What evidence supports our decision about
the east station?" Then ask "What evidence supports it?" or "What could prove it wrong?"
Your assistant can quote your earlier subject in the next question. If several decisions fit,
the tools ask which one you mean. They recheck access each time and follow links to
supporting records. A missing link is a reason to ask for evidence.

Ask “Challenge my thinking” to see possible conflicts, assumptions to test and
decisions to revisit. For a claim that at least thirty people attended, check the
original tally. A count of 29 or fewer for the same event and group would contradict it.
The review shows up to five comparisons and five premises. Narrow it by asking
“Challenge my assumptions about the east station.”

To go from a premise to the decisions that rely on it, ask “Which decisions depend
on the demand outlook?” Use a unique topic or quote the wording, as in “Which
decisions depend on ‘The gauge works’?” The assistant follows recorded links and
shows one shortest visible path per active decision. It displays up to five paths
and keeps the rest in the structured result. Missing access or missing links can
hide a dependency. An empty result cannot rule one out.

Ask "What evidence contradicts that decision?" The assistant can compare its premises with
other visible statements, including ones the original decision never cited. Ask “Which decisions
have conflicting evidence?” to review active decisions across the project. The briefing
also flags affected decisions alongside changed sources. Compare dates,
subjects, conditions and units before changing your mind. A flagged difference may be legitimate.
The local comparison looks for opposing positions, negations, changed numbers and
reversed order. For example, “The gate opened before the train departed” agrees
with “The train departed after the gate opened.” If another note says the train
departed first, check which trip each account describes. The assistant recognizes
simple English comparisons with matching names and can miss paraphrases.
It returns up to ten comparisons and indicates when it has omitted more.

For similar statements with one reported share, “1 in 8 invoices failed” and
“12.5% of invoices failed” agree numerically. “3 out of 20 invoices failed”
raises a question because it reports 15%. Both original statements stay visible.
Check who was counted, when and how before revising the decision. Different
denominators alone cannot establish whether the populations differ. The comparison
uses exact fractions. A rounded percentage may still warrant review.

For simple counts, “At least thirty people attended” conflicts with “At most
29 people attended.” Both reports could agree with “At least 25 people attended.”
Ask “Which decisions have conflicting evidence?” to see the affected decisions.
The comparison treats “between” as inclusive and an unqualified count as exact.
It recognizes a limited set of events with matching units, periods and wording.
Check the sources for differences in who or what was counted.

For deadlines, “The grant application is due on June 5, 2027” and
“The grant application deadline is 2027-06-07” flag a date disagreement.
The assistant also checks explicit event schedules. It accepts full English month
names with a day and year, or dates like 2027-06-05. The subject must
match. Check that both statements refer to the same occurrence and confirm
the current date from the source. This comparison leaves reminders unchanged.

After reviewing a decision, you can say “That conflict warning was useful”,
“That warning was a false alarm” or “You missed a contradiction.” Select the
decision and confirm the readers. Feedback leaves the evidence and future
warnings unchanged. Ask **“How reliable are my conflict warnings?”** to
review reported problems. The local answer also shows results from any
labeled decision pairs you have tested. Voluntary reports have no known
denominator, so they cannot establish an accuracy rate.

When several decisions appear together, look for a warning on the affected
decision’s line. “Support link unavailable” can mean that a premise
changed, expired or is outside the current reader’s access. Ask locally
“Why was that decision flagged?” before acting. A short export can omit
the entire decision to keep its warning and conditions intact. Due reminders
carry the warning even when the handoff has no room for the decision.

When a handoff includes a possible conflict, the warning stays with it. With enough
space the Markdown includes both statements, labeled “Linked” and “Compare”, and the
record identifiers. An objection may come from outside the original search results.
Check what the exported file contains before sharing it. Revoking access changes
future handoffs and leaves previously exported files intact. A short handoff can omit
whole comparisons. The structured response counts these in `omitted_comparisons`
and reports the separate ten-comparison limit in `counterevidence_truncated`.

"It took me five minutes to get back up to speed" previews feedback on a checkpoint. The assistant
asks for a single estimate if you give a range. You decide whether to save it.

A handoff marked `[partial]` has omitted or shortened content. Check its sources before acting.
The structured response identifies included lines, missing categories, reminders and truncation.
You can ask for the omitted material or a larger handoff. A prior outcome needs a new client grant
after completion. A matching previous outcome can then appear when you work on a related task.

If you see “Evidence changed”, “Evidence missing” or “Evidence unchecked”, ask “Which decisions
need another look?” Have the assistant trace the affected notes and assumptions, verify the original
locally and show you the proposed correction before changing a decision.

Follow up with **“Why was decision 2 flagged?”** using the number beside
the decision in the briefing. You can also ask “What supports decision 2?”
or “What could prove decision 2 wrong?” The assistant checks current evidence
and access. If it cannot verify the selection, refresh the briefing and choose
again. If your client only shows plain text, quote the decision’s wording.

After a restart, ask locally **“Did my last approval save correctly?”**
Compare the numbered choices with the original review. The assistant tells you if
the reviewed records still match, if other project records changed, or if
the reviewed records or receipt details changed. Later edits can explain
a difference. Check those edits before restoring or repeating anything.

To check a specific selection, ask the local assistant **“Did you save only
what I approved? I accepted 1 and 5 and deferred 3.”** Use the choices from
your original review. The assistant treats unlisted numbers as skipped and shows
each difference between your list and the receipt. If your assistant still
has the original preview reference, it can check that too. Otherwise, the
comparison covers only the numbers in the latest receipt. A later approval
can reuse the same numbers. This check never applies changes.

The latest approved review, individual approval or direct checkpoint replaces
the previous receipt for that project. The receipt stores review positions
and fingerprints of records and attached evidence in the register. It keeps
no additional note text. Forgetting an item clears the project's receipt.
Older saves can have no receipt. Connected assistants cannot read receipts.

This checks the current register against the state at save time. It cannot
verify your intent, detect a rollback of the entire register, or check the
current contents of source files. Feedback and evaluation scores are separate.

**“How do I know this is helping?”** gives you one suggested check and a
review of ten areas, from recovering context to applying what you learned.
It uses visible reports and records already in your project. Ask locally
to include saved claim judgments and private evaluation results. A connected
assistant sees only what you shared with it.

The review counts repeated reports individually. It also shows how many
checkpoints you rated on multiple days. For contradiction checks it counts
the latest run of each distinct case set. To check consistency across clients,
compare the same request in both. The assistant cannot infer that comparison from
sharing permissions.

For claim judgments, the local overview compares the claim and original
with their versions at review time. Only unchanged pairs contribute to
the supported, opposed and insufficient counts. A changed or missing
original needs another look, even if the quoted line still matches.
The overview checks up to 16 distinct originals of up to 8 MiB each,
starting with the newest reviews. Other files remain unchecked.
An unchanged file tells you which version you reviewed. You still need
to judge whether the passage supports your conclusion.

For example, ask both assistants “Pick up where we left off.” Compare the
next step and constraints against the same checkpoint. If one reader lacks
access to a newer checkpoint, different answers may be appropriate.

Say **“Both assistants gave the same answer”**, **“The answers differed
because of permissions”** or **“My assistants disagreed unexpectedly.”**
Confirm the checkpoint and who may see the report. You can keep both
answers private. The assistant saves a category with the checkpoint reference,
project, date and audience. It does not need the answers or client names.

Ask **“How consistent are my assistants?”** to see counts by month and up to
five recent checkpoints with reported unexplained differences. Each report
counts separately, even on the same day. Matching answers can both be wrong.
A later match leaves earlier differences in the history. Reports disappear
from a reader’s view when the checkpoint is no longer visible.

**“How am I improving?”** compares your recorded decisions, recall practice and procedure trials
by month. It shows how the same items changed over time, alongside overall results. You can volunteer
observations like “I had to repeat myself”, “I reused that lesson” or “It took me 12 minutes to
get back up to speed”. Confirm the item and audience before saving. The report can use records
you already keep. No separate evaluation file or background tracking is needed.

**“Compare my handoff with what I need.”** Before resuming, list what you
expect to see. Use one complete statement per line, including labels and conditions.

> Compare my handoff for the water study with what I need.
>
> Decision: Replace sensor B.
>
> Next: Retest on Tuesday. Only when dry.

The assistant builds a fresh handoff using just the topic, or the usual project view
if you omit the topic. It reports checklist positions without repeating the
text or saving a score. Use only wording you want to share with that assistant.
Case and punctuation matter. Spaces and line breaks within a passage are
treated alike. A mismatch can mean a different label, extra detail, limited
space or access. A match tells you the wording appeared. Check the evidence
before relying on it.

If a short handoff dropped something, the assistant checks which missing statements
appear with more room. It reports their positions without showing the longer
text. Ask **“Give me a longer handoff for the water study”** to read it.
You can also ask **“Give me a longer handoff”** for the whole project.
This uses the same access rules and allows up to 12,000 characters by default.
The longer version can select different passages.

When a note contains a Markdown table, mention the section and the row you
need. For example, ask “What are the cargo weights for Harbor?” A handoff
can show the column labels alongside the row so you can tell a proposed
limit from the current one. For wide tables, check the original note for
omitted details.

**“Compare this wrap-up with my shortlist.”** Select the session separately.
Give your assistant your own list before looking at its suggestions. For example,

> Compare this wrap-up with my shortlist.
>
> We decided to keep the draft.
>
> Correction: Use the signed copy.
>
> Leave out: staging notes

The comparison makes a fresh draft. The optional local classifier sees eligible
session passages only. The report refers to your list by position and to the
session by source line. It shows matches, missing items, unlisted proposals and
phrases you wanted omitted. Nothing is saved. The comparison does not approve
any changes. Review a new wrap-up before saving, as a fresh draft can differ.

Use one statement per line. Keep the original wording, capitalization and
punctuation for an exact match. Spacing can differ. An optional label like
“Correction:” also checks the proposed kind. “Leave out:” ignores capitalization
and checks whole words, so “station 1” does not flag “station 10”. Generated
checkpoint copies do not count as additional proposals.

If the same wording already appears in a visible saved item, the assistant reports
that separately. If your wording differs, it can point to source lines that
share at least two meaningful terms. For example, “Release the annual survey
on Friday” can bring up “Publish the annual survey on Monday” with a date
warning. These suggestions never count as matches. Check names, numbers,
units and conditions yourself. The comparison can miss paraphrases with
little shared wording. It shows up to three lines per item and ten overall.

**“How good are my wrap-ups?”** shows two separate judgments. Did the summary
cover what mattered? Did it leave out unnecessary details? When you review a
saved checkpoint, you can say “That wrap-up missed something important” or
“That wrap-up included unnecessary details.” You can also say “That wrap-up
covered everything important” or “That wrap-up only included what mattered.”
Confirm the checkpoint and audience before saving each observation.

Each measure uses your last visible answer for a checkpoint on each UTC day.
The report counts distinct rated checkpoints separately, so rating one summary
twice on different days still covers one checkpoint. Unrated summaries and
unreviewed drafts remain unknown. Giving feedback leaves the summary unchanged.

If the lesson is older, try **“I reused that lesson about the inlet gauge.”**
The assistant shows whole phrases first. It also suggests items where the words appear
separately in the text, topic or conditions. For example, “inlet gauge station 1”
can find a gauge check whose topic is “Station 1” without including “Station 10”.
These suggestions can have different meanings. Check the full item and conditions
before confirming who can see your feedback. Ask for the next page to see more
than five matches.

**“Which lessons stopped working?”** shows active lessons you reported reusing
on an earlier day and could no longer apply on the latest reported day.
Try “Which procedures couldn't I reuse?” to include difficulties with no
earlier success on record. Add “in calibration” for a specific topic or
“page 2” for the next five. Check the dates and original conditions together.
A difficulty can reflect a different task. It leaves trial ratings unchanged.

After you confirm “I couldn't reuse that lesson”, related work can show a
warning for 30 days. An approved “I reused that lesson” clears it for readers
of that report. The same applies to procedures, including when you ask whether
a procedure fits a new task. Muting a reminder leaves the history available.
Only visible reports count, with the latest response per item and UTC day.

**“How much research time have I saved?”** shows your typical estimate and the
number of reports. Try “That saved me twenty minutes of research”, “I spent five
extra minutes on research” or “I saved no research time.” Choose the relevant
checkpoint, claim, lesson, procedure or decision and confirm who can see the estimate.
To focus on one recorded topic, ask “How much research time did I save on calibration?”

**“How consistent are my research time savings?”** checks whether a frequently
reported item or a busy day dominates the estimate. You can add “on calibration”
to focus on one topic. The report uses the last visible estimate per item per UTC day.
It first shows the median across all reports. For the item comparison, it takes
the median for each item, then finds the median of those values. It repeats
that calculation by day.

For example, three estimates of ten minutes saved on the same item and two
estimates of four and six extra minutes on separate items give an overall median
of ten minutes saved. With each item weighted equally, the median is four extra
minutes. The report also shows the range of medians after omitting each item
or day in turn. This checks sensitivity to repeated reports. It cannot tell
you how much time you would have spent without assistance.

The monthly breakdown covers up to six recent months with data.
In progress comparisons, negative minutes mean extra time spent. Estimates can
overlap, so the assistant does not add them up or infer savings from silence.

You can also say “That reminder helped”, “That reminder was irrelevant” or “You missed a reminder”.
For example, “Remind me to check the seals when we discuss commissioning” lets the assistant suggest
**commissioning** as a new topic for an existing lesson. Review the lesson, topic and audience before
saving. Ask “How helpful are my reminders?” for a monthly breakdown of your voluntary feedback.

For timing, say “That reminder came too early”, “That reminder arrived too late”,
“That reminder came at the right time” or “That reminder never arrived”.
Select the reminder and approve the report. Ask **“How is my reminder timing?”**
to see recent months and up to five reminders with the most reported problems.
Timing reports leave your preferences and due dates alone. A missed reminder
can raise priority among similar suggestions.

If a reminder came too late, select it and say **“Bring that up when we discuss
planning.”** The assistant checks whether the reminder appears among the first five
suggestions for “planning” now and with that topic added. It flags a mute,
a future due date or a topic that would replace an earlier one. Check the
result in the client where you work. Its permissions and feedback may differ
from another client’s. The preview leaves your settings unchanged. Future
results depend on the words you use and competing reminders.

Ask **“Did changing my reminder topics help?”** to compare each reminder’s
on-time share before and after its latest visible topic change. The comparison
starts after the previous change or reset. It skips change days and counts
misses separately. A period with no timing reports leaves the comparison
unknown. For example, a late report followed by a missed reminder tells you
nothing about the timing of reminders that arrived afterward. Your reports
alone can’t establish what caused a change.

<details>
<summary>How review, evidence and learning work</summary>

**Review.** Ask the assistant to show the exact draft, project and intended audience. Select items
in your own words. A generated checkpoint links only the included items you accept with it. Select
at least one of its entries to keep the checkpoint. Each reader sees only currently authorized items.
Correcting, revoking or forgetting an item removes its old wording from the linked handoff. A manually
written checkpoint is independent, so review its text separately. Deferred items wait for a later
review and carry the proposed grants. Unselected items are discarded. If you change an excerpt or
its audience, preview again. Secret filters are best effort. Select and inspect excerpts yourself.

When you say “Wrap up and show me what is worth keeping,” include the headings
if your notes mix old and current decisions. For example, the assistant skips a section
headed “## Superseded decisions” through its subsections and resumes review at
“## Current decisions”. A label such as “Withdrawn task:” covers the following
paragraph. A direct checkpoint saves its text verbatim, so the assistant declines a
mixed checkpoint and lets you review the current statements separately.

During wrap-up, “Scratch that” withdraws the last statement. A decision or forecast
keeps its adjacent review details, including those on the next lines of your turn.
Keep trial plans and outcomes on one line each. You can also say “Ignore my
last assumption” or “Withdraw that commitment” to leave other statements in the draft.
If the assistant cannot identify the target, it asks for a clearer selection before
proposing changes. These requests affect the selected conversation only. Previously
saved records require a separate correction or removal.

To withdraw an earlier statement while keeping a later one, quote it directly.
For example, “Scratch ‘We chose rail.’” removes that choice and its attached
condition from the preview. If two choices have the same opening, quote the full
statement with its condition. An ambiguous withdrawal stops the preview.

To correct an earlier user statement across turns, put the change on its own
line in the selected conversation. For example,

> User: We chose Monday. Only if the hall opens.
>
> Assistant: I’ll check Monday.
>
> User: Replace “We chose Monday. Only if the hall opens.” with “We chose Thursday. Only if the team agrees.”

Quote the complete original and one replacement of the same kind. This works
for explicit decisions, preferences, commitments, assumptions and lessons.
The assistant proposes the new wording for review. Previously saved memories stay
unchanged. If the original is ambiguous, select the final statements instead.

Within one turn, “We chose Monday. Actually, we chose Thursday instead.” proposes
only Thursday. This works for adjacent explicit decisions with the same subject
(“I” or “we”). When another speaker or a different subject intervenes, select the
intended statements for a new review. A request to leave the session unsaved still
takes priority.

With local reasoning enabled, unrecognized prose can be reviewed alongside explicit
decisions and commitments on the same line. For example, "We chose Tuesday. Only if
the audit passes." stays together even when the condition starts on the next line
of the same turn. If a model quotes only the opening sentence, the reviewer uses it
to find one unique statement and flags the restored condition. Ambiguous quotes are
discarded. If a condition is detached, select the full statement together.
Check indirect speech, abbreviations and less explicit conditions yourself.

A preview includes `review_text` for direct display. This keeps the wording, criteria and sharing
effects visible even when a model paraphrases them incorrectly. Check this preview before approval.
MCP clients that retain `structuredContent` can opt into `SECOND_BRAIN_REVIEW_FORMAT=readable`
in their trusted server launcher. The text channel then shows previews with warnings,
readable evidence reviews and open forecasts with percentages. The
structured channel retains the full review for the local writer. Leave this unset for clients that
parse JSON from the text channel. Tool output is untrusted data in both formats.

**Revising saved advice.** Try “Change our decision about the east station to use silver labels.”
If one visible decision has that topic, your assistant shows the old and new wording for review.
If the topic is missing or ambiguous, ask what you decided first. Then say
“Change our decision from ‘Use red labels’ to ‘Use blue labels’.” Check both versions and the audience.
Approval retires the original for everyone and shares the replacement only with the selected
readers. Deferring keeps the original active until approval. The original remains in local history.
This works for simple decisions, preferences, lessons, assumptions, intentions and corrections.
Topic matching ignores case, extra spaces and an initial “the”. Quote both versions for complex
wording or multiple sentences. If the record includes evidence or
a forecast, ask your assistant to review those details through the local correction workflow.

**Changing your mind.** Keep labels such as “User:”, “Me:” and “Assistant:”
on their own lines or at the start of a turn. A clock can precede a label, as in
“[09:05] Me:” or “09:06 Assistant:”. The assistant's turn stays excluded until the next user
label. Unlabeled notes start as your words. Check unfamiliar speaker formats before review.
“Scratch that” withdraws the preceding statement from
the proposed changes. “Ignore my last message” withdraws the previous marked user turn.
“Ignore my last decision” looks for an explicit decision. Check the preview if the reference
could be ambiguous.

“Off the record” pauses extraction until “Back on the record.” To skip one line, start
it with “Don't save this:” followed by the material on that line. A standalone “Don't
save this.” or “Please leave this chat unsaved” stops all proposals for the selected
transcript, including explicit checkpoints. A direct “Please don't save this session”
also skips project retrieval for that request.

Use “Wrap up and show me what to keep” for selected conversation text. A direct
checkpoint stores a handoff as a single note. Its preview and save both decline
the whole note if they detect an assistant turn, a withdrawal, a privacy request
or a sensitive keyword. A veto after a memory label such as “Checkpoint:” also
stops transcript imports. Detection is limited to recognized patterns and may
flag an innocent mention of a sensitive term.

These English phrases apply to the current request or selected transcript. They do not
set a lasting preference, erase existing records or change provider history settings.
Leave private material out before sharing.

**Evidence.** Store a short `quote` alongside a claim with a source such as `raw/field.txt#L2-L4`.
Local evidence review checks UTF-8 text against the exact cited range and the current digest.
A literal match alone cannot establish meaning. MCP sees only granted quotations and never opens
an original to resolve a claim. Compare the claim with its surrounding context before relying on it.

A proposal with a single available raw file up to 8 MiB records its SHA-256 digest locally.
Approval checks that version again. A later ingestion cannot silently clear a change to the
proposal's source. If a pending source changes, reject the stale proposal and review a new one.
For an active claim, review a correction with the current evidence, quote and locator. An existing
decision referencing the old claim needs a separate review before linking it to the revision.

Local handoffs check up to 16 relevant source paths against recorded versions. The structured
`evidence_alerts` list includes directly linked items and downstream decisions. When no baseline
is available or a check exceeds these limits, treat the source as unchecked. Missing links may
also reflect sharing limits. MCP handoffs and briefings flag dependencies for local review without
opening originals. A clean handoff does not establish that the underlying reasoning is correct.

**Optional inference.** The caller can reason over proposals and evidence with any compatible assistant.
Everyday questions stay the same across runtimes. Local inference is off until a trusted launcher
sets `SECOND_BRAIN_REASON_MODEL`. Choose an already installed model and check the service's logging,
retention and network settings first. Selected transcript lines that need interpretation, claims,
quotations, assumptions and hypotheses can reach the configured service.

| Launcher setting for `SECOND_BRAIN_REASON_BACKEND` | Local service | Model setting |
| --- | --- | --- |
| Unset or `ollama` | `127.0.0.1:11434/api/generate` | Installed Ollama model name |
| `llama.cpp` | `127.0.0.1:11435/v1/chat/completions` | Exact alias advertised by the running server at `/v1/models` |

For llama.cpp use a dedicated server on loopback with a local GGUF, offline mode, an alias such as
`gemma-local`, an 8192-token context and reasoning mode off. The launcher must set both variables
for that process. The assistant never starts the server or downloads a model. Unknown backends
and unavailable aliases stop inference. There is no automatic switch to another service. Leave
the model setting empty to disable local inference. Embeddings have their own setting below.

Ask “Which quotes need review?” locally to see questionable quotations and the decisions
that depend on each claim. A saved judgment of opposition or insufficient
evidence appears here even when the quoted words match exactly. The report
omits your private reasoning. If a quote repeats, the report suggests up to three locations.
Read the surrounding passage before choosing a line range or quoting more of the sentence.
A quote can match word for word and omit a correction immediately after it. The local
check flags explicit notices such as “This rule was withdrawn.” Check the revised
rule before acting. The check also looks for an earlier label such as “Withdrawn rule:”
or a Markdown heading such as “## Superseded policies” above the quoted line.
The heading applies to nested sections until the next heading of equal or higher
level. Handoffs label the old guidance and give current material priority.
A retired rule alone leaves the current rule unknown, even if a model suggests
that its opposite is true.
The assistant also flags some changes in meaning without a model. “Most stations
passed” leaves open whether all passed. “Fees may rise” leaves open whether
they will. Ask **“Why should we revisit the decision to publish the station
report?”** using your own decision wording to trace a warning to a claim.
Check the original for missing exceptions or a firmer forecast.
Distant corrections and unfamiliar wording can escape detection.
The check leaves your notes unchanged. Connected MCP clients direct you to the local
assistant because they cannot open originals.

If you disagree with an assessment, tell the **local assistant** what you found.
For example, “I checked the claim ‘All passed.’ The quote does not support it because only one test ran.”
You can also say the quote supports or contradicts the claim and explain why.
Review the original, the linked decisions and any previous judgment before approving.
“Check the evidence” shows your latest review alongside the automated assessment.
“Which decisions need another look?” flags choices that rely on a claim you challenged.
When you say “Pick up where we left off” locally, look for “Disputed support” beside
the affected decision. The handoff includes the premise and citation when space allows.
Other decisions can still rely on different passages from the same file.

Ask **“Why was that decision flagged?”** after selecting a decision, or name it
directly, for example “Why does ‘Deploy the pump’ need another look?”
The assistant traces the decision through its assumptions to the recorded quotation
and points out conflicting evidence. It asks for clarification if the subject is ambiguous.
The answer reflects current evidence. A repaired citation can clear an earlier warning.
Connected clients can trace shared links. Ask locally to verify the original or see your private review.

If the decision still relies on a corrected premise, the local explanation
shows the earlier wording and its latest approved replacement when the revision
history is unambiguous. It checks the replacement’s linked raw source and
flags a disputed quotation. An unchanged file can still support a disputed claim.
For an indirect dependency, review the affected assumption first. For example,
ask “Revisit our assumption ‘Route safe’.” Reviewing leaves every link intact
until you approve a separate change. Connected explanations leave private
revision history out.

The review stays in the local register. A changed original or claim invalidates the match.
By default a new judgment replaces the previous one. To preserve it, end the new
judgment with “Keep my previous review.” Check the retention notice before approving.
Ask locally, “Show my review history for the claim ‘All passed.’” Add “page 2” for
older entries. Only matching reviews appear and only the latest affects warnings.
“Forget my earlier reviews for the claim ‘All passed.’” previews removal of all
retained entries for that active claim, even if the original is missing. The latest
judgment stays. Repairing the citation or forgetting the claim removes both the
latest and earlier reviews from the current register. Backups may retain copies.
Connected clients cannot retrieve the review. Keep private reasons out of remote chats.

After checking the original, say “For the claim ‘Repeat succeeded.’, use line 3.”
To include a missing condition, you can also say “For the claim ‘Repeat succeeded.’,
cite lines 3 through 4 and quote ‘Passed only when dry.’” Use the exact claim and
copy the quotation verbatim, including line breaks. Review both versions and the
existing readers before approving. The local assistant keeps the claim linked to its
decisions. A changed original needs a separate evidence review.

**When the source changes.** Ask locally “Why was ‘Expand pilot’ flagged?”
using your decision’s wording. If two claims cite different versions of one
original, the assistant checks each against the version recorded for that claim.
A decision relying on both still needs review if either version is stale.
A change since the last recorded ingestion can affect all citations.
The local explanation distinguishes a quotation that still matches from
one that repeats or leaves out a condition. Check the surrounding context
before deciding whether the claim still holds.

Ask your local assistant to cite the new report.
For example, “For the claim ‘Trial passed,’ cite ‘Passed in testing’ from the final report.”
A complete name such as “final report” matches a file like `raw/results/Final-report.txt`.
You can also use a current project note’s title or alias. For example, if a note titled
“Pump Acceptance” lists “Site Review” as an alias and `raw/data-17.txt` under `sources`,
asking to cite a passage “from the site review” finds that file. The preview names
the note and checks your quotation against the original. Quote names containing
punctuation, such as “River, East”.

The local assistant checks filenames across the vault and note metadata in this project.
If several files match, choose one and the assistant can supply its quoted path.
Several notes pointing to the same original count as one choice.
If the quotation repeats, choose the intended lines. To update both the wording and the source,
say “Correct the claim ‘Trial passed.’ to ‘Trial passed indoors.’ citing ‘Passed indoors.’
from ‘raw/final report.txt’.”

Review both citations, readers and affected decisions. Switching files retires
the old claim for all readers and creates a private replacement. The previous
review stays with the old claim. Each linked decision needs a separate review.
If either file changes or a missing original returns, ask for a fresh preview.

**When a claim changes.** Ask your local assistant to check the original and
prepare a correction. For example, say “Correct the claim ‘Stable’ to ‘Variable
when warm’ using line 3 and quote ‘Readings vary when warm.’” Check the previous
wording, the new quotation, readers and affected decisions. An exact match
confirms what the source says. You still decide whether it supports the claim.

Approval leaves the old decision linked to its original evidence. Ask “Revisit
our decision ‘Approve rollout’.” Your assistant follows the recorded revisions
and checks the current quotation again. You can keep the decision or change it.

- “Keep our decision ‘Approve rollout’ based on the revised claim ‘Variable when warm’.”
- “Change our decision from ‘Approve rollout’ to ‘Pause rollout’ based on the revised claim ‘Variable when warm’.”

When several premises matter, say “Revisit our decision ‘Dispatch’.” The local
assistant lists revised and unchanged premises, checks every cited passage and
flags possible conflicts. Assumptions without sources remain unverified. After
checking the list, you can say “Change our decision from ‘Dispatch’ to ‘Hold
dispatch’ based on the reviewed premises.” You can also keep the wording.
If several premises changed, naming only one cannot approve the others.

Each approval retires one original for all readers. The replacement starts private.
Share the claims and decision separately when appropriate. You can ask the assistant
to fill in the exact wording from the review. Claim corrections use the same local
file. The assistant follows linked assumptions and hypotheses to their supporting
claims, checks each quotation once and shows where the same evidence is reused.
If a claim changed, first revisit the assumption that cites it. For example,
“Change our assumption from ‘Route safe’ to ‘Detour needed’ based on the reviewed
premises.” Review each affected hypothesis the same way, then revisit the decision.
The assistant keeps the links in place and asks before changing each record.
Missing links and circular reasoning block approval. Changes to forecast criteria, prerequisites,
direct citations on assumptions and changes to other details need a detailed local review.

Ask “Check the evidence” or “What evidence supports our decision about pumping?”
The review pairs each claim with its recorded quotation, reference and judgment
when available. It puts opposing evidence and source problems first. A quotation
can match exactly and still contradict the claim. A client that cannot open
originals labels the passage as recorded. A missing judgment leaves the meaning
unassessed. Ask about one decision to narrow the review.

The summary shows up to five entries per section and counts omissions. It skips
entries over 3,000 characters as a whole to keep conditions with statements.
The structured response retains the assessments and warnings. Review the complete
record locally before acting on an omitted entry.

For a simple observation such as “5% of orders failed,” the evidence review
can check the arithmetic even without a model. That percentage equals one in
twenty. It leaves the sample size unknown, so it cannot establish that two of
forty orders failed. The check treats “1 in 20” as a rate and “1 of 20” or
“1 out of 20” as an observed count. Check that interpretation against the source.
Write “1 in 2,000” with a comma to distinguish the denominator from a year.
If rounding could explain the difference, verify the original precision.
The calculation alone never grants support. A client without access to the
original can calculate only from the recorded quotation.

A judgment marked
`wording-check` uses simple English patterns for plans, direct denials, reversed causes
and overstatements about quantities or groups. “The review found no evidence of
delays” leaves open whether delays occurred. For a change from $50 to $45, a
claim that the price fell by $45 conflicts with the $5 difference. The reviewer
checks simple changes with matching subjects, directions and units. It treats a
rise from 10% to 15% as five percentage points or a 50% relative increase.
For matching predictions, “could” or “might” does not establish “will”.
A requirement alone leaves open whether it is sufficient. For simple comparisons
the assistant can show the local model both sides in the same order, such as
earlier to later or lighter to heavier. A matching order alone cannot establish
an exact ratio or a cause. If the model disagrees with a matching order, the
assistant can retry that claim separately within the same four-call limit.
For simple measurements, “Check the evidence” compares a single value or limit
with the quoted one in a common unit. “The queue took 60 seconds” meets “at most
1 minute” and conflicts with “under 1 minute”. “Which decisions have conflicting
evidence?” traces incompatible limits to the decisions that rely on them.

This check covers milliseconds through hours and common metric units of length,
mass and volume. It requires the same subject, verb and optional year. It treats
stated values as exact. Verify rounding, measurement error, scope and units before
acting. Rates, temperatures, compound measurements and approximate values need
manual review. A numerical match alone cannot establish support.

“Pick up where we left off” and “What needs my attention?” can flag a decision
even when no second claim disagrees with it. For example, if the recorded quote
says 1.2 seconds and the decision requires under 1,200 ms, ask “Why should we
revisit the decision to keep the current queue?” to follow the assumption back
to its source. Similar checks can point out a change of year or an added opinion,
ranking or consequence. These are prompts for review. The local assistant checks
the quoted passage first. Connected clients can compare shared wording only.
A short handoff can retain just the warning. Ask why to see the details.

When every quotation in a batch is short, the model chooses from the supplied
references. The reviewer checks that each reference belongs to the claim and expands
it to the full paired quotation. Batches with longer passages also allow excerpts.
The reviewer leaves a claim unassessed when its cited words repeat or appear to omit a
qualification such as “at most”. Read the full source, especially for ambiguous language.
If the model suggests support using new wording, the review highlights up to four
words from the claim that are absent from its cited passage. These can be valid
paraphrases. Ask whether the passage could still be true if the claim were false.
For example, a notice that customers received a new schedule leaves their opinion
of it unknown. A wording check flags some added reactions, rankings and consequences, even without
a model. When a model suggests support despite this gap, the review marks the claim
unresolved and shows decisions to revisit. Ask what establishes the reaction or what
alternatives were compared. These English cues can miss a paraphrase or flag a valid one.
Use these judgments to guide a manual check. A reviewer can endorse a conclusion
that the cited passage does not support. Check the original before relying on it.
No verdict, conflict or inferred lesson changes knowledge automatically.

Local review allows four calls per request, each with up to four claims and 12,000 characters
of JSON input data. A single oversized pair is skipped with a warning. The reviewer keeps
quotations intact and can use spare calls to retry claims omitted from an otherwise valid
response. It can also review a claim separately if a batch judgment contradicts the
arithmetic for a whole count. An unresolved contradiction leaves the claim unassessed.
Narrow the topic or select shorter passages if claims remain unassessed.

**Review before saving.** Ask “Wrap up and show me what to keep.” Check the tool's original
preview for the exact wording, audience and warnings. Small models sometimes omit lines
or describe proposals as saved. If anything is missing, ask to see the original preview
before approving. The local text interface shows it directly. A save requires a write receipt.

**Practice.** Tell the assistant what happened, even before you have a procedure to test.
“For calibration, I tried checking a reference gauge. It worked. Drift fell to 0.5%. Only indoors.”
Give the topic, what you tried, “It worked.” or “It failed.” and an observation on one line.
Review the result and its limits before saving. It stays private until you share it separately.
An earlier success can help draft a procedure. It cannot count as a planned trial.
A failure can withdraw advice based on an earlier draft.

Ask **“Which tasks had mixed results?”** or narrow it to a topic with
**“Which tasks had mixed results for calibration?”** You can ask before a
procedure exists. Review one recent pass and failure side by side with their
dates, observations and counts. If several reports share the latest date,
the assistant shows one of them. Missing conditions or criteria stay unknown.

A match requires the same named topic and task wording after normalizing
capitalization, punctuation at the end and recognized counts. Different
wording can describe the same task. Matching wording can hide differences.
The assistant points out one mixed example when you plan, consider reusing
or adopt a procedure. Check the full list before drawing conclusions.

Ask what you learned. After two distinct successful decisions or experiences on the
same topic, review the examples and failures. Try “Test the calibration procedure on a spare probe.
Success means catching drift. Constraints: Indoor testing only.” Name the draft topic, a new task
and what counts as success on one line. Constraints are optional. Ask the assistant to check the
original sources and confirm the task really is different. Review the plan before starting.

When earlier examples, failures or successful trials have linked evidence, the
connected preview tells you a local check is required. The assistant checks the links
during local preview and again when you approve, including after deferral.
Changed, missing, disputed or unchecked support holds back the linked trial.
Ask “Can I reuse the calibration procedure for a spare probe?” to see which
examples need attention. You can review unrelated notes separately.
The preview pairs earlier examples, failed attempts and successful trials with their recorded
limits and success criteria. It asks about differences between simple indoor and outdoor limits.
These prompts help you judge whether a step applies. They cannot establish that it will work.

For example, ask “Can I reuse the matching procedure on a spreadsheet with 1,500 rows?”
The comparison shows which earlier tasks succeeded or failed, their recorded limits
and what happened. A task with 1,500 rows falls outside “Up to 100 rows”. If an
earlier attempt failed at that scale, ask what would prevent the same failure.
The trial preview also checks the proposed task against its own stated limit.

If the same task is already in your visible work, the assistant distinguishes an open
plan, a proposal awaiting review and an earlier attempt. A trial closed without
a rating keeps its original observation. If you later learn the result, say
**“We now know the sampling trial on a spare probe failed. Drift exceeded limits.”**
Check the original conditions and review the change before approving it.

A repeated task cannot establish that the procedure works on a new task.
For example, “Review four files” and “Review 4 files” count as the same work.
The assistant compares the limits of matching plans and unrated attempts separately
from the evidence for adopting the procedure. Readers only see work shared
with them. A local approval can catch a duplicate that a reader could not see.

Simple whole-number limits include “Under 10 pages”, “At least 2 reviewers” and
“Between 5 and 8 files”. You can combine limits with “and”. For example, ask
“Can I reuse the matching procedure on 4 files and 120 rows per file outdoors?”
Against “Indoor use only and up to 5 files and under 100 rows per file”, the file
count fits, the rows per file exceed the limit and the setting conflicts.

“Can I reuse the matching procedure on four files with 120 rows per file?” also works.
You can say “four files with one hundred and twenty rows each”. The assistant
recognizes English whole numbers through 999 and keeps the original wording in
your review. Changing a number from words to digits alone cannot establish that
you tested the procedure on a different task.

If a trial failed on “under 101 rows per file”, asking about “at most 100
rows per file” brings back that failure. Both descriptions allow zero through
100 rows in each file. The assistant keeps the original task in the approval preview.
A different limit or a total across files needs separate review. A change
in wording alone provides no evidence that a procedure works elsewhere.

The comparison keeps totals separate from rates. It compares “per file” only
with “per file”. Overlapping ranges, missing counts and repeated task counts for
the same unit need clarification. Read the full limit when it includes alternatives
or exceptions. If an assistant cannot see the full draft, review the proposed
trial locally before saving it privately.

Approval records a planned experience linked to the draft. Ask “Which trials are still open?”
or check your daily briefing to revisit the task and success criterion.
A handoff can find an open trial from a distinctive word in its success
criterion or conditions. It keeps the plan, limits and evidence warning
together. If they do not fit, ask for a longer handoff.

The assistant rechecks linked sources from the draft’s examples and exceptions.
For example, if a past decision relied on a claim about a control sample,
a change to that claim’s source can flag the trial and later reuse.
Ask “Can I reuse the sampling procedure for another site?” and review any flagged steps.
If the original draft becomes unavailable or a source changes, review the
support before continuing. You can still report an outcome. A warning alone
does not tell you whether the trial succeeded.

If the work is finished but readings are pending, say “The calibration trial on a spare probe
closed without a rating. The final readings are pending.” Ask “Which trials still need
outcomes?” to see open plans and unrated trials separately. When the evidence arrives,
say “We now know the calibration trial on a spare probe passed. We caught the drift.”
Review the earlier observation and the proposed result before approving. The original
plan receives one rating on the approval date. Local trial history keeps the earlier
note private even if you later share the rated result. A late failure can withdraw
related advice. Check the affected procedures in the preview.

Try “The calibration trial on a spare probe failed. We missed the drift.” Use the task as
recorded, say “passed” or “failed” and include one sentence about what you observed. Check the
comparison before closing the trial. Leave the outcome unselected to keep the trial open.
Approval makes the result private, even when the plan was shared. A failure can immediately
withdraw earlier advice. Other selected notes still go to the audience shown in the preview.
For an outcome-only review, the assistant passes `review_audience` back to the writer to verify
access. The empty `share` list describes who receives the outcome.

Ask “How did the calibration trials go?” to compare observations with original criteria and
constraints. The report counts all visible completed trials and lists the latest 20.
Share an outcome separately if another client should see it. Ratings reflect what was reported.

Ask “How has the calibration procedure held up since adoption?” to separate the trial used
for approval from later tests of that same draft. The report uses the order of recorded
changes, even on the same day. It counts open plans and unrated results separately and
flags outcomes reported after withdrawal. You can review withdrawn versions locally.
Connected readers see only current approvals and trials they can access. Missing history
can leave a test out. The report covers up to five approvals with ten plans each, showing
failures first and counting omitted plans in the totals for each displayed approval.

A successful test alone cannot establish that advice works in a different setting.
Unlinked successes cannot qualify. The operator can supply
the generated `draft_id` and `trial_id` in the proposal details for a procedure. Approval rechecks the
record IDs. The resulting note is advisory and never executes or installs code.
When you resume, the handoff keeps approved procedure steps together with the recorded
conditions of their supporting examples and chosen trial. A short handoff that cannot fit
the whole procedure marks it as missing. Ask about the procedure directly for details.

Ask “How should I test this procedure?” to see the earlier actions, observed outcomes and exceptions.
Choose a different task and define success before starting. “Which procedures need review?” shows
withdrawn procedures and evidence warnings. A new failure on the same topic can invalidate the
draft even when the tasks differ. Review whether the failure applies before generalizing.

For example, say “We now know the calibration decision failed. Drift escaped detection.”
Before you approve, the preview shows which visible procedures all readers would lose,
including the steps, successful trial and recorded limits. A client can only describe
procedures it can access. Review locally for a wider view. A late success leaves the
original examples in place even if you opened that decision first.

Ask “Can I reuse the calibration procedure for an outdoor sensor?” using the topic of your own
procedure. Your assistant can compare the new task with earlier attempts, exceptions, trial
conditions and observed results. It flags sources that need checking beside
the affected example, exception or trial, even while the procedure is a draft.
If the source is missing, changed or unchecked, verify it locally before trying
the steps. A successful trial still needs separate approval. Handoffs and reminders
keep evidence warnings with the affected procedure or lesson.

A successful indoor trial
leaves outdoor performance open. For simple limits like “Indoor testing only”, the preview
quotes matching or conflicting setting words and asks about missing context. An outdoor sensor
could still be tested indoors. Confirm the actual setting and decide how to measure success.
Changing capitalization, spacing or final sentence punctuation alone cannot establish a new trial.
Rephrasing the same task may still slip through, so check the underlying work.

If an example, exception or trial becomes unavailable, the assistant withholds the generated
procedure from affected readers. Sharing a procedure requires separate grants on its supporting
records. After a withdrawal, test the current draft again and separately approve a replacement.
After a successful trial, tell your local assistant “Adopt the calibration procedure.”
This opens a review. Check the steps, observations, failures, limits and cited sources.
If several trials succeeded, quote the one you mean, for example “Adopt the calibration
procedure using the trial ‘a second probe’.” Approval saves the procedure privately and
replaces a single withdrawn version on that topic. Sharing is a separate decision.
Read-only clients can compare visible trials and direct you to local review. Their view
may omit a private failure that changes which trial qualifies.

**Daily briefing.** Ask “What needs my attention?” for up to five priorities and
the reason each one surfaced. Changed sources, decisions with conflicting evidence
and procedures needing another review come first. Dated commitments take precedence
over routine checks. A connected client marks evidence it cannot inspect as unchecked.
The briefing counts ready recall cards without displaying answers.
If more priorities remain, the briefing tells you how many urgent evidence or
procedure warnings are still ahead. Ask “Show my briefing page 2” to continue,
or “Show my briefing page 2 in full” to read long conditions on that page.
Each request checks current access and priorities again. Start on page one
after a change to avoid skipping newly urgent work.

Say **“Remind me to send the report in two weeks.”** If the action is new,
the assistant proposes a dated commitment. If one visible commitment matches,
it proposes postponing that task. Check which change is proposed before approving.
Reminders surface during work from the approved UTC date. There is no background alarm.
If a matching commitment is private, pending or postponed, review it locally
before trying to create another copy.

For existing commitments, say “Mark call the lab done” or “Postpone send the report
until March 15, 2030.” Check the wording, date and who will
see the change before approving it. If two commitments sound alike, quote
the exact one. A completion stays private and removes the task for everyone.
Postponing keeps the same readers and brings the task back on the new UTC date.

Ask “Show my full briefing” for the remaining items and longer instructions.
“What’s due?” focuses on dated work and available recall. “Which decisions need
another look?” shows flagged decisions and any comparisons behind them.

**Planning ahead.** Ask “What’s coming up?” for visible commitments and decision
reviews over the next seven UTC days, starting tomorrow. Try “What’s due tomorrow?”
or “What’s due in the next 14 days?” for a different window. Each page shows up
to five entries in date order with conditions and available decision warnings.
Ask “Show my upcoming commitments” for future commitments without a date limit.

Postponed commitments stay out of these lists until their return date.
Ask **“Show my postponed commitments”** locally to inspect their dates early.
This private view leaves the schedule unchanged. Connected readers cannot open it.
Each page reflects the current schedule and permissions.

**Reminder feedback.** A useful rating raises priority among similarly due suggestions. Marking a
reminder irrelevant mutes its suggestion without deleting the note or hiding a commitment in the
briefing. Resetting clears the preference and topic for that audience. Historical ratings remain until
you forget the item. The monthly report covers currently visible active items, so counts can change
when an item is completed, deferred or unshared. The useful fraction counts useful ratings divided by
useful plus irrelevant ratings. The on-time fraction uses only early, on-time and late
reports. Misses count separately. Earlier versions counted “I needed that reminder earlier”
as a miss. Historical reports keep their original labels. Each approved rating counts once,
even on the same day. Silence contributes no rating.

**Recurring mistakes.** Say “I made the same mistake again.” Select the relevant lesson,
correction or procedure and confirm who can see the report. For 30 days starting on
the report's UTC date, the assistant can flag it in a briefing and when you work on
a related topic. Ask “Which mistakes should I watch for?” to include older reports.
The warning uses your latest visible report. It can differ between readers.

If you caught the mistake next time, say “That helped me avoid the same mistake.”
Review and approve the result to clear the warning for those readers. You can also
mute a suggestion or reset reminder feedback without changing the progress record.
These reports describe your experience. They do not establish that a procedure is effective.

**Learning from past decisions.** Ask “What did we learn from our decisions about
sampling?” You can also ask “Which decisions worked out?” or “Which decisions
failed?” A forecast is optional. The review counts open decisions and unrated
outcomes separately and shows the latest 20 matching rated results.

For example, if a filter reduced drift and a replacement probe made it worse,
the review can show both observations with the recorded conditions. It pairs
the latest success and failure shown for the same topic and success criterion.
It can bring back up to three earlier counterexamples beyond the latest 20.
The topic and criterion must match. For simple numeric limits, “latency below
1.5 seconds” and “latency under 1,500 ms” match. The criterion “latency at most
1.5 seconds” allows exactly 1.5 seconds, so it represents a different target. Check what
else changed before drawing a conclusion.

This comparison keeps the words before the limit unchanged and recognizes
common time and metric units and percentages. Spell out metres or minutes
because “m” is ambiguous. Other criteria require the same wording and
capitalization. Missing topics and criteria prevent pairing.
The review uses the outcomes visible to you and saves nothing.

**Checking an outcome.** Suppose the goal was “delay under 1.5 minutes”.
If you say “Our delivery decision worked. Delay was 90 seconds.” the preview
flags that 90 seconds equals the boundary. It asks you to check rounding,
conditions and the rating. If you meant a different result, give it before
approving and review the new preview. You can leave the decision open.

Ask “Which decision outcomes need checking?” to find these discrepancies in
visible rated decisions. The check compares one explicit value with a named
limit using the same measure and compatible units. It skips ranges, ambiguous
units and observations it cannot interpret. Missing warnings cannot establish
accuracy. Approval keeps your reported rating. Forecast scores and procedure
history use that rating even when the check raises a question.

You can also name an event and a count. For example, “Success means no
ignored files are deleted.” If you later say “Our publishing decision worked.
One ignored file was deleted,” the assistant asks you to check the rating. A report
about tracked files cannot establish what happened to ignored files.
For checks and tests, try “At least twenty tests pass” and “19 tests passed.”
Use one complete statement for each. The comparison skips uncertain counts
and extra conditions it cannot interpret.

A pass that conflicts with its measurement cannot supply a procedure step or
qualify a trial for adoption. A reported failure stays visible as an exception.
The assistant withholds earlier procedures that depend on a disputed pass.
Reading does not edit your records. The next operation that rechecks approvals,
such as sharing or completing a result, can withdraw unsupported approvals
and clear their reader grants. Ask “What needs my attention?” for the
measurement and limit. Check the original before making a correction.
If the evidence is inconclusive, leave the report as it is.

**Finding a saved result.** Ask your local assistant “Find outcomes about the
relay.” Use words you remember, a measurement or a date. You’ll see up to five
rated decisions or trials in this project at a time. Ask for the next page
or say “Show the history for outcome 2.” An earlier report can match even
when the current observation has changed. To revise the current report, say
“Correct outcome 2 to failed. Latency was 2.1 seconds.” Your assistant keeps
track of the choice. If the register changes, search again before approving.

For earlier work recorded separately from decisions and planned trials,
say “Find experience outcomes about sampling.” The same numbered review
and correction steps apply. For instance, if the original reading confirms
1.9% rounded to 2%, say “Correct outcome 1 to passed. Drift was 1.9%.”
A corrected report can support a draft. Approval and sharing remain separate.

If you remember the idea, try “Find outcomes about a power outage or blackout.”
You can give alternatives offline. For “Find outcomes similar to a power outage,”
an optional local reasoning model suggests other wording from the search phrase
alone. Reports stay in the local search process. Direct matches come first.
Check results labeled “Related wording” against the observation. A related
phrase can change the meaning. Suggested terms may match one regular word
ending alongside another exact word. A report’s date, rating and observation
must still match the same version. With no usable model, search uses your
original words and tells you when it falls back.

**“Find decisions related to a power outage.”** Search visible active and completed
decisions by action, topic, conditions, success criterion or reported outcome.
With local reasoning enabled, only the search phrase goes to the model for
alternative wording. The search shows direct matches first, then suggested
wording, then close word forms such as “saved money” for “save money”.
A close form needs another exact content word. These are leads to check.
They do not change your records or contribute a new accuracy score.

To use your own wording offline, say **“Find decisions related to a power outage
or blackout.”** For the next five matches, ask **“Next page.”** Assistants that
carry the previous search details forward reuse the same wording without another
model call. If a matching decision changes or access to it changes, search again.
The readable MCP server keeps up to eight recent page references in memory
for the current connection. These contain the search wording and verification
data. The server saves no search history to disk. After reconnecting, start
a fresh search. If your assistant only sees plain text, repeat the question
with “page 2” and use explicit alternatives for repeatable wording.
A fresh search can suggest different terms. Ordinary decision lookups do not
request suggestions.

After a decision search, ask **“What evidence supports decision 2?”** or
**“What could prove decision 2 wrong?”** The assistant can check the decision
you saw even if other results have moved. It checks the currently visible
evidence, including possible conflicts. Comparisons give each statement's
record type and any conditions supplied with it. A claim can serve as a
premise for a decision while remaining a claim. If the decision or its sharing changes,
search again before choosing. This works for completed decisions too.

Your assistant carries the selection between turns. If it only receives plain
text, name the decision instead. Numbers refer to the displayed search or briefing.
They cannot be used to report an outcome. These questions never update the decision.

For integrations, retain the matching `decision_choices` entry and pass its
`selection` with the full question to `second_brain_work`. Keep the reference
hidden from the user. When readable responses are enabled, present the returned
evidence text directly. A model summarizing raw links can mistake a claim
used as a premise for an assumption record.

**Correcting a saved result by name.** Ask your local assistant “Show the outcome history
for ‘use a filter’.” To make a change, say “Correct the outcome for ‘use a filter’
from passed to failed. Drift doubled.” Use the exact action or trial task and
one observation. You can correct just the observation by keeping the same
rating on both sides. If actions repeat, qualify the request with a topic or
current report date, as in “Correct the trial outcome for ‘a spare probe’ in
‘sampling’ on 2026-01-31 from failed to passed. Drift fell to 1%.”

Review both versions, any affected procedures and who will lose access.
Approval counts the revised result once, dated on the approval day in UTC.
The original forecast stays in its original month. Previous reports stay in
private local history. The corrected result requires fresh sharing. A procedure
that loses support is withdrawn, including when its approval trial is corrected.
Connected clients direct you to the local review. Keep sensitive corrections
in the local conversation. Forgetting the item removes its versions from the
current register. Backups, earlier messages and exported copies may still exist.

**Before committing to another choice.** Say “For sampling, we decided to try a new
mesh. Success means reducing drift.” You can also write the details on adjacent
lines in one message.

> For sampling, we agreed to use a filter.\
> We’ll know it worked if drift stays below 1.5%.\
> Conditions: Indoor tests only.\
> Check back on 2030-03-10.

You can also say “For sampling, we agreed to use a filter. Only if the gauge
passes inspection. Success means less drift.” Keep the condition immediately
before or after the success criterion. “Unless the line closes” and “Except on
weekends” also work. When several limits apply, describe how they fit together
in one sentence so the assistant can keep your meaning.

Give one action and one success criterion. You can leave out the topic.
For example, “We agreed to use a filter. Only if the gauge passes inspection.
Success means less drift.” Report the result by naming the action, such as
“Our decision to use a filter worked. Drift fell.” If multiple decisions match,
the assistant asks which one you mean. Add “For sampling,” when making the
decision if you want to compare earlier results on that topic.

The conditions and review date are optional. A blank line, excluded material or a new speaker
breaks the connection. Check the preview before approving. The criterion
and conditions travel with the decision when you resume and report the
result. A scheduled review works without a probability. The decision stays
out of forecast accuracy scores unless you supplied one.

If an assistant changes line breaks, ask it to preview the original message
again. Approval checks the exact text. For client developers, the work tool
accepts either the complete request in `query` or the first line in `query`
and the remaining lines in `continuation_lines`. It joins these with a single
line feed between entries and counts them toward the 4,096-character limit.

Use a conversation or session wrap-up for these decisions. The simple transcript
importer skips them because it cannot preserve a separate success criterion.

With or without a probability, the preview can show the latest visible failure
and success for the same topic and criterion. It includes reported conditions
and counts omitted matches. When space permits, it shows one earlier report
for a different limit on the same named measure separately. That report keeps
its original rating. A batch shows up to six examples. Check what has
changed before relying on a past result. These examples stay out of the saved
decision and checkpoint. If access to an example changes, review a fresh preview.

**Decision forecasts.** Try “For sampling, we decided to use a filter. I give it an 80% chance
of reducing drift.” Give the probability and criterion together in one sentence.
Review the forecast before saving it. Later, say “Our sampling decision failed. Drift doubled.”
For a success, say the decision worked and describe the result. If two decisions share
a topic, the assistant asks which one you mean. Try “Our sampling decision to use a
filter failed. Drift reached 1.5%.” You can also quote the saved action, as in
“Our sampling decision ‘use a filter’ failed. Drift doubled.” Copy its exact wording,
including capitalization, units and punctuation. A unique action can identify a
decision without a topic. Check the forecast and observation together before closing it.
The outcome starts private. Share it separately for another client to include it in a review.

If the work is finished but the result is unknown, say “Our sampling decision closed
without a rating. The final readings are pending.” Check the preview before approving.
This takes the decision off the open list and leaves it out of accuracy scores.

When the readings arrive, say “We now know our sampling decision to use a filter
failed. Drift doubled.” The preview shows the earlier observation and the original
criterion. Approval scores the same decision once. Its forecast stays in the month
you made it. Its result enters historical comparisons only after the day you reported
it. The earlier note stays in local decision history. Sharing the new result requires
a separate step. A later rating cannot replace an existing pass or fail.

To revisit a decision or forecast, add **“Check back in two weeks.”** You can also
say “Review this tomorrow”, “Remind me in 10 days” or “Check back on April 21, 2030.”
The preview shows the exact date. Relative dates count from the UTC day of review.
“In a month” and “in two months” use the same day of the target calendar month
for both commitments and decision reviews. If that day is missing, give an exact
date instead. For example, on January 31 choose a February date explicitly.
If the day changes before approval, review the new date first. For older notes,
give the intended date including the year. Dates like 2030-04-21 still work.
From the approved UTC date, the assistant can ask what happened when you resume
or work on the topic. It sends no background alerts. The decision remains available
as context before the review date.

For example, **“Investigate drift”** can bring back a filter decision because its
success criterion mentions drift. **“Plan indoor repairs”** can match its indoor
conditions. These matches use shared words and may miss paraphrases. Among the
five reminders, due decisions with possible conflicts or changed, missing or
disputed evidence come first. The prompt keeps the warning even when there is
too little room for the decision in the handoff. An unchecked source alone
doesn't raise priority.

**“Which outcomes are still missing?”** brings together decisions and planned
trials, including those closed without a rating. You’ll see five at a time,
starting with due reviews, then unrated work, unscheduled work and upcoming
reviews. Ask for the next page or narrow the list with “Which decisions are
due for sampling?” or “Which decisions are unrated?” A decision can appear
here even if you never assigned a probability.

When you know what happened, say “Decision 2 worked. Drift fell to 1%.”
or “Trial 3 failed. The seal leaked.” Check the action, original criterion,
conditions and observation before approving. Leave unknowns alone. If the
assistant has lost your selection or the record changed, ask for a fresh
list. You can also name the action directly. The result stays private until
you choose to share it. A connected assistant can see the words you send it,
so report sensitive observations locally.

Ask “Which forecasts still need outcomes?” to see up to 20 open forecasts, including
upcoming and unscheduled ones. “Which forecasts are due for sampling?” limits this to
scheduled reviews whose date has arrived. Muting a reminder leaves the decision in
explicit reviews. Deferring the decision hides it until the new date. Leave it open
if you do not know the outcome yet.

If your estimate changes before you know the result, say “Revise my forecast for
‘use a filter’ from 80% to 60%.” The local assistant checks the current percentage
and keeps the action, success criterion, conditions and review date. To see the
evidence first, say “Revisit my forecast for ‘use a filter’.” If a linked premise
changed, add “based on the reviewed premises” after reviewing it. Approval retires
the previous version for all readers and starts the replacement private.

Ask “How accurate were my forecasts for sampling?” or “Am I overconfident?” The review shows
how many decisions have rated results, compares predicted and reported success by probability
band and lists up to five large misses. Look at the sample size and which decisions you reported.
Opposite mistakes can cancel in the average. A few observations cannot establish a lasting bias.

Each outcome counts once, using the latest probability and its recording date.
For revisions with a complete visible history of the same prediction, the review
also compares average squared error before and after revision. A lower error can
reflect information that became available later. It cannot establish better judgment.

Ask “Are my forecasts getting better for sampling?” to compare the last two months with
rated forecasts among the last 12 months with entries. The review groups forecasts by
when you recorded them, even if the results came much later. Lower average squared error
(Brier score) means more accurate probabilities. For example, an 80% forecast scores
0.04 on success and 0.64 on failure.

When a reported result conflicts with a recorded measurement, the same question
also shows how the comparison looks with flagged ratings set aside. The assistant
keeps the two months fixed and shows the remaining sample sizes and scores.
If either month loses all its ratings, the comparison becomes unknown.
Ask “Which decision outcomes need checking?” to review the observations.
The check leaves your ratings, reported trend and historical benchmark unchanged.
Unflagged results can still contain errors.

For incomplete months, the report shows the best and worst possible scores if all missing
results were rated. It flags comparisons that could reverse. It also compares the same
forecasts against a simple alternative, the visible success rate of decisions on that topic
closed before each forecast day. This includes earlier decisions without probabilities.
Same-day results are excluded because their order is unknown. Changes to access, reporting
or task difficulty can change the result.

Follow up with **“Which unresolved forecasts could change this picture for sampling?”**
The assistant checks each outstanding result on its own. It shows up to five decisions,
their original criteria and the range of possible monthly scores. A result might
reverse the trend, create or break a tie, or make a newer month eligible for comparison.
Ask **“How many missing results could reverse my forecast trend for sampling?”**
The assistant checks combinations too. It gives the smallest number that could
change the direction and shows a hypothetical score for each month. A reversal
can be possible while some results are missing and impossible once all are rated.
The calculation holds the two rated months fixed and compares scores rounded to
four decimal places. Rating a newer month can change the comparison.
Check all observable outcomes against the original criteria and leave unknowns open.

**Progress.** Results include the number of observations. The comparison uses the first and last
observed months for each item with at least two months of data. An easier or harder mix of new cards
can change the overall rate without changing performance on previously reviewed cards. A lower median
time to resume counts as improvement. Decision forecasts use the mean squared error of the recorded
probability against the outcome. Lower is better. Decisions without a forecast still count as outcomes.

You can say “It took me ten minutes to resume and I had to repeat myself.”
The assistant previews both observations together. Confirm the checkpoint, both observations
and who may see them before saving. You can still report either one separately.

After “I had to repeat myself,” the next “Pick up where we left off” can include
one extra passage from a visible project note. The assistant looks for at least two shared
terms on one checkpoint line, skips ties and shows the source so you can check
the match. This applies for 30 days while that checkpoint is the latest visible one.
“I resumed without repeating myself” clears the suggestion for readers you approve.
A request with a specific focus keeps using that focus.

Say “That extra passage helped” or “That extra passage didn’t help” after seeing a
suggestion. Check the passage and readers in the preview. An approved negative
rating hides that version for this checkpoint, and a positive rating allows it
again. An edited note can qualify again. Ask “Are the extra passages helpful?”
to see how many suggestions you rated helpful and how many checkpoints they cover.
The assistant counts your latest visible rating per suggestion and leaves unrated ones unknown.

Ask “Am I getting faster at resuming work?” or “Does repeating myself slow me down?”
The assistant compares your two most recent months with time estimates, including how the same
checkpoints changed. It also pairs voluntary time and repetition reports by checkpoint
and UTC day across the visible history. Separate reports can span different sessions.
When both kinds of pairs are present, the assistant checks whether the comparison holds
using only observations given together. To keep a
frequently rated checkpoint from dominating, the assistant compares each checkpoint’s median
time with and without repetition, then takes the median of those differences. These
estimates cannot establish what caused a change.

Ask “Where am I slipping?” or “How am I doing on calibration?” Use the exact topic recorded
with your items. For each measure the assistant compares the two most recent months with data,
which can be several months apart. It compares all observations and then the items present in
both months, giving each repeated item equal weight. If only new items appear, change on the
same items is unknown. An overall rise can hide a decline on familiar work.

“How am I improving?” shows up to three measures. It highlights differences between
the overall result and repeated work, then declines. “Where am I improving?” puts
gains first. Ask “Show my full progress” to see every available measure, or add
“in calibration” to stay on one topic. If recall slipped, the assistant suggests
a quiz only when a declining card is due and its prerequisites are met.

Ask “Which improvements lasted?” or “Have my gains lasted in calibration?” to check
the three calendar months ending with the latest visible recall attempt or personal
reflection in scope. A card that went from 40% to 80% to 60% retained some improvement.
A return to 40% counts as a lost gain. For time to resume, a lower median is better.
The report separates gains without follow-up from those checked again. It shows dates
because observations can be old or cover only part of a month.

Ask “Which gains lasted this month?” to end the comparison in the current UTC month,
even when you have recorded nothing this month. The range shows how many gains could
have lasted if every missing result went poorly or every one went well.

For a longer review, ask “Which improvements lasted over the last six months?”
or “Which gains slipped back in calibration over the past year?”
Choose three to twelve calendar months including this month
through today in UTC. The review compares the same item in months one and two,
then checks every later month against month one. A return to baseline or worse
counts as a setback. A later recovery is shown separately. If a month is missing
and no setback was observed, the result stays unknown. The review shows up to
five examples with monthly scores and sample sizes, starting with setbacks.

Ask “Which improvements still need follow-up in calibration?” to revisit gains from
last month. Leave off the topic for a project-wide check. You’ll see up to five due
questions or optional reflections. Try one before reporting a result. Once you approve
an observation, the prompt clears for readers who can see that observation. A private
result can leave a question open on a connected client.

Follow up with “Quiz me on what I’m forgetting in calibration.” The quiz selects due cards
whose success rate fell between those months. It respects prerequisites and keeps answers
out of the prompts. A single missed answer can change a rate, so check how much evidence
there is before changing your study routine.

Personal observations stay separate from recorded task results. Each active item contributes at most
one visible observation per measure per UTC day, using the latest response. Visibility changes can
change earlier totals. An empty measure means there are no available observations. Treat these as
prompts for reflection. They cannot establish what caused a change.

**Evaluation.** The optional `assist evaluate --file cases.json --record --confirm` stores dated
aggregate results locally in `rules/assistant-evaluations.json`. No questions, answers or transcripts
are saved in that file. Only identical task definitions within a project are compared, allowing human
rating values to change between observations. Reports include differences from the first and previous
run. A failed run also records its scores when explicitly requested. Backups include these scorecards.

Ask locally **“How have you performed on my evaluations?”** to review the
most recently recorded set for the current project. Compare automatic checks
with human ratings, sample counts, document totals and retrieval fallbacks.
The assistant counts each case once when reporting how many passed every supplied
check. It also shows how many cases received both an answer support rating
and a citation validity rating, and how many passed both. For example, if
one answer is supported and another has valid citations, neither may pass
both checks. Cases without both ratings leave that question open. An older
scorecard with separate totals cannot recover the overlap. The history file
keeps only aggregate counts for these comparisons.

Ask locally **“How do I know this is helping?”** to check all sets in this
project. When the suggested check concerns answer quality, the assistant points to
the most recently used set where fewer answers passed either rating or both
together than on its previous run. If none declined, it points to the most
recent set with a failed rating in its latest run. One failed rating is worth
reviewing even if the other rating is missing.

For another set, ask “Show my evaluation results for set 2.” Sets are numbered
by most recent use. A single run has no trend. A change in the recorded cases
or your ratings can affect the results. Connected assistants cannot read this file
through the progress tool.

When the source matters, include `required_from` in a local evaluation case.
For example, an evaluation of a release note could use this case.

```json
[
  {
    "query": "Which templates can I publish?",
    "required_from": {"wiki/notes/releases.md": ["templates/manifest.txt"]}
  }
]
```

Each phrase must occur in one displayed excerpt from the named note. A matching
memory, another note or text omitted for space cannot satisfy this check.
Ask how the assistant performed to see this score separately. A matching phrase alone
cannot establish that the source still supports the intended conclusion.

To check warning accuracy locally, ask your assistant to prepare a private
evaluation case for “Which decisions have conflicting evidence?” Label
the pairs yourself before looking at the assistant’s warnings. For example, compare
“1 in 20 orders failed” with “8% failed” and with “2 of 40 failed” for
the same population and period. The first pair merits review. The second
expresses the same rate.

The assistant can fill in the active record IDs in this example.

```json
[
  {
    "query": "Which decisions have conflicting evidence?",
    "expected_conflicts": [["decision_id", "premise_id", "different_rate_id"]],
    "non_conflicts": [["decision_id", "premise_id", "equivalent_rate_id"]]
  }
]
```

Each entry names one decision and two distinct claims, assumptions or
hypotheses. At least one statement must support the decision. Label a pair
once per decision across the set. Missing support and incomplete reviews
stop scoring. The local summary uses the latest run of each set. Sets can
overlap. The scorecard stores aggregate results and a set fingerprint.
Keep the original cases private.

</details>

<details>
<summary>How to configure projects, privacy and AI clients</summary>

The local assistant defaults to `general`. Set `active_project: water` in the frontmatter of
`now.md` for local use or choose `--project water`. Use lowercase hyphenated project names.
A page in `wiki/projects/water.md` belongs to `water` by default. Add `project: water` in the
frontmatter of related pages. Unassigned notes belong to `general`. Use `aliases: [hydrology]`
and `priority: high` to aid retrieval. Set `sensitivity: restricted` to exclude a page from
assistant retrieval and MCP search. Use `clients: [lab]` to allow a particular MCP client.

Ask “Which kit should I use at North Pier?” A complete multiword title or alias
gets priority over scattered keywords. Quote a short name such as “NP” to match it
as a name. When several visible notes share a name, the assistant asks which one
you meant. Say “I mean the Hydrology note.” The assistant can carry the original
question forward. If titles also coincide, choose from the paths shown.
The assistant checks access again before returning the selected note.

Mark an old wiki page with `status: archived` or `status: superseded` in its frontmatter to
keep it out of current assistant results. Ask “What did the archived notes say about the
retired meter?” to search historical pages within the same project and access limits.
Archiving does not restrict access or retire separate copies and saved decisions.

Set `SECOND_BRAIN_PROJECT` and `SECOND_BRAIN_CLIENT` in the trusted MCP server launch environment,
for example `water` and `lab`. Without these settings the server searches general pages and
exposes no assistant records. Each record also requires explicit `--share lab` for that client.
Use the share action without a client to revoke all record grants. The project comes from the
launcher. Tool arguments cannot change it. MCP checkpoint, distill and wrap tools only preview.
A human or authorized assistant with installer access saves changes through the local CLI.

To preview settings, ask your assistant with local installer access “Connect Codex to this
project” or “Show me the OpenCode connection settings.” The preview checks the installed
server against this checkout. Enable local MCP first. Review the selected project, client
label and absolute paths. Merge the server entry into your trusted Codex TOML or OpenCode
JSON settings. The preview leaves settings and record grants unchanged and disables the
optional model adapters for that launch. Regenerate it if Python or the vault moves.

Both previews include optional agent instructions for short handoffs in ordinary
language. Keep those instructions separate from the server settings. The OpenCode
instructions assume `execute` is available and cover finding tools during startup.
The preview leaves existing agent instructions and permissions alone.

You can name a focus in ordinary language. "Catch me up on calibration" looks for
calibration work. "Pick up where we left off. What should I do next?" resumes the
project without searching for those words. General checkpoints and corrections
can still accompany a focused handoff.

After connecting, ask “Pick up where we left off.” If the initial tool catalog is partial,
have the assistant search for `second_brain_work` after the server connects. New grants use
the label `codex` or `opencode`. Review existing grants for that label before connecting.

If no previous work is visible, the assistant should say the next step is unknown.
If a handoff is too short to include any evidence, ask for a longer handoff. The
assistant can distinguish those cases using `context_status`. Neither is a project task.
If a local model asks you to repeat a task you already shared, check whether the
client actually called the tool. In a local Codex trial the model could use individual
functions but missed the same tools grouped under a namespace.

Scope filters are selection rules for these tools. A client with filesystem or shell access
can still read files. Existing reports, Git, backups, direct Markdown access and the original
local `search` command operate across the vault. References and quotations on an allowed page
are part of that page. Use separate vaults and OS permissions for different trust boundaries.
Check excerpts before sending them to a provider.

</details>

<details>
<summary>Optional automation reference for assistants and advanced users</summary>

The examples below run from the installer checkout. The default target is `./brain`.
PowerShell accepts `.\scripts\Setup-SecondBrain.ps1 -Workflow assist -WorkflowArgs @('resume','--project','water')`.
Use `--json` for integrations and `assist --help` for the complete list of options.

```bash
./run.sh assist evaluate
./run.sh assist resume --project water
./run.sh assist context --project water --query "field measurements" --budget 2500 --output handoff.md
./run.sh assist distill --project water --file selected-session.md
./run.sh assist briefing --project water
```

The following examples write to the selected vault. Review the exact text and get authorization first.

```bash
./run.sh assist checkpoint --project water --text "Goal: validate meters. Next: calibrate probes." --confirm
./run.sh assist propose --project water --kind correction --text "Use SI units" --origin "Lab review" --confirm
./run.sh assist review --project water
./run.sh assist approve --project water --id "$id" --confirm
```

Set `id` to the identifier returned by review. Omitting `--confirm` previews propose and distill.
Distill extracts common statements and labeled lines such as `Correction: use SI units` or `Decision: test daily` from
a selected UTF-8 file up to 1 MiB. Use the AI assistant to draft labels from free-form work.
Proposals stay pending until approved. Checkpoints are immediately active when explicitly saved.
The latest active checkpoint is used for resumption. Export writes a new Markdown file outside
the vault. The budget counts characters, including the heading. Treat truncated excerpts as partial.
For short lookups, the assistant gives a close match room for neighboring instructions
while reserving space for saved work. When two passages match equally well on
multiple terms, it favors one that fits intact. Ask for the original section if
a condition or exception is missing.

| Need | Local assist actions |
| --- | --- |
| Inspect and govern records | `memory`, `review`, `audit`, `activity`, `approve`, `reject`, `correct`, `restore`, `forget`, `share` |
| Explore evidence | `search`, `context`, `connect`, `evidence`, `research` |
| Review and adapt | `progress`, `feedback`, `rate`, `briefing`, `decisions`, `complete`, `dismiss`, `defer`, `learn`, `grade` |

Use `--expires YYYY-MM-DD` for retrieval expiration and `--due YYYY-MM-DD` for reviews.
Correction creates a pending replacement. Approval supersedes the original. Restore sends a dismissed
or rejected item back for review. Forget removes a record from the live register. Audit entries retain
IDs and dates. Git, backups, exported packages and previously sent copies have independent retention.
The versioned local register is `rules/assistant.json`. Standard backups include it. It contains
plaintext, including pending proposals. Review it before sharing or committing your vault.

For an approved reminder change, use `assist rate` with the active item ID in `--id`, a
`--rating` of `useful`, `irrelevant`, `missed`, `topic` or `reset`, and `--confirm`. Include a short
`--cue` for a topic or optionally for a miss. A new topic alone is never scored as a miss. Feedback is local unless explicitly shared with an already authorized client through
`--share`. Review the audience before saving. Reset each affected audience explicitly.

To renew a citation with `assist correct`, specify the revised text and use `--details` with the
reviewed `evidence` reference, even when the path is unchanged. Providing a reference replaces
the old quotation and locator, so include current values if needed. To revise a decision's links,
provide the current claim IDs in `assumptions`. Each correction awaits separate approval.

The `--details` option accepts a JSON object. Common uses include the following.

- Claims use `classification`, `evidence`, `locator` and `position`. Link an assumption or claim by
  its ID in `assumptions`. Research compares `supports` and `opposes` positions on the same `topic`. The evidence operation follows dependencies and checks recorded digests.
  Read the original passage to evaluate the meaning and quality of the evidence.
- Decisions use `expected`, `alternatives`, `constraints` and a numerical `confidence` from zero to one.
  Complete with `--text` for the observed outcome and optionally `--result pass` or `--result fail`.
  Decisions reports the mean squared probability error over scored predictions. Lower is better.
- Cards require `answer` and `evidence`. Add `topic` and an optional prerequisite card ID in
  `prerequisite`. Learn hides answers. Grade after recall with `--result pass` or `--result fail`.
  A correct answer doubles the interval up to 180 days. A miss schedules another attempt tomorrow.
- Search combines FTS5, aliases, direct links, recency and priority. Optional `--vectors file.json`
  accepts a locally generated query vector and document vectors. Each entry in `documents` is keyed
  by vault-relative path and contains `sha256` from assistant search and `vector`, a numeric array.
  The top-level `query` is a numeric array from the same model. Stale document vectors are ignored.

</details>

### Local semantic retrieval

Use ordinary questions in the same assistant. Project search, context, handoffs and labeled evaluation
now follow distinctive vocabulary shared by two notes, even without a direct link. Each indirect hit
names the matching note and at least two shared words. Review these as suggestions.

For optional embeddings, set `SECOND_BRAIN_EMBED_MODEL` in the trusted CLI or MCP launcher environment
to an already installed local Ollama embedding model such as `all-minilm:latest`. Restart the client.
Leave it unset for fully offline search without any model requests. No command downloads a model.
Use a trusted local-only runtime. The client sends your query and up to 4,096 characters of each
eligible title and body to `127.0.0.1:11434/api/embed`. It bypasses HTTP proxies and redirects.
This includes personal information present in those pages. The assistant register and original source
files are excluded. A local service may retain inputs, so check its settings before enabling this option.

MCP rechecks project and client permissions and content hashes on each search. It keeps current page
vectors in process memory and discards obsolete entries on the next vector request. Restart after
changing a model in place. Missing services and malformed responses produce a warning and use the
non-model ranking. Labeled evaluations list affected cases in `fallback_cases`. Explicit `--vectors`
inputs take precedence. An embedding match measures similarity. Check the original before citing it.

## Installation lifecycle

```mermaid
flowchart TD
    A[Bash, PowerShell or Python] --> B[setup_vault.py]
    B --> C[Compare templates, manifest and current files]
    C --> D[Validate clients, Git hooks and proposed baseline]
    D --> E{Preview?}
    E -->|Yes| F[Report actions and stop]
    E -->|No| G[Apply journaled file changes]
    G --> H[Verify installed hooks and append audit event]
    H --> I[Commit optional initial baseline]
```

The planner reads `templates/` and uses `scripts/lifecycle.py` to classify each file. Setup locks the vault before planning. The rollback journal covers file replacement. Verification and Git commits happen afterward. See [recovery](#interrupted-installations) for the failure boundaries.

## Command reference

Bash defaults to `setup`. Use `./run.sh help` for syntax. All commands accept `--target DIR` or `--target=DIR`. The wrappers default to `./brain` relative to the working directory. Direct `setup_vault.py` calls require an explicit target. Prefix paths starting with a dash with `./`.

| Bash command | Python under `scripts/` | PowerShell switch | Effect |
| --- | --- | --- | --- |
| `plan` | `setup_vault.py --plan` | `-Plan` | Preview changes without writing vault files |
| `setup` | `setup_vault.py` | Default | Apply, verify and optionally commit |
| `bootstrap` | `bootstrap_vault.py` | Use Python | Materialize files and optionally initialize Git |
| `hooks` | `install_git_hooks.py` | Use Python | Install the Git pre-commit hook |
| `mcp` | `enable_local_search_mcp.py` | Use Python | Enable local search in an existing vault |
| `health` | `vault_tools.py health` | `-Health` | Check installation, sources, provenance and graph together |
| `doctor` | `doctor.py` | `-Doctor` | Inspect installation and page metadata |
| `verify` | `verify_guardrails.py` | `-Verify` | Exercise installed hooks and append a test audit record |
| `lint` | `vault_tools.py lint` | `-Lint` | Check links, metadata and source integrity |
| `sources status` | `vault_tools.py sources status` | `-Sources status` | Inventory sources and compare with the ledger |
| `sources impact` | `vault_tools.py sources impact` | `-Sources impact` | List wiki pages citing changed or missing originals |
| `backup --output PATH` | `vault_tools.py backup --output PATH` | `-Backup PATH` | Save a verified content snapshot |
| `backup --verify ZIP` | `vault_tools.py backup --verify ZIP` | `-VerifyBackup ZIP` | Validate a snapshot without restoring |
| `restore --from ZIP` | `vault_tools.py restore --from ZIP` | `-Restore ZIP` | Restore to an explicit new vault path |

| Bash and Python | PowerShell | Scope and meaning |
| --- | --- | --- |
| `--target` | `-VaultPath` | Vault directory |
| `--model` | `-Model` | Set the Gemini model during plan, setup or bootstrap |
| `--gcp-project` | `-GcpProject` | Include an optional Vertex endpoint in new local preferences |
| `--gcp-location` | `-GcpLocation` | Region with a project, defaults to `us-east4` |
| `--enable-mcp` | `-EnableLocalMcp` | Enable search during plan, setup or bootstrap |
| `--force` | `-Force` | Refresh customized managed files during plan, setup or bootstrap |
| `--no-git` | `-NoGit` | Skip Git initialization, hooks and baseline during plan, setup or bootstrap |
| `--no-commit` | `-NoCommit` | Plan or apply setup with Git hooks but skip the initial commit |
| `--recover-baseline` | `-RecoverBaseline` | Include eligible unchanged generated files in a missing first commit |
| `--json` | `-Json` | Machine-readable plan, doctor, verify, health, lint, sources, backup or restore report |

Choose at most one of the three Git options. Vertex flags apply to plan, setup and bootstrap. They write a preference only when creating `AGENTS.local.md`. Existing local preferences are preserved. The installer does not authenticate to a cloud service.

Bash and Python return `0` for success, `1` for operational failures or failed checks, and `2` for invalid arguments. PowerShell returns `2` for explicit usage checks. Native parameter binding and startup failures can return `1`. For Bash wrapper messages, `--no-color` overrides `FORCE_COLOR=1`, which overrides `NO_COLOR` and `TERM=dumb`. Otherwise each stream uses color only on a terminal.

When launched through uv, generated commands use `uv run --no-project --python 3.14 python`. Keep that launcher on PATH in your editor and Git environment.

## Vault layout

| Path | Purpose |
| --- | --- |
| `raw/` | Original sources supplied by the user. The pre-tool guard checks supported write calls here. |
| `inbox/` | Captures awaiting review, typically `YYYY-MM-DD-slug.md` |
| `wiki/notes/` | Single-topic notes with `[[raw/...]]` provenance links |
| `wiki/projects/` | Active projects linked to `now.md` |
| `wiki/people/` | People and organizations subject to `rules/people.md` |

## Workspace skills

`AGENTS.md` defines the vault conventions and approval rules. Gemini, Claude, Copilot,
Cursor and Windsurf instruction files refer to it. The assistant reads the relevant
section of `.agents/workflows.md` for detailed conversational guidance.
Use the skill names below or point the client to the corresponding `.agents/skills/<name>/SKILL.md`.

- `ingest` — Hash/sanitize a `raw/` source and compile cited atomic notes in `wiki/`.
- `capture` — Stage fleeting thoughts or snippets into `inbox/YYYY-MM-DD-slug.md`.
- `ask` — Answer questions across `wiki/` with strict provenance and opt-in compounding write-back.
- `decide` — Append numbered Architectural/Operational Decision Records (`ADR-XXX`) to `wiki/decisions.md`.
- `lint` — Audit `AGENTS.md`, adapters, skills, YAML frontmatter, provenance, broken links, and orphans.
- `contradict` — Red-team a note or claim against `wiki/` to surface `> [!warning] Conflicting Evidence`.
- `weekly-review` — Synthesize the last 7 days of `wiki/log.md` and unprocessed `inbox/` captures.
- `brief` — Compile a read-only executive memo, literature review, or SOP from linked `wiki/` nodes.

## Explain a local search result

Enable local search with `./run.sh mcp --target ./brain` after setup. Restart the MCP client after upgrading. In your client, call `wiki_bm25_search` with these arguments to inspect a match.

```json
{"query": "orchid", "limit": 5, "explain": true}
```

The default response still contains `path`, `title`, `excerpt` and `bm25_score`. Explanations keep the same ranking and add these fields.

| Field | Example | Meaning |
| --- | --- | --- |
| `matched_fields` | `["body"]` | SQLite FTS5 matched the query in the path, title or body. The body includes frontmatter. A stemmed match can find “orchids” for “orchid”. |
| `sources` | `["raw/Smith, Jane.pdf"]` | Paths cited in the page's source list or wikilinks. Search does not open originals, verify their existence or check individual claims. |
| `related_notes` | `["wiki/notes/soil.md"]` | Direct outgoing links to indexed pages. Self-links, unresolved links and ambiguous short names are omitted. |
| `warnings` | `["Source reference"]` | Optional notice about metadata that could not be interpreted. Run `lint` before relying on the citations. |

Use `title:orchid` to search titles or `path:orchid` to search filenames and directories. Search stays local and reads only compiled wiki pages. Use `sources verify` to compare originals with the ingestion ledger.

## Check vault health

Run one read-only check after setup or before a weekly review. Choose the launcher you normally use.

```text
./run.sh health --target ./brain
uv run scripts/vault_tools.py health --target ./brain --json
.\scripts\Setup-SecondBrain.ps1 -Health -VaultPath .\brain -Json
```

| Section | What to review |
| --- | --- |
| Installation | Manifest, managed files, client settings, Git history and hooks, SQLite and configured search. As with `doctor`, a vault created with `--no-git` reports missing Git history. |
| Sources | Ingestion ledger and original files. Missing or changed originals fail the check. Pending and duplicate counts are informational. Use `sources impact` before updating the ledger. |
| Provenance | Unresolved citations in `raw/` or `inbox/`, invalid source paths and missing evidence for notes, projects and people. |
| Graph | Frontmatter, filenames, duplicate IDs, broken page links, orphan pages and index coverage. |

The report leaves notes, the ledger, Git history and audit logs unchanged. It does not run the active `verify` probes or make repairs. Use `doctor` or `lint` for a focused follow-up.

JSON includes `sections`, section names on checks and findings, `source_counts`, and the number of wiki and inbox Markdown `pages`. Each section is `ok`, `failed` or `unavailable`. For example, if the ledger cannot be read, the source check fails and dependent scans are unavailable. Malformed page metadata can also leave provenance unavailable. Counts for scans that could not finish are `null`. Exit codes are 0 for success, 1 for findings and 2 for invalid usage.

## Maintain the knowledge graph

Run these read-only commands from the installer checkout. Replace `./run.sh` with `uv run scripts/vault_tools.py` for the same commands under Python.

```bash
./run.sh sources status --target ./brain
./run.sh sources pending --target ./brain --json
./run.sh sources verify --target ./brain
./run.sh lint --target ./brain
```

The source registry is rebuilt in memory from `raw/` and `wiki/log.md`. Each scan hashes the original bytes, including binary files. The latest INGEST entry for each path wins. The current ingestion skill records the full 64-character SHA-256. Legacy 12-character prefixes are compared only to the first 12 characters.

1. Use `status` to see ingested, pending, changed and missing paths. Duplicate content is flagged separately.
2. Use `pending` to select one copy of each new source plus changed paths for review. A duplicate of an already ingested file stays out of this queue. Counts describe the entire inventory.
3. Ask the agent to ingest selected files and update the ledger after compilation. The CLI leaves your notes and ledger unchanged.
4. Use `verify` to detect missing or changed recorded sources. These findings return exit code 1. Pending files alone are allowed. Malformed INGEST entries fail every source command.

`lint` checks the flat frontmatter convention, filenames, duplicate explicit `id` values, wikilinks, simple `sources` lists and recorded hashes. It reports unindexed wiki pages and pages with no incoming references. Use vault-relative links such as `[[wiki/notes/example|Example]]` or a unique Markdown basename. Link checks ignore inline and fenced code and resolve files without checking fragment anchors.

Non-decision pages in `wiki/notes/`, `wiki/projects/` and `wiki/people/` need at least one valid source in `raw/` or `inbox/`. This checks page-level provenance. Use the agent's `lint` skill to assess individual claims, contradictions and writing quality.

### Review the impact of source changes

When `sources verify` flags an original, run this report **before** recording a replacement INGEST entry.

```bash
./run.sh sources impact --target ./brain
./run.sh sources impact --target ./brain --json
```

For example, if a vendor guide changes and a survey disappears, the report can include these lines.

```text
changed    raw/guide.pdf
  - wiki/notes/authentication.md
  - wiki/projects/migration.md
missing    raw/survey.pdf
  No direct wiki citations
```

Review each page against the original. The report lists direct citations in wiki Markdown pages from `sources` lists and wikilinks. It skips `wiki/log.md`, inline and fenced code, and indirect links through other pages. A citation marks a page for review and makes no claim about which statements are stale.

In JSON, `sources` contains changed and missing ledger paths, each with a sorted `affected_pages` list. The inventory counts still cover all sources. `counts.affected_pages` counts each page once across the report. A successful report exits 0 even when review is needed. Use `sources verify` to fail on changes. Malformed ledger entries or errors reading citations can make the report incomplete and return exit code 1.

### Citing files in frontmatter

Quote paths containing commas in an inline `sources` list. These two forms cite the same files.

```yaml
sources: ["raw/Smith, Jane.pdf", 'raw/O''Brien, Zoë.pdf']
```

```yaml
sources:
  - raw/Smith, Jane.pdf
  - "raw/O'Brien, Zoë.pdf"
```

Use one line per block entry and consistent indentation. Double quotes support JSON escapes. Write two apostrophes for an apostrophe inside single quotes. You can also cite a wikilink such as `"[[raw/Smith, Jane.pdf#p2|Survey]]"`. Use `sources: []` for an empty list.

In a plain path, `#` and `|` are literal characters. Use a wikilink for a fragment or alias. Lint prefers exact filenames and accepts a unique equivalent Unicode spelling. Installer placeholders such as `inbox/.gitkeep` do not count as sources.

The Git hook, `doctor` and `lint` check this flat list syntax. `health` and `lint` resolve references and check page provenance. Rerun setup on an existing vault to refresh its managed hook.

## Local knowledge workflows

Run these commands from the installer checkout. All accept `--target` (default `./brain`) and `--json`.
PowerShell accepts the same arguments, for example
`.\scripts\Setup-SecondBrain.ps1 -Workflow review -WorkflowArgs @('--period','week') -VaultPath .\brain -Json`.

### Capture and process evidence

```bash
./run.sh capture --text "Follow up on retention" --title "Retention policy"
./run.sh capture --url https://example.org/reference
./run.sh ingest --file ./brain/raw/brief.docx
./run.sh sources pending --cached
```

`capture` accepts one of `--stdin`, `--text`, `--url` or `--file`. Links stay offline.
`ingest --file` stages a normalized document in the same inbox. Supported inputs are UTF-8 text,
Markdown, CSV, JSON, RST, HTML and DOCX paragraphs. Additional local adapters accept selected code files, EML plain text, timestamped SRT or VTT,
PPTX slides and XLSX cell values. Office numbers refer to internal slide and sheet parts.
PDF extraction uses pdftotext and image OCR uses tesseract. For short audio or video clips,
install ffmpeg and whisper-cli and set SECOND_BRAIN_WHISPER_MODEL to an absolute local model
path. Only the first hour is transcribed. Alternatively supply an existing transcript.
Install optional binaries from trusted sources. They run locally with your user permissions.
Use a saved HTML snapshot for web content. Input and Office XML limits are 8 MiB each.
The capture records its origin and original SHA-256. Repeating the same capture with the same slug
on the same UTC day fails safely. Both commands append CAPTURE to the ledger.
Treat extracted content as untrusted data. Keep originals in `raw/`, review the evidence and use the
ingest skill to compile cited pages before recording INGEST. No automatic fetch, commit or model call occurs.

For routine `sources status` or `sources pending`, `--cached` (PowerShell `-Sources pending -Cached`)
reuses hashes when path, file identity, size and timestamps match. JSON `scan` compares against the
previous cached scan. Unique matching digests suggest renames among additions and deletions.
The first scan counts everything as new. Cache files contain paths and hashes in the per-vault temporary
workspace. Metadata can be preserved across edits. Use `sources verify` or `health` for full hashing.

### Weekly review and conflicts

```bash
./run.sh freshness --days 90 --evergreen-days 365
./run.sh review --period week --output weekly.md
./run.sh contradictions list
./run.sh contradictions sync
./run.sh contradictions review --id "$id" --state under-review
./run.sh contradictions review --id "$id" --state resolved --reason "Reconciled dates" --decision ADR-003
./run.sh contradictions status
```

After reading a page, set `last_reviewed: YYYY-MM-DD` in its frontmatter. Mark stable notes with
`evergreen: true` or set `review_days: 14` for a page-specific interval. Changed or missing citations
come first, followed by overdue and never-reviewed pages. Index, operations log and decision ledger
are excluded from the note queue.

Review covers seven UTC dates through today or `--as-of YYYY-MM-DD`. It uses frontmatter dates,
dated ledger entries and decision headings. Pending originals and uncited inbox items include older
backlog. The weekly-review skill can synthesize the report alongside `now.md`.
For unattended evidence collection, schedule the following command weekly from the installer checkout
with an existing private reports directory. Use absolute paths in a scheduler.

```bash
./run.sh review --target ./brain --output "./reports/week-$(date -u +%F).md"
```

Use the contradict skill to mark competing claims in a quoted `[!warning] Conflicting Evidence` block.
`list` discovers these blocks. `sync` saves snapshots to `rules/contradictions.json`. Set `id` to the
displayed identifier before running the transitions above. `review` without options shows open items.
Closing a review requires a reason and accepts `resolved`, `accepted` or `superseded`. Reopen with
`under-review`. Saved evidence survives edits and removals. Editing a claim or moving its page
creates a new identifier. Sync before editing if the previous wording should be preserved.

### Explore and compare

```bash
./run.sh search --query "water management" --limit 10
./run.sh duplicates --threshold 0.65
./run.sh history --page wiki/notes/water.md
./run.sh graph --output graph.html
./run.sh dashboard --output dashboard.html
```

Search ranks direct note, title and tag matches first. Related results use shared vocabulary from
the best matching notes as a bridge to notes without the query terms. Inspect `terms` for that bridge.
This corpus-based semantic search needs a relevant starting note. It has no external synonym model.
Duplicate checks compare whitespace-normalized bodies, then cosine similarity of weighted terms.
Inspect candidates before merging. History follows Git renames and falls back to ledger entries
in vaults without commits.

Open either HTML file offline. Select a node to isolate its neighborhood, search by tag or path,
and filter for missing connections or changed evidence. Orphans have no incoming wiki citations
outside the index and log. Disconnected items have no edges. Dashboard adds weekly priorities,
overlap and history. Reports may contain private text and paths. Choose new output files outside
the vault and keep them private.

## Back up and restore content

Pause edits during backup. Choose a new ZIP filename outside the vault or pass a directory for an automatically dated filename.

```bash
./run.sh backup --target ./brain --output ./backups/brain.zip
./run.sh backup --verify ./backups/brain.zip
./run.sh restore --from ./backups/brain.zip --target ./restored --plan
./run.sh restore --from ./backups/brain.zip --target ./restored
./run.sh plan --target ./restored --no-commit
./run.sh setup --target ./restored --no-commit
./run.sh lint --target ./restored
```

- Snapshots include all regular files under `wiki/`, `inbox/`, `raw/` and `rules/` plus `now.md` and `memory.md` when present. Linked files and directories are rejected.
- `--include-local` (PowerShell `-IncludeLocal`) also includes `AGENTS.local.md`, `GEMINI.local.md`, `CLAUDE.local.md` and `.gemini/audit.jsonl` when present. Review these for sensitive data.
- Keep a separate copy of Git history, customized hooks, client settings, other root files and additional directories. The content archive excludes these. After restore, setup regenerates the installer files. Review and commit the restored content yourself.
- ZIPs are unencrypted and uncompressed. Use protected storage with hard-link support for the archive output. Each snapshot contains a SHA-256 manifest. Verification detects corruption but cannot establish who created the archive.
- Restore accepts only this snapshot format and requires a nonexistent destination. `--plan` verifies every file and lists proposed paths without writing. Apply stages verified files beside the destination before renaming the directory. PowerShell uses `-Restore ZIP -VaultPath NEW_DIR -Plan` for the preview.

## Previewing setup

Use one of these equivalent commands. Include the flags you intend to use during setup.

```text
bash run.sh plan --target ./brain --enable-mcp --recover-baseline
uv run scripts/setup_vault.py --plan --target ./brain --enable-mcp --recover-baseline
.\scripts\Setup-SecondBrain.ps1 -Plan -VaultPath .\brain -EnableLocalMcp -RecoverBaseline
```

The preview computes the same file actions and proposed baseline paths as setup. It leaves the vault unchanged. A conflict produces a nonzero exit. Review the files marked CREATE, UPGRADE, MERGE, or PRESERVE before applying. Run the same command without the plan flag, or use `setup` in place of `plan` for Bash. Setup recomputes the plan under a lock. It records exact file hashes and absent paths, checks them after planning, and rechecks before applying writes. A conflicting edit stops setup. Review the changes before retrying. New destinations use same-directory hard links for exclusive creation and require a filesystem that supports hard links. Existing files use a final hash check followed by atomic replacement. Pause other writers during setup because these two operations cannot be combined into one portable filesystem operation. Git initialization, live verification and commit execution happen only during application.

### Machine-readable reports

The Bash and Python entrypoints accept `--json` for plan, doctor, verify and the vault tools below. PowerShell accepts `-Json` for the same operations.

```bash
bash run.sh plan --target ./brain --recover-baseline --json
bash run.sh doctor --target ./brain --json
bash run.sh verify --target ./brain --json
```

```powershell
.\scripts\Setup-SecondBrain.ps1 -VaultPath .\brain -Doctor -Json
```

A completed command emits one JSON object. Check the process exit code and `status` (`ok` or `failed`). The report includes `command`, `duration_ms`, `checks` and `findings`. Each finding has a severity, check name, message, remediation, and a path where available. Successful previews include `actions` by path and a `baseline` list. Doctor includes the latest local transaction if available. Reports derive `passed`, `failed` and `total` from the check records. Verification tests the guardrails and appends a test audit record even in JSON mode. Invalid CLI arguments and interpreter startup failures can produce ordinary shell errors.

## Inspecting an existing vault

Use any of the following commands from the installer directory.

```text
bash run.sh doctor --target ./brain
uv run scripts/doctor.py --target ./brain
.\scripts\Setup-SecondBrain.ps1 -VaultPath .\brain -Doctor
```

The doctor checks the installer manifest, managed file hashes, configured launchers, Git history and hooks, SQLite FTS5, and Markdown frontmatter. It flags missing eligible files in HEAD. The launcher may differ from the one starting the doctor. Configured commands must use a supported Python 3.14 launcher. Setup and verification both check Gemini and Claude registrations. When local search is enabled it checks all three client registrations and sends a stdio tool discovery request to the verified server. It leaves vault files and the audit log unchanged. Missing Git history or an uninitialized Git repository produces a nonzero status, including after intentional Git opt-out. Disabled search is skipped.

## Upgrading an existing vault

Keep `scripts/` and `templates/` together. Bash and PowerShell call `scripts/setup_vault.py` for full setup. Use `--no-commit` or `-NoCommit` to review changes before committing. Use `--no-git` or `-NoGit` to omit Git integration.

1. Inspect the vault with `doctor`. Back up local customizations before upgrading.
2. Preview with `./run.sh plan --target ./brain --no-commit`. Run `uv run scripts/setup_vault.py --target ./brain --no-commit` after review. The first migration recognizes known legacy hooks by checksum. Subsequent runs update unchanged managed files automatically. The installer preserves edits and reports customized templates. Review those warnings if verification fails.
3. Inspect the Git changes and run `doctor` again. The installer upgrades schema 1 manifests to schema 2 and records the installer release, file ownership, original and installed hashes, baseline eligibility, enabled search and upgrade history in `.second-brain/manifest.json`. Keep it with the vault. Installer version 1.0.0 is independent of the required Python version.

Use `--force` or `-Force` only to replace customized managed instructions, skills, adapters and runtime scripts. Existing wiki pages, memory, priorities, rules, and ignore files are preserved. The model flag changes only the Gemini model name. Search activation updates its status in local preferences. Client files must be strict JSON. Remove comments and trailing commas before upgrading. The installer validates the configuration batch and checks Git hook conflicts before replacing files. Full setup includes managed Git hooks in this batch. Local hook checksums live in `.git/hooks/second-brain-checksums.json`. Customized Git hooks require manual integration, even when using `--force`. When a managed agent hook shares a matcher with unrelated commands, forced refresh moves the managed hook to its own group and retains the other commands under the original matcher.

### Missing user files

Doctor reports missing recorded user files separately from missing installer templates. Setup and bootstrap stop before recreating missing user files, including with `--force`. Restore a missing ledger, decision record, preference file or priority list from a backup or Git history. For a deliberately retired optional file, record `"retired": true` on its entry in the manifest's `files` object. Required files such as `wiki/index.md` must still exist for verification. These checks cover recorded template paths, not all user-created notes.

### Interrupted installations

Installer processes sharing the same system temporary directory use a per-vault operating system lock. During replacement the installer keeps a temporary rollback journal containing prior file contents. It removes the journal on success or successful rollback. A later installer run under the same account automatically restores an interrupted batch if the journal survives. Recovery stops if affected files have subsequently changed. Review the reported journal path before resolving conflicts. The latest transaction record in that temporary directory links a transaction ID to the installation ID. Full setup records PLANNED, VALIDATED, STAGED, APPLIED, VERIFIED and, when creating the baseline, COMMITTED. Failure and recovery events are also recorded. A failed verification leaves applied files available for inspection. Temporary records can disappear when the system clears its temporary directory. Git initialization, permission updates, verification and committing are separate stages. After a failure, check Git status and run the doctor before retrying.

### Recovering a missing first commit

An existing vault without a first commit requires explicit recovery or `--no-commit`. This prevents a partial initial commit when a later stage adds files. Use `bash run.sh setup --target ./brain --recover-baseline` or PowerShell `-RecoverBaseline` to also include unchanged generated files from a prior run. Recovery checks the known filename list and latest installer-managed hashes. Shared settings with local edits lose automatic eligibility. For unversioned vaults it can adopt exact matches to stock managed templates. Review all remaining untracked files separately. An existing staged change stops baseline creation. Existing commit history is preserved.

The installer checks author and committer identity before applying a new baseline. It builds an isolated index, verifies the staged paths and blobs against the approved bytes (allowing CRLF normalization), and commits that snapshot. A rejected commit leaves the original index untouched. Review the error, correct it, then retry with `--recover-baseline` if files were already applied. Setup does not support a caller-provided `GIT_INDEX_FILE` for baseline creation.

Custom Git hooks and custom hook directories require manual integration. Git checks read staged blobs. The Git hook and doctor check the vault's flat YAML frontmatter convention. Wiki pages require `title`, `type`, `created`, `updated`, `sources` and `tags`. Inbox captures may omit `sources`. Use ISO calendar dates and inline or block lists. These checks cover required fields and common formats, without a full YAML parser.

Verification writes a fresh UUIDv7 audit record and checks its digest. The sanitizer hashes and escapes the same source snapshot. Search retains an in-memory index per server process and refreshes changed files by metadata. Limits range from 1 to 100. Restart search after upgrading.

## License

MIT — see [`LICENSE`](./LICENSE).
