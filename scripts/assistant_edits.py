"""Explicit, locked edits to the portable assistant register."""
from datetime import datetime, UTC, timedelta
import hashlib
import json
import re
import uuid

from assistant_core import STATE, KINDS, current_items, label, proposals, read_state, review_session, words
from assistant_practice import mixed_notice, procedure_drafts, rating_reviews, supported_procedure, validate_procedure, validate_trial
from assistant_reasoning import outcome_queries, outcome_terms
from assistant_insights import citation_preview, decision_revision_preview, evidence_version, handoff_checks, source_version
from assistant_progress import RESUME_RATINGS, SELF_REPORTS, TIME_RATINGS, reflection_target, rating_warning
from session_work import PROCEDURE_ADOPTION, CITATION_START, CLAIM_REVIEW, HUMAN_REVIEW, DECISION_REVIEW, commitment_key, decision_key, past_work_conflict, reminder_item, valid_cue
from session_work import REVIEW_HISTORY, OUTCOME_REVIEW, OUTCOME_CHANGE, OUTCOME_HISTORY, OUTCOME_LOOKUP, NUMBERED_REPORT, SENSITIVE, checkpoint_warning, review_lines, suggested_match
from assistant_insights import checkpoint_originals
from assistant_core import resolve_recovery, evidence_alerts, source_impact
from assistant_practice import trial_support
from session_work import RECOVERY_RATINGS
from filesystem import installation_lock, replace_group, snapshot

EDITS = ("rate", "wrap", "checkpoint", "propose", "distill", "approve", "reject", "forget", "correct",
         "complete", "grade", "defer", "dismiss", "restore", "share")


def line_origin(row):
    location = f"#L{row['line']}" if row["line"] else "#summary"
    return location + (f"-L{row['end_line']}" if "end_line" in row else "")


def input_rows(args):
    if args.action == "distill":
        if not args.file or not args.file.is_file() or args.file.is_symlink():
            raise ValueError("Choose one session file")
        with args.file.open("rb") as stream:
            data = stream.read(2**20 + 1)
        if len(data) > 2**20:
            raise ValueError("Select up to 1 MiB of session text")
        origin = "sha256=" + hashlib.sha256(data).hexdigest()
        return [(row["kind"], row["text"], origin + line_origin(row)) for row in proposals(data.decode("utf-8-sig"))]
    if not args.text.strip():
        raise ValueError("Provide --text")
    kind = "checkpoint" if args.action == "checkpoint" else args.kind
    if kind not in KINDS or (kind == "checkpoint" and args.action != "checkpoint"):
        raise ValueError("Choose a memory --kind")
    if kind == "checkpoint" and (warning := checkpoint_warning(args.text)):
        raise ValueError(warning)
    return [(kind, args.text.strip(), args.origin)]


def eligible_experience(state, project, today):
    return [r for r in state["items"] if r["project"] == project and
            (not r.get("expires") or r["expires"] > str(today))]


def trial_records(state, project, today, audience):
    return [r for r in eligible_experience(state, project, today)
            if r.get("deferred_until", "") <= str(today) and all(c in r["share"] for c in audience)]


def trial_source_problem(root, state, records, plan):
    """Recheck the examples, exceptions and prior trials in the proposed audience's scope."""
    sources = trial_support(plan)
    visible = [r for r in records if r["id"] in sources or r["state"] == "active"]
    issues = sorted({alert["state"] for alert in evidence_alerts({}, visible, sources, handoff_checks(root, state))})
    if issues:
        return ("Trial evidence is " + ", ".join(issues) +
                ". Review the original sources before linking a new trial to this procedure.")
    return ""


def check_trial_access(root, state, row, today):
    validate_trial(eligible_experience(state, row["project"], today), row)
    records = trial_records(state, row["project"], today, row["share"])
    plan = validate_trial(records, row)
    if problem := trial_source_problem(root, state, records, plan):
        raise ValueError(problem)


def reconcile_procedures(state, project, today, forgotten=None, *, corrected=None):
    """Withdraw obsolete approvals inside the transaction that changed the supporting record."""
    records = [r for r in state["items"] if r["project"] == project]
    generated = [r for r in records if r["kind"] == "procedure" and r.get("draft_id")]
    if not generated:
        return []
    available = eligible_experience(state, project, today)
    drafts = procedure_drafts(available)
    withdrawn = []
    client_drafts = {}
    for row in generated:
        if forgotten and (forgotten == row.get("trial_id") or f"[{forgotten}]" in row["text"]):
            row["text"] = "Procedure withdrawn after forgetting supporting evidence."
        if row["state"] not in ("active", "pending"):
            continue
        if (corrected and row.get("trial_id") == corrected) or not supported_procedure(row, drafts):
            row.update(state="dismissed", review_required=True, withdrawn_trial=True, share=[])
            withdrawn.append(row["id"])
        else:
            for client in row["share"]:
                if client not in client_drafts:
                    client_drafts[client] = procedure_drafts([r for r in available if client in r["share"]])
            row["share"] = [c for c in row["share"] if supported_procedure(row, client_drafts[c])]
        for event in state.get("feedback", []):
            if event["id"] == row["id"]:
                event["share"] = sorted(set(event["share"]).intersection(row["share"]))
    return withdrawn


def replacement_target(records, key, topic):
    target = next((r for r in records if r["id"] == key and r["kind"] == "procedure"
                   and r.get("review_required") and r.get("topic") == topic), None)
    if not target:
        raise ValueError("Choose a withdrawn procedure on the same topic")
    return target


