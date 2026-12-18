# Using Second Brain

Second Brain helps you return to a project with your last decision, its evidence
and the next step in reach. Your vault is a folder on your own computer.
You can read the notes in any Markdown editor.

[Keep the one-page cheat sheet handy](CHEAT_SHEET.md)

## Start here in five minutes

**First time installing?** Open the installer project with an assistant that
can run local tools. Ask it to “Preview a new Second Brain vault in a separate
folder, with local search enabled. Show me where it will go and what will change.”
Review the location, proposed files and any Git commit before you approve setup.
Ask it to check the installation. The installer README has the exact prerequisites
and manual steps if your assistant cannot run them.

**Already installed?** Open the vault folder in a compatible assistant. Look for
`AGENTS.md`, `now.md`, `raw/` and `wiki/` together. If you see installer scripts
instead, switch to the vault. Ask the assistant to read its workspace instructions.
If it has no access to your vault, you can still practice in chat.

> I'm new to this Second Brain. Walk me through how to use it, and help me set up my first project.

Answer one question at a time. Start with a small, non-sensitive task.
You can change your mind or stop before anything is saved.

## Your first session

Imagine you need a room for a workshop. Try this conversation with your own details.

| The assistant asks | You might say |
| --- | --- |
| What would you like to work on first? | Workshop venue |
| What result would make this project a success? | Choose a room for 30 people by Friday. |
| What is the first concrete step you want to take? | Ask the library about accessibility and capacity. |

**Review the checkpoint.** This is a short note to your future self. Check the name,
goal and next step. Check the project and who can read it. The title “Workshop venue”
describes your work. The checkpoint belongs to the current project, which might still
be called `general`. A title alone does not create a separate project or access boundary.
If the project is wrong, stop and ask to switch to the right project before approving.

**Try a correction.** Say “Change 30 people to 35 and show me the revised draft.”
Wait for the new preview. If it looks right, say “Save just that checkpoint.”
An authorized local assistant can apply the approved change. A read-only connection
can prepare the preview. If it cannot save, keep the draft and ask the local assistant
to review it with you. Check for confirmation before closing the conversation.

**Test your first handoff.** Start a fresh conversation in the same project.
Ask “Pick up where we left off.” Look for 35 people, Friday and the library call.
If the answer says 30, or there is no checkpoint, check the saved review and project
before continuing. If you skipped saving, the draft should remain absent.

**Bring in evidence.** Place a copy of the venue information in `raw/`.
Ask “Read the venue information, show me the passage about capacity and suggest
a note with a citation.” Check the passage yourself. A room that seats 35 in
rows may seat only 24 around tables. Keep that condition with the claim.
Review proposed edits before the assistant updates your notes.

## A day of knowledge work

| When | Try saying | What to check |
| --- | --- | --- |
| Starting | Pick up where we left off. | Is the goal still right? |
| Working | Help me work through the venue choice. | Which facts have sources? |
| Deciding | What assumptions should we challenge? | What would reverse the decision? |
| Finishing | Wrap up and show me what to keep. | Select only what belongs in the next session. |
| Returning | What changed since we last worked on this? | Check changed sources and unfinished work. |

You can use ordinary language. If a request is misunderstood, name the topic
and what you want back. The assistant may ask you to select a document or
part of a conversation. It cannot automatically see everything you worked on.

## Five ways to use it

- **Research.** “Compare the two venue brochures. Show me the source for each
  number and flag disagreements.” Separate quoted evidence from inference.
- **Technical projects.** “What did we decide about the migration? What would
  make us roll it back?” Keep the conditions and the reasoning together.
- **Decisions.** “For the workshop, we decided to reserve the library.
  Success means at least 30 people attend.” Later, report the actual attendance
  and what happened. Check the proposed outcome before saving it.
- **Study.** “Quiz me on the concepts I saved.” Try recalling an answer before
  reading it. If nothing is due, ask to draft a question from one selected note.
- **Writing.** “Use my approved notes to outline the report. Mark any claim
  that still needs evidence.” Verify citations against the originals.

## What gets remembered

Originals live in `raw/`. Draft captures go in `inbox/`. The working notes and
citations live in `wiki/`. A checkpoint tells you where to resume. A lesson
captures something you can apply again. A decision records a choice and its reasons.

For conversation reviews, select only the text you want considered. Ask for
a preview, then approve individual items. Deferred items stay pending. Skipping
an item leaves it out of that review. Before saving, say “Don't save this session”
to stop the review. This leaves previous records and provider chat history alone.

If an existing memory is wrong, ask “Show me what you remember about the venue.”
Identify the exact record and request a correction or removal. Check which
decisions depend on it. Approve the specific edit and verify by asking again.
A change to one record does not erase separate notes, backups or Git history.

## Connect an existing project

A checkpoint describes what you are doing. An **attachment** also tells the
local assistant which project to use when you open a particular folder.
You can attach a Git repository, a worktree or a folder of research notes.
Your work stays where it is.

**One-time setup.** In the trusted installer, ask “Register my vault as work
and install the project helper.” Give the location of your installed vault.
Review the registration and the optional user skill separately. The helper
teaches compatible assistants outside the vault how to find the installer.
Check the skill list in a fresh session. If the shared location is missing
from the list, ask the installer to preview a helper in the client's own
skills directory. Check the destination before approving. Use that same
location for updates, recovery and removal. Avoid duplicate installations.
If your assistant cannot load user skills, give it the installer location
and ask it to use the workspace instructions in the installer README.