def proposed_records(args, state, today):
    items = [r for r in state["items"] if r["project"] == args.project and r["state"] in ("active", "pending")]
    result = []
    if "tests_draft" in args.details:
        if args.action != "propose" or args.kind != "experience":
            raise ValueError("Link the new experience to a current procedure draft on the same topic")
    if {"draft_id", "trial_id", "replaces"} & args.details.keys():
        if args.action != "propose" or args.kind != "procedure" or args.text or args.share:
            raise ValueError("Review a generated procedure locally before sharing")
        records = eligible_experience(state, args.project, today)
        draft = validate_procedure(records, args.details.get("draft_id"), args.details.get("trial_id"))
        if "replaces" in args.details:
            replacement_target(records, args.details["replaces"], draft["topic"])
        rows = [("procedure", draft["text"], "draft:" + draft["draft_id"])]
    else:
        rows = input_rows(args)
    for kind, text, origin in rows:
        if len(text) > 16000 or not origin.strip():
            raise ValueError("Use a nonempty origin and at most 16000 characters per item")
        similar = [r for r in items + result if r["kind"] == kind]
        if kind == "decision" and isinstance(args.details.get("topic", ""), str):
            key = decision_key(text, args.details.get("topic", ""))
            if any(decision_key(r["text"], r.get("topic", "")) == key for r in similar):
                continue
        elif kind != "checkpoint" and any(r["text"].casefold() == text.casefold() for r in similar):
            continue
        row = dict(id=uuid.uuid4().hex[:16], project=args.project, created=str(today),
                   kind=kind, text=text, origin=origin, share=sorted(set(args.share)),
                   state="active" if kind == "checkpoint" else "pending")
        if args.expires:
            if args.expires <= today:
                raise ValueError("Choose an expiration after today")
            row["expires"] = str(args.expires)
        if args.due:
            row["due"] = str(args.due)
        if args.details:
            for key, value in args.details.items():
                if key in {"confidence"}:
                    if type(value) not in (int, float) or not 0 <= value <= 1:
                        raise ValueError("Confidence must be between zero and one")
                elif key not in {"draft_id", "trial_id", "tests_draft", "replaces", "expected", "alternatives", "assumptions", "topic", "answer", "prerequisite",
                                 "quote", "position", "classification", "evidence", "locator", "reason", "constraints"} or not isinstance(value, str):
                    raise ValueError(f"Unsupported detail {key}")
                row[key] = value
        if "tests_draft" in row:
            validate_trial(eligible_experience(state, args.project, today), row)
        if row.get("draft_id"):
            row["topic"] = draft["topic"]
        if kind == "card" and not (row.get("answer") and row.get("evidence")):
            raise ValueError("A recall card needs answer and evidence details")
        if kind in ("preference", "correction", "claim", "hypothesis"):
            row["compare"] = [r["id"] for r in similar if words(text) & words(r["text"])]
        result.append(row)
    return result


def complete_record(target, today, outcome, result, origin):
    if not outcome.strip():
        raise ValueError("Record the outcome with --text")
    target.update(state="completed", outcome=outcome.strip(), closed=str(today), result=result,
                  outcome_origin=origin, share=[])


def order_new_ratings(state, rows):
    """Drafts use the first two successes. A late result must follow existing evidence."""
    rated = [r for r in rows if r["kind"] in ("decision", "experience")
             and r["state"] == "completed" and r.get("result") in ("pass", "fail")]
    if rated:
        ids = {r["id"] for r in rated}
        state["items"] = [r for r in state["items"] if r["id"] not in ids] + rated


def approve_procedure(records, target):
    draft = validate_procedure(records, target["draft_id"], target.get("trial_id"))
    if draft["text"] != target["text"]:
        raise ValueError("Procedure differs from the reviewed examples")
    if target.get("replaces"):
        previous = replacement_target(records, target["replaces"], draft["topic"])
        previous.update(review_required=False, state="superseded")


def transition(root, args, state, today):
    target = next((r for r in state["items"] if r["id"] == args.id and r["project"] == args.project), None)
    if target is None:
        raise ValueError("Choose an existing --id in this project")
    action = args.action
    if action == "rate":
        reflection = args.rating in SELF_REPORTS
        eligible = reflection_target(target, args.rating) if reflection else reminder_item(target)
        if args.rating in RECOVERY_RATINGS:
            eligible = target["kind"] == "checkpoint"
        visible = current_items(state, args.project, today, audience=args.share)
        if not args.rating or not eligible or not any(r["id"] == target["id"] for r in visible):
            raise ValueError("Choose an active item, a matching rating and an authorized audience")
        cue = args.cue.strip()
        if args.rating == "topic" and not cue:
            raise ValueError("Specify an approved topic cue")
        if cue and (args.rating not in ("missed", "topic") or not valid_cue(cue)):
            raise ValueError("Use a short, non-sensitive cue with a topic or missed reminder")
        event = dict(id=target["id"], project=args.project, date=str(today), rating=args.rating,
                     share=sorted(set(args.share)))
        if args.rating in RECOVERY_RATINGS:
            for reader in (None, *event["share"]):
                scoped = current_items(state, args.project, today, reader)
                match = resolve_recovery(root, args.project, scoped, args.text, reader)
                if not match or match["id"] != target["id"]:
                    raise ValueError("Passage changed or unavailable to a reader. Preview it again.")
            event["passage"] = args.text
        if args.rating in TIME_RATINGS or (args.rating in RESUME_RATINGS and args.minutes is not None):
            if args.minutes is None or not 0 <= args.minutes <= 1440:
                raise ValueError("Use a time estimate from zero to 1440 minutes")
            if args.rating in RESUME_RATINGS:
                event["pair"] = uuid.uuid4().hex
                events = [event, dict(event, rating="minutes", minutes=args.minutes)]
                state.setdefault("feedback", []).extend(events)
                return events
            event["minutes"] = args.minutes
        if cue:
            event["cue"] = cue
        state.setdefault("feedback", []).append(event)
        return [event]
    if action == "forget":
        state.get("source_pins", {}).pop(target["id"], None)
        snapshots = state.get("checkpoint_sources", {})
        snapshots.pop(target["id"], None)
        for versions in snapshots.values():
            versions.pop(target["id"], None)
        state.get("claim_reviews", {}).pop(target["id"], None)
        state.get("claim_review_history", {}).pop(target["id"], None)
        state.get("initial_outcomes", {}).pop(target["id"], None)
        state.get("outcome_history", {}).pop(target["id"], None)
        if "feedback" in state:
            state["feedback"] = [e for e in state["feedback"] if e["id"] != target["id"]]
        state["items"].remove(target)
        return [dict(id=target["id"], state="forgotten")]
    if action in ("approve", "reject"):
        if target["state"] != "pending":
            raise ValueError("Only pending proposals can be reviewed")
        if action == "approve" and target.get("tests_draft"):
            check_trial_access(root, state, target, today)
        if action == "approve" and target.get("draft_id"):
            approve_procedure(eligible_experience(state, args.project, today), target)
        if action == "approve" and target.get("supersedes"):
            original = next((r for r in state["items"] if r["project"] == args.project
                             and r["id"] == target["supersedes"] and r["state"] == "active"), None)
            if original is None:
                raise ValueError("The original has changed. Review this correction again.")
            if not any(r["id"] == original["id"] for r in current_items(
                    state, args.project, today, audience=target["share"])):
                raise ValueError("The original is no longer available to this audience. Preview again.")
            original["state"] = "superseded"
        target["state"] = "active" if action == "approve" else "rejected"
    elif action == "restore":
        if target.get("review_required"):
            raise ValueError("Review a fresh draft and cite a new successful trial")
        if target["state"] not in ("dismissed", "rejected"):
            raise ValueError("Restore dismissed or rejected items for review")
        target["state"] = "pending"
    elif action == "share" and target["state"] in ("completed", "active"):
        if target.get("draft_id"):
            records = eligible_experience(state, args.project, today)
            for client in args.share:
                validate_procedure([r for r in records if client in r["share"]], target["draft_id"], target["trial_id"])
        target["share"] = sorted(set(args.share))
        # Re-sharing a record does not silently restore grants for old personal feedback.
        for event in state.get("feedback", []):
            if event["id"] == target["id"]:
                event["share"] = sorted(set(event["share"]).intersection(args.share))
    elif target["state"] != "active":
        raise ValueError("Choose an active item")
    elif action == "correct":
        if not args.text.strip():
            raise ValueError("Supply corrected --text")
        if target.get("draft_id"):
            raise ValueError("Review the supporting examples and test a new procedure draft")
        if "summary_ids" in target:
            raise ValueError("Correct the linked item or create a separate checkpoint")
        replacement = dict(target, id=uuid.uuid4().hex[:16], supersedes=target["id"], text=args.text.strip(),
                           created=str(today), state="pending", origin=args.origin, share=[])
        if any(k not in {"evidence", "quote", "locator", "assumptions"} or not isinstance(v, str)
               for k, v in args.details.items()):
            raise ValueError("Only evidence, quote, locator and assumptions can be revised with a correction")
        if "evidence" in args.details:
            if not args.details["evidence"].strip():
                raise ValueError("Specify the reviewed evidence reference")
            for field in ("quote", "locator"):
                replacement.pop(field, None)
        replacement.update(args.details)
        for key in ("attempts", "interval", "outcome", "result", "closed"):
            replacement.pop(key, None)
        state["items"].append(replacement)
        return [replacement]
    elif action == "complete":
        complete_record(target, today, args.text, args.result, args.origin)
        order_new_ratings(state, [target])
    elif action == "dismiss":
        target["state"] = "dismissed"
    elif action == "defer":
        if not args.due or args.due <= today:
            raise ValueError("Provide a future --due")
        target["due"] = target["deferred_until"] = str(args.due)
    elif action == "grade":
        if target["kind"] != "card" or not args.result:
            raise ValueError("Choose a card and pass --result pass or fail")
        if target.get("due", str(today)) > str(today):
            raise ValueError("Recall card is not due")
        success = args.result == "pass"
        target.setdefault("attempts", []).append(dict(date=str(today), success=success))
        interval = min(180, target.get("interval", 1) * 2) if success else 1
        target.update(interval=interval, due=str(today + timedelta(days=interval)))
    return [target]