**From your project folder**, try this conversation.

1. “Connect this project to my Second Brain.” Check the exact folder and
   vault. If an existing project has the same name, decide whether to join
   its knowledge or keep this project separate. Approve only the intended match.
2. “Is this project connected?” Check the reported project. Ask “Review this
   project” and select a README or specific research notes. Review the quoted
   lines before keeping them. Leave out sensitive files. Changed excerpts
   disappear from handoffs until you review them again.
3. “Help me set up my first project.” Save a small checkpoint in the attached
   project. In a fresh session ask “What do you remember about this project?”
   Check that the next step matches. An empty project has no earlier decisions.
4. “Show my project dashboard.” Review deadlines, outstanding questions,
   disputed decisions and changed documents locally. Counts reflect recorded
   activity. A quiet project may simply have no recent notes.

**Check your sources.** Select text documents or a dependency manifest
(`package.json` or `pyproject.toml`). For project history, select a short
text summary with one abbreviated commit ID and subject per line. You can also
select Python test files named `test_*.py` or `*_test.py`. The helper looks for
test names without running code. It reports folders only for selected files.
Check possible conflicts against the cited lines. A refresh lists which excerpts
changed. Ask “Clear project profile” to withdraw all excerpts for this folder,
including when the last source disappears. The helper reads selected files only. Review the original
conditions alongside any proposed topic. A missing topic means the excerpts
did not establish it. A privacy marker can exclude the rest of a document.
To drop a missing file, ask to refresh with the remaining documents selected.

**Review across projects.** Ask “Show my monthly review” for a private
Markdown report. Choose a new private file if you want to keep it. Monthly
counts cover active records created this month in UTC. Ask “Show duplicate
research” for projects in the same vault with matching question terms.
Check each candidate before combining work.

**Reuse a lesson.** First approve the lesson in its original project. Ask
“Share this lesson with the survey project” and supply a version that omits
private names and details. Read the exact wording and recipient list before
approving. Only currently selected workspaces in the same vault can receive it.
Ask “Show me my shared lessons” locally. The original stays private. Withdrawal
or a change to the original can make a transfer unavailable. Sharing a lesson
does not automatically authorize an AI client to read the registry.

You can also share an approved preference or procedure this way. Ask
“Have I solved something like this before?” and describe the problem to
search shared wording. If linked evidence changes, check the source,
withdraw the old version and review a new transfer.

**When changing tools**, ask the owner assistant to authorize the new client
and preview its connection settings. Review settings before installation.
Restart the client in the attached folder. A connected assistant can retrieve
visible notes and explicitly shared records. Project document excerpts and
transferred lessons are available through the local helper only.

**After an interruption**, ask “Recover settings” or “Recover project helper”.
Check which file was affected. Approving the repair changes only the private
receipt. If the operation never reached the file, ask for a fresh preview.
Keep any later edits and compare your own backup if recovery cannot tell
which version is installed.

**To disconnect**, say “Disconnect this project.” You can remove managed
settings before or after disconnecting. Remove the newest entries first if
several share one file. Keep customized settings for manual review. Notes stay in the vault. “Reconnect this
project” restores local access after approval. Client connections need fresh
authorization. Ask to update their settings after renewal. To stop using
the helper, ask “Remove project helper.” If the folder moved, ask to review the move. For a new clone,
confirm the existing project explicitly. Never use a matching name alone.

## Changing assistants

Open the same vault with a client that reads its instructions, or connect a
supported client to the local search service. Verify the project and client
identity first. Start with a harmless shared checkpoint. Ask both assistants
“Pick up where we left off.” Compare the goal, conditions and next step.
A private record may be missing by design. Share just the intended record
with the intended client after review. A connection does not transfer chat history.

Files stay local until you choose tools that transmit them. A cloud assistant
can receive the text you send and the excerpts its tools return. Use a trusted
local setup for sensitive material. Keep separate vaults for separate trust boundaries.

## Weekly and monthly reviews

**Weekly**, ask “What needs my attention?” Pick one overdue intention,
one changed source or one question worth resolving. Report an early or late
reminder when it happens. Check that the next step is still useful.

**Monthly**, ask “How do I know this is helping?” Review the evidence behind
the suggested check. Ask “Which decisions failed?” and revisit one assumption.
Try an approved procedure on a different task and record what actually happened.
A small number of reports gives you examples to investigate. It cannot establish
that you are getting better.

## Troubleshooting

| Symptom | Try this |
| --- | --- |
| The assistant does not know how to start | Open the installed vault. Ask it to read `AGENTS.md` and walk you through the first project. |
| It cannot find yesterday’s work | Confirm the same vault, project and reader. Ask locally “Did my last approval save correctly?” |
| The answer is incomplete | Ask “Give me a longer handoff” or name the exact note. Check the original for exceptions. |
| The wrong detail keeps returning | Look for separate copies in saved memories and notes. Review each correction. |
| The assistant can preview but cannot save | Use the authorized local writer. Keep the draft until you see confirmation. |
| A new feature is missing after an update | Ask for a preview of the managed vault upgrade. Review local edits first and restart connected clients after updating. |

If a request still fails, ask the assistant to explain which step it completed,
what it could access and what remains unsaved.