def adoption_preview(root, state, project, today, request):
    """Bind a private approval to a specific trial, its conditions and the current originals."""
    def decline(message):
        return dict(saved=False, preview=True, changes=[], review_text=message, prompt=message)

    topic = request["topic"].strip().casefold()
    records = trial_records(state, project, today, [])
    draft = next((d for d in procedure_drafts(records) if d["topic"] == topic), None)
    reviews = rating_reviews(records, topic)
    if not draft or not draft["trials"]:
        message = "Review two distinct successes and test the current draft on a new task before adoption."
        if reviews:
            message += "\n" + reviews[0]["text"] + " " + reviews[0]["reason"]
        return decline(message)
    related = [r for r in eligible_experience(state, project, today)
               if r["kind"] == "procedure" and r.get("topic", "").strip().casefold() == topic]
    if any(r["state"] in ("active", "pending") for r in related):
        return decline("Review the existing procedure or pending proposal on this topic first.")
    previous = [r for r in related if r.get("review_required")]
    if len(previous) > 1:
        return decline("More than one withdrawn procedure needs review. Choose the replacement target locally.")
    trials = draft["trials"]
    if request["trial"]:
        trials = [t for t in trials if t["action"] == request["trial"][1:-1]]
    if len(trials) != 1:
        choices = "\n".join(f'“{t["action"]}” — {t["outcome"]}' for t in draft["trials"])
        return decline(f'Which trial? Say “Adopt the {topic} procedure using the trial ‘exact task’.”\n{choices}')
    trial, = trials
    if len(draft["text"]) > 16000:
        return decline("Review the examples and exceptions locally. The procedure exceeds the record limit.")
    row = dict(kind="procedure", key="1", line=1, text=draft["text"], topic=topic,
               draft_id=draft["draft_id"], trial_id=trial["id"])
    if previous:
        row["replaces"] = previous[0]["id"]
    lines = [f"Review the {topic} procedure. Nothing has been saved."]
    lines.extend(mixed_notice(records, topic))
    exceptions = {e["id"] for e in draft["exceptions"]}
    lines.extend(r["text"] + " " + r["reason"] for r in reviews if r["id"] not in exceptions)
    support = {r["id"]: r for r in records}
    examples = [("Step", e) for e in draft["examples"]]
    examples.extend(("Exception", e) for e in draft["exceptions"])
    examples.append(("Successful trial", trial))
    roots = {e["id"] for _, e in examples}
    for label, example in examples:
        record = support[example["id"]]
        lines.append(f'{label} — {example["action"]}. Observed — {example["outcome"]}')
        for field, title in (("expected", "Success criterion"), ("constraints", "Limit"), ("evidence", "Source")):
            if record.get(field):
                lines.append(f"{title} — {record[field]}")
        if warning := rating_warning(record):
            lines.append(warning)
    visible = [r for r in records if r["id"] in roots or r["state"] == "active"]
    if any(evidence_alerts({}, visible, roots, handoff_checks(root, state))):
        return decline("Review changed, missing or unchecked original sources before adopting this procedure.")
    paths = {impact["path"] for impact in source_impact({}, visible, roots) if impact["path"]}
    paths.update(ref.strip().partition("#")[0] for key in roots
                 for ref in support[key].get("evidence", "").split(",") if ref.strip())
    sources = {path: source_version(root, path)[1] for path in paths}
    if any(not digest for digest in sources.values()):
        return decline("Verify the supporting originals locally before adoption.")
    row["checked_sources"] = sources
    if previous:
        lines.append("Approval will replace the withdrawn procedure. Its old sharing grants stay closed.")
    lines.append("Did the trial test a different task? Do the limits and exceptions apply? "
                 "Approve this private procedure for future advice?")
    source = hashlib.sha256(request.string.encode()).hexdigest()
    binding = [project, source, row, lines, [support[e["id"]] for _, e in examples]]
    digest = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    return dict(preview=True, saved=False, changes=[row], source=source, share=[], review_id=digest,
                review_text="\n".join(lines))


def outcome_kind(row):
    if row["kind"] == "experience" and row.get("tests_draft"):
        return "trial"
    return row["kind"]


def outcome_selection(snapshot_hash, row, number):
    """Carry a choice between local turns without storing search results or trusting an ordinal alone."""
    binding = [snapshot_hash, row["project"], row["id"], number]
    return hashlib.sha256(json.dumps(binding).encode()).hexdigest()


def outcome_match(state, row, direct, alternatives):
    common = outcome_terms(" ".join(row.get(k, "") for k in ("text", "topic", "expected", "constraints")))
    versions = [row, *reversed(state.get("outcome_history", {}).get(row["id"], []))]
    if initial := state.get("initial_outcomes", {}).get(row["id"]):
        versions.append(initial)
    reports = []
    for entry in versions:
        rating = {"pass": "passed", "fail": "failed"}.get(entry.get("result"), "unrated")
        tokens = common | outcome_terms(f'{entry["closed"]} {rating} {entry["outcome"]}')
        if any(query <= tokens for query in direct):
            return (None if entry is row else entry), None
        reports.append((entry, tokens))
    # Keep date, rating and wording in one report. Prefer exact suggested words across versions.
    fallback = None
    for entry, tokens in reports:
        if match := suggested_match(tokens, alternatives):
            rank, found = match
            result = (None if entry is row else entry), found
            if rank == 1:
                return result
            if fallback is None:
                fallback = result
    return fallback


def outcome_choices(state, candidates, snapshot_hash, terms="", page=1, *, related=False):
    lines = ["Private results. Nothing has been saved."]
    direct, alternatives = outcome_queries(terms, related and bool(candidates), lines)
    matches = []
    for row in candidates:
        if match := outcome_match(state, row, direct, alternatives):
            matches.append((row, *match))
    matches.sort(key=lambda item: (item[2] is None, item[0]["closed"]), reverse=True)
    start = (page - 1) * 5
    choices = []
    for number, (row, earlier, suggested) in enumerate(matches[start:start + 5], start + 1):
        kind = outcome_kind(row).capitalize()
        topic = " · " + row["topic"] if row.get("topic") else ""
        rating = "passed" if row["result"] == "pass" else "failed"
        lines.append(f'{number}. {kind}{topic} — {row["text"]}')
        if suggested:
            lines.append("Related wording · check the meaning — " + ", ".join(sorted(suggested)))
        for field, title in (("expected", "Success criterion"), ("constraints", "Conditions")):
            if row.get(field):
                lines.append(f"{title} — {row[field]}")
        if earlier:
            lines.append(f'Earlier report matched ({earlier["closed"]}) — {earlier["outcome"]}')
        lines.append(f'Current report ({row["closed"]}) · {rating} — {row["outcome"]}')
        if warning := rating_warning(row):
            lines.append(warning)
        choices.append(dict(number=number, selection=outcome_selection(snapshot_hash, row, number)))
    if not choices:
        lines.append("No matching rated decisions or trials on this page. Try another topic, date or observation.")
    else:
        lines.append("Which result do you mean? Choose by number to review its history or correct the current report.")
        if start + len(choices) < len(matches):
            lines.append(f"More results available. Ask for page {page + 1}.")
    return dict(saved=False, changes=[], choices=choices, page=page, total=len(matches), review_text="\n".join(lines))


def review_outcome(root, args, today, text):
    """Simulate the private correction against one snapshot. Commit only the reviewed projection."""
    if args.share:
        raise ValueError("Review outcome history locally. Share a corrected result separately.")

    def decline(message):
        if args.confirm:
            raise ValueError("Review the outcome again before approving a correction")
        return dict(saved=False, changes=[], review_text=message)

    request = text.strip()
    if "\n" in request or "\r" in request or len(request) > 16000 or SENSITIVE.search(request):
        return decline("Select one safe outcome request.")
    verb = OUTCOME_REVIEW.match(request)["verb"].lower()
    history = verb == "show"
    pattern = {"show": OUTCOME_HISTORY, "correct": OUTCOME_CHANGE}.get(verb)
    match = pattern.fullmatch(request) if pattern else None
    lookup = OUTCOME_LOOKUP.fullmatch(request) if not match and verb != "correct" else None
    match = lookup or match
    if not match or (verb == "correct" and not match["number"] and not match["old"]):
        return decline('Try “Find outcomes about sampling” or quote the exact action, for example '
                       '“Correct the outcome for ‘use a filter’ from passed to failed. Drift doubled.”')
    before, state = read_state(root)
    snapshot_hash = hashlib.sha256(before or b"").hexdigest()
    kind = (match["kind"] or "").lower()
    kinds = {kind} if kind else {"decision", "trial"}
    if not kind and not lookup and match["number"]:
        kinds.add("experience")
    candidates = [r for r in trial_records(state, args.project, today, [])
                  if r["state"] == "completed" and r.get("result") in ("pass", "fail") and r.get("closed")
                  and outcome_kind(r) in kinds]
    if lookup:
        if args.confirm or args.id:
            raise ValueError("Search privately before selecting an outcome")
        return outcome_choices(state, candidates, snapshot_hash, match["terms"] or "", int(match["page"] or 1),
                               related=bool(match["related"]))
    if match["number"]:
        candidates = [r for r in candidates if args.id == outcome_selection(snapshot_hash, r, int(match["number"]))]
        if len(candidates) != 1:
            return decline("That selection is unavailable or out of date. Find the outcome again before choosing.")
    else:
        if args.id:
            raise ValueError("Use a selection only with a numbered outcome")
        candidates = [r for r in candidates if r["text"] == match["action"][1:-1]
                      and (not match["topic"] or match["topic"][1:-1].casefold() == r.get("topic", "").casefold())
                      and (not match["date"] or match["date"] == r["closed"])]
        if len(candidates) != 1:
            if args.confirm:
                raise ValueError("Review a single current outcome before approval")
            return outcome_choices(state, candidates, snapshot_hash)
    target, = candidates
    key = target["id"]
    labels = {"pass": "passed", "fail": "failed", None: "unrated"}
    lines = ["Private outcome history. Nothing has been saved." if history else
             "This is a proposal. Nothing has been saved.", target["text"]]
    for field, title in (("topic", "Topic"), ("expected", "Success criterion"), ("constraints", "Conditions")):
        if target.get(field):
            lines.append(f"{title} — {target[field]}")
    if "confidence" in target:
        lines.append(f'Original forecast — {target["confidence"]:.1%}')

    def describe(row):
        return f'{row["closed"]} · {labels[row.get("result")]} — {row["outcome"]}'

    if history:
        if initial := state.get("initial_outcomes", {}).get(key):
            lines.append(describe(initial))
        lines.extend(describe(row) for row in state.get("outcome_history", {}).get(key, []))
    lines.append("Current report — " + describe(target))
    if warning := rating_warning(target):
        lines.append(warning)
    if history:
        return decline("\n".join(lines))

    result = "pass" if match["new"].lower() == "passed" else "fail"
    observation = match["observation"].strip()
    if review_lines(observation, []) != [(1, observation)]:
        return decline("Select one observation that is safe to save.")
    if ((match["old"] and match["old"].lower() != labels[target["result"]])
            or not target["created"] <= target["closed"] <= str(today)
            or not words(observation) or (result, observation) == (target["result"], target["outcome"])):
        return decline("Check the current rating, report date and revised observation. No change proposed.")

    # Work on the freshly decoded state only. Neither the preview nor the register's shared rows
    # carry the private history into a client or a later checkpoint.
    procedures = {r["id"]: (r.get("topic"), set(r["share"])) for r in state["items"]
                  if r["project"] == args.project and r.get("draft_id") and r["state"] in ("active", "pending")}
    readers = sorted(target["share"])
    old = {k: target[k] for k in ("closed", "outcome", "outcome_origin", "result")}
    state.setdefault("outcome_history", {}).setdefault(key, []).append(old)
    origin = "sha256=" + hashlib.sha256(text.encode()).hexdigest() + "#L1"
    complete_record(target, today, observation, result, origin)
    for event in state.get("feedback", []):
        if event["id"] == key:
            event["share"] = []
    order_new_ratings(state, [target])
    withdrawn = reconcile_procedures(state, args.project, today, corrected=key)
    lines.append("Corrected report — " + describe(target))
    if warning := rating_warning(target):
        lines.append(warning)
    lines.append("The new report counts once from today. Earlier reports stay in private history.")
    if readers:
        lines.append("Remove access for " + ", ".join(readers) + ". Share the correction separately.")
    for row in state["items"]:
        if row["id"] in procedures:
            topic, original = procedures[row["id"]]
            if row["id"] in withdrawn:
                lines.append(f"Approval will withdraw the {topic} procedure for every reader.")
            elif lost := sorted(original - set(row["share"])):
                lines.append(f"Remove access to the {topic} procedure for " + ", ".join(lost) + ".")
    lines.append("Approve this private correction?")
    rendered = "\n".join(lines)
    binding = [args.project, key, origin, rendered, withdrawn, snapshot_hash]
    digest = hashlib.sha256(json.dumps(binding).encode()).hexdigest()
    if not args.confirm:
        change = dict(key="1", kind="outcome_correction", corrects=key, result=result, text=observation)
        return dict(saved=False, preview=True, share=[], review_id=digest, changes=[change],
                    review_text=rendered, requires_approval=True, withdrawn=withdrawn)
    if args.accept != ["1"] or args.defer_key or args.review_id != digest:
        raise ValueError("Preview the current correction and approve it individually")
    with installation_lock(root):
        if read_state(root)[0] != before:
            raise ValueError("Changed outcome review. Request a new preview.")
        state["audit"].append(dict(at=datetime.now(UTC).isoformat(), project=args.project, ids=[key],
                                   action="correct-outcome", withdrawn=withdrawn, review_id=digest))
        remember_approval(state)
        save_register(root, before, state)
    return dict(saved=True, items=[target], withdrawn=withdrawn)


def wrap(root, args, today, report):
    if bool(args.file) == bool(args.text):
        raise ValueError("Select either --text or --file for a session review")
    if args.expires or args.details or args.due or args.kind or args.result:
        raise ValueError("Only project, audience, transcript and selection apply to wrap")
    text = args.text
    if args.file:
        if args.file.is_symlink() or not args.file.is_file():
            raise ValueError("Choose a regular file")
        with args.file.open("rb") as stream:
            text = stream.read(2**20 + 1).decode("utf-8-sig")
    if OUTCOME_REVIEW.match(text.strip()):
        return review_outcome(root, args, today, text)
    if args.id and not NUMBERED_REPORT.match(text.strip()):
        raise ValueError("Only numbered outcome reviews accept a selection")
    audience = sorted(set(args.share))

    def preview(state):
        known = current_items(state, args.project, today, audience=audience)
        if request := PROCEDURE_ADOPTION.fullmatch(text.strip()):
            if audience:
                raise ValueError("Review adoption privately and share separately after approval")
            return adoption_preview(root, state, args.project, today, request)
        if DECISION_REVIEW.match(text.strip()):
            if audience:
                raise ValueError("Review revised premises locally and share the replacement separately after approval")
            return decision_revision_preview(root, state, known, trial_records(state, args.project, today, audience),
                                             text.strip(), report)
        if any(pattern.match(text.strip()) for pattern in (CITATION_START, CLAIM_REVIEW, HUMAN_REVIEW, REVIEW_HISTORY)):
            if audience:
                raise ValueError("Review citations locally without changing the audience")
            return citation_preview(root, state, known, text.strip(), report, today)
        records = trial_records(state, args.project, today, audience)
        return review_session(text, args.project, audience, known, records, today=today, selection=args.id,
                              trial_check=lambda plan: trial_source_problem(root, state, records, plan))

    before, current = read_state(root)
    draft = preview(current)
    if not args.confirm:
        return draft
    keys = args.accept + args.defer_key
    if not args.review_id or not keys:
        raise ValueError("Preview first and confirm a --review-id and individual --accept or --defer-key choices")
    with installation_lock(root):
        old, state = read_state(root)
        if before != old or draft.get("review_id") != args.review_id or any(
            event.get("review_id") == args.review_id for event in state["audit"]
        ):
            raise ValueError("Changed or already applied review. Request a new preview.")
        selected = [r for r in draft["changes"] if r["key"] in keys]
        if len(selected) != len(keys):
            raise ValueError("Unknown or repeated selection")
        rows, additions = [], []
        for row in selected:
            if "citation_id" in row:
                if args.defer_key:
                    raise ValueError("Request a fresh citation review when ready to approve")
                target = next(r for r in state["items"] if r["id"] == row["citation_id"])
                if row.get("clear_history"):
                    state["claim_review_history"].pop(target["id"])
                    rows.append(target)
                    continue
                if evidence_version(root, row) != row["sha256"]:
                    raise ValueError("The original changed. Review the quotation again.")
                if "judgment" in row:
                    if row.get("keep_previous"):
                        history = state.setdefault("claim_review_history", {}).setdefault(target["id"], [])
                        history.append(state["claim_reviews"][target["id"]])
                    state.setdefault("claim_reviews", {})[target["id"]] = row["judgment"]
                    rows.append(target)
                    continue
                state.get("claim_reviews", {}).pop(target["id"], None)
                state.get("claim_review_history", {}).pop(target["id"], None)
                target.update(evidence=row["evidence"], quote=row["quote"])
                target.pop("locator", None)
                state.setdefault("source_pins", {})[target["id"]] = row["sha256"]
                rows.append(target)
                continue
            origin = "sha256=" + draft["source"] + line_origin(row)
            if "updates" in row:
                if row["key"] in args.defer_key:
                    raise ValueError("Leave the change unselected to keep the commitment as it is")
                target = next(r for r in state["items"] if r["id"] == row["updates"])
                if row["operation"] == "complete":
                    complete_record(target, today, "Marked done", None, origin)
                else:
                    target["due"] = target["deferred_until"] = row["due"]
                rows.append(target)
                continue
            if "completes" in row:
                if row["key"] in args.defer_key:
                    raise ValueError("Leave the outcome unselected to keep the record open")
                target = next(r for r in state["items"] if r["id"] == row["completes"])
                if "previous_close" in row:
                    if (target["state"] != "completed" or target.get("result") in ("pass", "fail")
                            or target["closed"] > str(today) or target["closed"] < target["created"]):
                        raise ValueError("Review the original unrated record and its dates again")
                    state.setdefault("initial_outcomes", {})[target["id"]] = {
                        key: target[key] for key in ("closed", "outcome", "outcome_origin") if key in target}
                complete_record(target, today, row["text"], row["result"], origin)
                rows.append(target)
                continue
            item = dict(id=uuid.uuid4().hex[:16], project=args.project, created=str(today),
                        kind=row["kind"], text=row["text"], origin=origin, share=audience,
                        state="pending" if row["key"] in args.defer_key else "active")
            rows.append(item)
            additions.append(item)
        for source, saved in zip(selected, rows, strict=True):
            if source.get("draft_id"):
                if args.defer_key or any(source_version(root, path) != ("present", digest)
                                         for path, digest in source["checked_sources"].items()):
                    raise ValueError("Review the current procedure and original evidence again before approval")
                saved.update({k: source[k] for k in ("topic", "draft_id", "trial_id", "replaces") if k in source})
                approve_procedure(eligible_experience(state, args.project, today), saved)
            if source.get("retrospective"):
                if source["key"] in args.defer_key:
                    raise ValueError("Leave a past result unselected to review it later")
                if past_work_conflict(eligible_experience(state, args.project, today), source):
                    raise ValueError("Review this past experience locally before recording it")
                saved.update(topic=source["topic"], retrospective=True)
                if "constraints" in source:
                    saved["constraints"] = source["constraints"]
                complete_record(saved, today, source["outcome"], source["result"], saved["origin"])
            if source.get("new_reminder"):
                if any(r["kind"] == "intention" and r["project"] == args.project
                       and r["state"] in ("active", "pending") and (not r.get("expires") or r["expires"] > str(today))
                       and commitment_key(r["text"]) == commitment_key(source["text"]) for r in state["items"]):
                    raise ValueError("Review the commitment locally before creating a reminder.")
                saved["due"] = source["due"]
            if source["kind"] == "decision" and "expected" in source:
                saved.update({key: source[key] for key in ("topic", "confidence", "expected", "constraints", "due") if key in source})
            if "tests_draft" in source:
                saved.update({key: source[key] for key in ("topic", "tests_draft", "expected", "constraints") if key in source})
            if "supersedes" in source:
                if "checked_sources" in source:
                    sources = source["checked_sources"]
                    # A withdrawn original must still be missing, not merely unreadable.
                    if args.defer_key or any(source_version(root, path) != ("present" if digest else "missing", digest)
                                             for path, digest in sources.items()):
                        raise ValueError("Review the revision and original again when ready to approve")
                    saved.update({key: source[key] for key in ("assumptions", "constraints", "evidence", "quote") if key in source})
                    if source["kind"] == "claim":
                        state.setdefault("source_pins", {})[saved["id"]] = sources[saved["evidence"].partition("#")[0]]
                saved.update({key: source[key] for key in ("supersedes", "topic", "expires", "due") if key in source})
                if saved["state"] == "active":
                    original = next(r for r in state["items"] if r["id"] == saved["supersedes"])
                    original["state"] = "superseded"
            if "summary_keys" in source:
                refs = [entry["id"] for part, entry in zip(selected, rows, strict=True)
                        if part["key"] in source["summary_keys"] and entry["state"] == "active"]
                if not refs:
                    raise ValueError("Accept at least one checkpoint item or omit the generated checkpoint")
                saved.update(text="Linked session checkpoint", summary_ids=refs)
        state["items"].extend(additions)
        order_new_ratings(state, rows)
        for saved in additions:
            if "tests_draft" in saved:
                check_trial_access(root, state, saved, today)
        withdrawn = []
        if any("completes" in row or row.get("retrospective") for row in selected):
            withdrawn = reconcile_procedures(state, args.project, today)
        checkpoint_originals(root, state, rows, today)
        action = "revise-citation" if "citation_id" in selected[0] else "wrap"
        if "judgment" in selected[0]:
            action = "review-claim"
        if selected[0].get("clear_history"):
            action = "clear-review-history"
        state["audit"].append(dict(at=datetime.now(UTC).isoformat(), project=args.project, withdrawn=withdrawn,
                                   action=action, review_id=args.review_id, ids=[r["id"] for r in rows]))
        positions = dict(accepted=[], deferred=[], skipped=[])
        for number, change in enumerate(draft["changes"], 1):
            choice = "accepted" if change["key"] in args.accept else "deferred" if change["key"] in args.defer_key else "skipped"
            positions[choice].append(number)
        remember_approval(state, positions)
        save_register(root, old, state)
        return dict(items=rows, saved=True, withdrawn=withdrawn)


def approval_fingerprints(state, event, choices):
    """Bind the saved records and their auxiliary evidence without duplicating any wording."""
    selected = set(event["ids"])
    evidence = ("source_pins", "checkpoint_sources", "claim_reviews", "claim_review_history",
                "initial_outcomes", "outcome_history")
    project, reviewed = [], []
    for row in state["items"]:
        if row["project"] != event["project"]:
            continue
        key = row["id"]
        entry = [row, {name: state[name][key] for name in evidence if key in state.get(name, {})}]
        project.append(entry)
        if key in selected:
            reviewed.append(entry)

    def digest(records):
        value = json.dumps([event, choices, records], sort_keys=True, ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(value.encode()).hexdigest()

    return digest(reviewed), digest(project)


def remember_approval(state, positions=None):
    event = state["audit"][-1]
    if positions is None:
        positions = dict(accepted=list(range(1, len(event["ids"]) + 1)), deferred=[], skipped=[])
    if len(positions["accepted"]) + len(positions["deferred"]) != len(event["ids"]):
        raise ValueError("The saved items do not match the selection. Review the changes again.")
    reviewed, project = approval_fingerprints(state, event, positions)
    state.setdefault("approval_receipts", {})[event["project"]] = dict(
        positions=positions, reviewed=reviewed, project=project)


def check_approval(state, project, review_id=None):
    """Compare a freshly read register with the latest local approval, never expose item text."""
    receipt = state.get("approval_receipts", {}).get(project)
    event = next((e for e in reversed(state["audit"]) if e["project"] == project
                  and (e.get("review_id") or e.get("action") in ("approve", "checkpoint"))), None)
    if (not receipt or not event or not isinstance(event.get("at"), str)
            or not isinstance(event.get("ids"), list) or not all(isinstance(k, str) for k in event["ids"])):
        return dict(saved=False, approval_status="unavailable",
                    progress_text="No checkable approval receipt for this project. Review the current records locally.")
    positions = receipt["positions"]
    reviewed, whole = approval_fingerprints(state, event, positions)
    if reviewed != receipt["reviewed"]:
        return dict(saved=False, approval_status="changed", progress_text=(
            "The reviewed records or approval details differ from the receipt. Check later edits before relying on them."))
    if review_id is not None and review_id != event.get("review_id"):
        return dict(saved=False, approval_status="unavailable",
                    progress_text="The latest receipt does not identify that preview. Check the original review locally.")
    status = "unchanged" if whole == receipt["project"] else "project_changed"
    message = ("The project records also match." if status == "unchanged" else
               "Other project records have changed. Check later additions or edits.")
    choices = {name: len(numbers) for name, numbers in positions.items()}
    details = []
    for name in ("accepted", "deferred", "skipped"):
        numbers = positions[name]
        shown = ", ".join(map(str, numbers[:20])) + (", …" if len(numbers) > 20 else "")
        details.append(f"{len(numbers)} {name}" + (f" ({shown})" if numbers else ""))
    return dict(saved=False, approval_status=status, choices=choices, positions=positions,
                numbered_review=bool(event.get("review_id")), preview_verified=review_id is not None, progress_text=(
        f'Last approval on {event["at"][:10]} by review number — {", ".join(details)}. '
        f'The reviewed records still match the save receipt. {message} '
        "This checks stored records only. Review the choices against what you intended."))


def save_register(root, old, state):
    text = json.dumps(state, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    replace_group(root, {STATE: text}, expected={STATE: snapshot(old)})


def edit(root, args, today, report):
    if not args.confirm and args.action not in ("distill", "propose", "wrap"):
        raise ValueError("Review the change and pass --confirm to save")
    if not (root / "rules").is_dir() or not (root / "wiki/log.md").is_file():
        raise ValueError("Choose an initialized vault")
    for client in args.share:
        label(client)
    if args.action == "wrap":
        return wrap(root, args, today, report)
    if not args.confirm:
        _, state = read_state(root)
        return dict(preview=True, items=proposed_records(args, state, today))
    with installation_lock(root):
        old, state = read_state(root)
        if args.action in ("checkpoint", "distill", "propose"):
            rows = proposed_records(args, state, today)
            if not rows:
                return dict(items=[], saved=False)
            state["items"].extend(rows)
        else:
            rows = transition(root, args, state, today)
        if args.action in ("checkpoint", "approve"):
            checkpoint_originals(root, state, rows, today)
        if args.action in ("propose", "correct", "approve"):
            for row in rows:
                digest = evidence_version(root, row)
                expected = state.get("source_pins", {}).get(row["id"])
                if args.action == "correct" and "evidence" not in args.details:
                    expected = state.get("source_pins", {}).get(row["supersedes"])
                if expected and expected != digest:
                    raise ValueError("Cited source changed or is unavailable. Review the evidence and propose again.")
                if digest:
                    state.setdefault("source_pins", {})[row["id"]] = digest
        if args.action == "approve" and rows[0].get("draft_id"):
            visible = current_items(state, args.project, today)
            if any(evidence_alerts({}, visible, {rows[0]["id"]}, handoff_checks(root, state))):
                raise ValueError("Review changed, missing or unchecked sources before adopting this procedure")
        withdrawn = []
        if args.action in ("share", "forget", "complete", "approve"):
            withdrawn = reconcile_procedures(state, args.project, today, args.id if args.action == "forget" else None)
        state["audit"].append(dict(at=datetime.now(UTC).isoformat(), project=args.project,
                                   action=args.action, ids=list(dict.fromkeys(r["id"] for r in rows)), withdrawn=withdrawn))
        if args.action in ("approve", "checkpoint"):
            remember_approval(state)
        elif args.action == "forget":
            state.get("approval_receipts", {}).pop(args.project, None)
        save_register(root, old, state)
        return dict(items=rows, saved=True, withdrawn=withdrawn)
