"""Read-only project context. Also embedded in the isolated MCP server."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, defaultdict, deque
from datetime import date, timedelta
import hashlib
import http.client
import os
import json
import math
from pathlib import Path
import re
import sqlite3

from assistant_practice import open_trials, procedure_conditions, procedure_drafts, procedure_reviews, supported_procedure, unrated_trials, rating_reviews
from assistant_practice import matching_drafts, reuse_request
from assistant_progress import TIME_RATINGS, prerequisite_met
from session_work import COUNT_WORDS, KINDS, decision_selection, schedule_request, compare_handoff
from session_work import BRIEFING_PAGE, FEEDBACK_CHOICES, SUMMARY_KINDS, summary_text, assemble, briefing_mode, decision_conflicts, extract_candidates, investigations, mistake_warning, record_line, session_review, trace_support, words
from session_work import challenge_statement, comparison_statement
from session_work import RECOVERY_RATINGS, recovery_match, recovery_request, reminder_feedback, reminder_history, adapt_reminders
from assistant_reasoning import passage_reason, quotation_issue
from wiki_references import parse_sources, read_frontmatter, reference_targets

STATE = "rules/assistant.json"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def label(value):
    if not isinstance(value, str) or not SLUG.fullmatch(value) or len(value) > 80:
        raise ValueError("Use a short lowercase project or client name with hyphens")
    return value


def distinct_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field in assistant data")
    return result


def read_state(root):
    path = root / STATE
    if path.is_symlink() or path.parent.is_junction() or path.parent.is_symlink() or path.resolve() != path:
        raise ValueError("Linked assistant state")
    if not path.exists():
        return None, dict(version=1, items=[], audit=[])
    data = path.read_bytes()
    state = json.loads(data, object_pairs_hook=distinct_fields)
    if (not isinstance(state, dict) or state.get("version") != 1 or
            not isinstance(state.get("items"), list) or not isinstance(state.get("audit"), list)):
        raise ValueError("Unknown assistant data version or structure")
    ids = set()
    for item in state["items"]:
        if (not isinstance(item, dict) or not all(isinstance(item.get(k), str)
                for k in ("id", "project", "kind", "text", "origin", "state", "created")) or
                item["id"] in ids or item["kind"] not in KINDS or not isinstance(item.get("share"), list)):
            raise ValueError("Invalid assistant record")
        label(item["project"])
        for client in item["share"]:
            label(client)
        if item["state"] not in ("active", "pending", "completed", "dismissed", "rejected", "superseded"):
            raise ValueError("Invalid assistant state")
        for k in ("created", "due", "expires", "closed", "deferred_until"):
            if k in item and (not isinstance(item[k], str) or date.fromisoformat(item[k]).isoformat() != item[k]):
                raise ValueError("Invalid assistant date")
        if not isinstance(item.get("attempts", []), list) or any(
                not isinstance(a, dict) or type(a.get("success")) is not bool for a in item.get("attempts", [])):
            raise ValueError("Invalid recall history")
        for attempt in item.get("attempts", []):
            if "date" in attempt and (not isinstance(attempt["date"], str)
                                      or date.fromisoformat(attempt["date"]).isoformat() != attempt["date"]):
                raise ValueError("Invalid recall date")
        if type(item.get("interval", 0)) is not int or not 0 <= item.get("interval", 0) <= 180:
            raise ValueError("Invalid recall interval")
        if any(not isinstance(item.get(k, ""), str) for k in ("evidence", "supersedes", "assumptions", "prerequisite", "quote", "locator", "topic", "position", "outcome", "outcome_origin")):
            raise ValueError("Invalid record references")
        if item["state"] == "completed" and not {"outcome", "outcome_origin"} <= item.keys():
            raise ValueError("Incomplete recorded outcome")
        if "confidence" in item and (type(item["confidence"]) not in (int, float) or not 0 <= item["confidence"] <= 1):
            raise ValueError("Invalid decision confidence")
        if ({"procedure_sources", "procedure_conditions", "trial_draft_unavailable"} & item.keys()
                or any(not isinstance(item.get(key, ""), str)
                for key in ("trial_id", "draft_id", "replaces", "tests_draft", "constraints", "expected"))):
            raise ValueError("Invalid procedure metadata")
        if "summary_ids" in item and (item["kind"] != "checkpoint" or not isinstance(item["summary_ids"], list)
                                      or not all(isinstance(key, str) for key in item["summary_ids"])):
            raise ValueError("Invalid checkpoint references")
        ids.add(item["id"])
    if any(not isinstance(e, dict) or "project" not in e for e in state["audit"]):
        raise ValueError("Invalid audit history")
    receipts = state.get("approval_receipts", {})
    if not isinstance(receipts, dict):
        raise ValueError("Invalid approval receipts")
    for project, receipt in receipts.items():
        label(project)
        if (not isinstance(receipt, dict) or set(receipt) != {"positions", "project", "reviewed"}
                or not isinstance(receipt["positions"], dict)
                or set(receipt["positions"]) != {"accepted", "deferred", "skipped"}
                or any(not isinstance(group, list) or any(type(n) is not int or n < 1 for n in group)
                       for group in receipt["positions"].values())
                or any(not isinstance(receipt[k], str) or not re.fullmatch("[a-f0-9]{64}", receipt[k])
                       for k in ("project", "reviewed"))):
            raise ValueError("Invalid approval receipt")
    pins = state.get("source_pins", {})
    if not isinstance(pins, dict) or any(k not in ids or not isinstance(v, str)
                                         or not re.fullmatch("[a-f0-9]{64}", v) for k, v in pins.items()):
        raise ValueError("Invalid source version")
    snapshots = state.get("checkpoint_sources", {})
    owners = {r["id"]: r["project"] for r in state["items"]}
    anchors = {r["id"] for r in state["items"] if r["kind"] == "checkpoint"}
    if not isinstance(snapshots, dict):
        raise ValueError("Invalid checkpoint sources")
    for anchor, sources in snapshots.items():
        if anchor not in anchors or not isinstance(sources, dict):
            raise ValueError("Invalid checkpoint source owner")
        for key, versions in sources.items():
            if owners.get(key) != owners[anchor] or not isinstance(versions, dict) or any(
                    not re.fullmatch("[a-f0-9]{64}", token) or not isinstance(value, str)
                    or not re.fullmatch("missing|[a-f0-9]{64}", value) for token, value in versions.items()):
                raise ValueError("Invalid checkpoint source version")
    initial = state.get("initial_outcomes", {})
    if not isinstance(initial, dict):
        raise ValueError("Invalid earlier observations")
    history = state.get("outcome_history", {})
    if not isinstance(history, dict):
        raise ValueError("Invalid outcome history")
    if initial or history:
        rated = {r["id"]: r for r in state["items"]
                 if r["kind"] in ("decision", "experience")
                 and r["state"] == "completed" and r.get("result") in ("pass", "fail")}
        for key, earlier in initial.items():
            if (key not in rated or (rated[key]["kind"] == "experience" and not rated[key].get("tests_draft"))
                    or not isinstance(earlier, dict) or not {"closed", "outcome"} <= earlier.keys()
                    or earlier.keys() - {"closed", "outcome", "outcome_origin"}
                    or not all(isinstance(v, str) for v in earlier.values())
                    or not rated[key]["created"] <= earlier["closed"] <= rated[key]["closed"]
                    or date.fromisoformat(earlier["closed"]).isoformat() != earlier["closed"]):
                raise ValueError("Invalid earlier observation")
        for key, entries in history.items():
            if key not in rated or not isinstance(entries, list) or not entries:
                raise ValueError("Invalid outcome history")
            previous = initial.get(key, {}).get("closed", rated[key]["created"])
            for entry in entries:
                if (not isinstance(entry, dict) or set(entry) != {"result", "outcome", "closed", "outcome_origin"}
                        or not all(isinstance(v, str) for v in entry.values())
                        or entry["result"] not in ("pass", "fail") or not entry["outcome"].strip()
                        or not previous <= entry["closed"] <= rated[key].get("closed", "")
                        or date.fromisoformat(entry["closed"]).isoformat() != entry["closed"]):
                    raise ValueError("Invalid prior rated outcome")
                previous = entry["closed"]
    reviews = state.get("claim_reviews", {})
    claims = {r["id"] for r in state["items"] if r["kind"] == "claim"}
    history = state.get("claim_review_history", {})
    if not isinstance(reviews, dict) or not isinstance(history, dict) or not history.keys() <= reviews.keys():
        raise ValueError("Invalid claim reviews")
    for key, latest in reviews.items():
        earlier = history.get(key, [])
        if not isinstance(earlier, list):
            raise ValueError("Invalid claim review history")
        for review in [latest, *earlier]:
            if (key not in claims or not isinstance(review, dict) or set(review) != {"binding", "verdict", "date", "reason"}
                    or not all(isinstance(v, str) for v in review.values())
                    or not re.fullmatch("[a-f0-9]{64}", review["binding"])
                    or review["verdict"] not in ("supports", "opposes", "insufficient")
                    or not review["reason"].strip() or len(review["reason"]) > 2000):
                raise ValueError("Invalid claim review")
            date.fromisoformat(review["date"])
    feedback = state.get("feedback", [])
    if not isinstance(feedback, list):
        raise ValueError("Invalid reminder history")
    for event in feedback:
        if (not isinstance(event, dict) or event.get("rating") not in FEEDBACK_CHOICES
                or not isinstance(event.get("share"), list) or not isinstance(event.get("id"), str)
                or not isinstance(event.get("date"), str) or not isinstance(event.get("cue", ""), str)
                or (event["rating"] in TIME_RATINGS and (type(event.get("minutes")) is not int
                                                        or not 0 <= event["minutes"] <= 1440))
                or (event["rating"] in RECOVERY_RATINGS and (not isinstance(event.get("passage"), str)
                    or not re.fullmatch("[a-f0-9]{64}", event["passage"])))
                or date.fromisoformat(event["date"]).isoformat() != event["date"]):
            raise ValueError("Invalid reminder feedback")
        label(event.get("project"))
        for client in event["share"]:
            label(client)
    return data, state


def current_items(state, project, today, client=None, *, audience=()):
    """Resolve generated checkpoints only after applying the reader's permissions."""
    visible = {r["id"]: r for r in state["items"] if r["project"] == project and r["state"] == "active"
               and r.get("deferred_until", "") <= str(today)
               and (not client or client in r["share"]) and all(c in r["share"] for c in audience)
               and (not r.get("expires") or date.fromisoformat(r["expires"]) > today)}
    result = []
    drafts = None
    for r in visible.values():
        trial = r["kind"] == "experience" and bool(r.get("tests_draft"))
        if trial or (r["kind"] == "procedure" and r.get("draft_id")):
            if drafts is None:
                records = [item for item in state["items"] if item["project"] == project
                           and item.get("deferred_until", "") <= str(today)
                           and (not item.get("expires") or item["expires"] > str(today))
                           and (not client or client in item["share"]) and all(c in item["share"] for c in audience)]
                drafts = procedure_drafts(records)
                by_draft = {d["draft_id"]: d for d in drafts}
            draft = by_draft.get(r["tests_draft"]) if trial else supported_procedure(r, drafts)
            if not draft:
                if trial:
                    # Retain the plan so the user can report its outcome even after losing support.
                    result.append(dict(r, trial_draft_unavailable=True))
                continue
            support = {e["id"] for e in draft["examples"] + draft["exceptions"]}
            if not trial:
                support.add(r["trial_id"])
            if not trial and (conditions := procedure_conditions(records, support)):
                by_id = {e["id"]: e for e in records if e["id"] in support}
                for condition in conditions:
                    example = by_id[condition["source"]]
                    condition.update(task=example["text"], result=example["result"])
                r = dict(r, procedure_conditions=conditions)
            citations = []
            for example in records:
                if example["id"] not in support:
                    continue
                citation = dict(id=example["id"], evidence=example.get("evidence", ""))
                # Never copy hidden identifiers or free-form assumptions into a reader's view.
                links = {ref.strip() for field in ("assumptions", "prerequisite")
                         for ref in example.get(field, "").split(",")
                         if re.fullmatch("[a-f0-9]{16}", ref.strip())}
                if links:
                    citation["links"] = sorted(links.intersection(visible))
                    if links.difference(visible):
                        citation["unchecked"] = True
                if citation["evidence"] or links:
                    citations.append(citation)
            if citations:
                r = dict(r, procedure_sources=citations)
        if "summary_ids" in r:
            parts = [visible[key] for key in r["summary_ids"] if key in visible
                     and visible[key]["kind"] in SUMMARY_KINDS]
            if not parts:
                continue
            r = dict(r, text=summary_text(parts), summary_ids=[part["id"] for part in parts])
        elif r["kind"] == "checkpoint" and re.fullmatch(r"sha256=[a-f0-9]{64}#summary", r.get("origin", "")):
            # Older previews copied unselected lines. Keep the original for local review only.
            continue
        result.append(r)
    return result


def page_scope(name, meta):
    return label(meta.get("project", Path(name).stem if name.startswith("wiki/projects/") else "general"))


def permitted(name, text, project, client=None, *, historical=False):
    try:
        fields, _, _ = read_frontmatter(text)
    except ValueError:
        # Keep legacy plain pages and broken citations searchable only without policy fields.
        policy = re.search(r"(?im)^\s*(?:project|sensitivity|clients)\b", text)
        return (not historical and project == "general" and not policy and not name.startswith("wiki/projects/")
                and not re.search(r"(?im)^\s*status:\s*[\x22\x27]?(?:archived|superseded)\b", text))
    meta = {k: (v or "").strip("'\"") for k, v in fields.items()}
    statuses = [v.partition("#")[0].strip(" '\"").casefold() for k, v in meta.items() if k.strip().casefold() == "status"]
    if len(statuses) > 1 or historical != any(s in ("archived", "superseded") for s in statuses):
        return False
    if any(k.casefold() in ("project", "sensitivity", "clients") and k != k.casefold() for k in meta):
        return False
    try:
        scope = page_scope(name, meta)
    except ValueError:
        return False
    if meta.get("sensitivity", "normal") != "normal" or scope != project:
        return False
    clients = [s.strip(" '\"") for s in meta.get("clients", "").strip("[]").split(",")]
    if client and "clients" in meta and (client == "unconfigured" or client not in clients):
        return False
    return True


def scoped_pages(root, project, client=None, *, previous=None, workers=None, historical=False):
    """Read bytes on every request so even same-size policy edits take effect."""
    wiki = root / "wiki"
    if wiki.is_symlink() or wiki.is_junction():
        raise ValueError("Linked wiki")
    files = []
    for directory, folders, names in wiki.walk():
        folders[:] = [n for n in sorted(folders) if not (directory / n).is_junction()
                      and not (directory / n).is_symlink()]
        for filename in sorted(names):
            path = directory / filename
            if path.suffix.lower() == ".md":
                name = path.relative_to(root).as_posix()
                if name not in ("wiki/log.md", "wiki/index.md"):
                    files.append((name, path))

    def read_page(entry):
        name, path = entry
        if path.is_symlink() or not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
        if not permitted(name, text, project, client, historical=historical):
            return None
        digest = hashlib.sha256(text.encode()).hexdigest()
        if previous and name in previous and previous[name]["digest"] == digest:
            return name, previous[name]
        try:
            fields, sources, remaining = read_frontmatter(text)
        except ValueError:
            fields, sources, remaining = {}, [], text
        meta = {k: (v or "").strip("'\"") for k, v in fields.items()}
        refs = {key for _, key in reference_targets(sources, remaining, lambda *_: None)}
        body = text.partition("\n---\n")[2] if fields else text
        title = meta.get("title", path.stem)
        terms = words(" ".join([title, meta.get("tags", ""), meta.get("aliases", ""), body]))
        return name, dict(title=title, body=body, refs=sorted(refs), meta=meta, terms=terms, digest=digest,
                          declared_sources=sources)

    if workers is None:
        workers = 1 if previous else 8
    if len(files) < 32 or workers == 1:
        return dict(filter(None, map(read_page, files)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(filter(None, pool.map(read_page, files, buffersize=workers*2)))


def resolve_recovery(root, project, items, token, client=None):
    """Check the visible checkpoint and the current note version without logging reads."""
    checkpoint = next((r for r in reversed(items) if r["kind"] == "checkpoint"), None)
    if not checkpoint or not re.fullmatch("[0-9a-f]{64}", token or ""):
        return
    pages = scoped_pages(root, project, client)
    excluded = {name for name in pages if name.startswith("wiki/projects/")}
    # Permit correcting a rating even after a suggestion was muted.
    match = recovery_match(checkpoint, pages, excluded)
    if match and match[3] == token:
        return dict(id=checkpoint["id"], source=match[0], passage=match[1], line=match[2])


def topic_suggestions(root, state, project, current, today, client, key, cue, source_checks):
    """Compare the actual suggestion lists without running model-based query expansion."""
    proposed = [dict(r, cue=cue) if r["id"] == key else r for r in current]
    pages = scoped_pages(root, project, client)
    hits = rank_pages(pages, cue, today, expand=False)

    def shown(rows):
        check = source_checks(root, state) if source_checks else None
        result = package(project, pages, rows, cue, 4000, today, ranked=hits, check_source=check)
        return any(r["id"] == key for r in result["reminders"]), result.get("context_status")

    before, status = shown(current)
    after, _ = shown(proposed)
    return before, after, status


def preview_topic(root, state, project, items, today, client, preview, source_checks):
    """Replay the proposed cue only for the current reader."""
    key, cue = preview["target"]["id"], preview["cue"]
    events = reminder_history(state, project, items, client, as_of=today)
    current = adapt_reminders(items, events)
    target = next(r for r in current if r["id"] == key)
    before = after = False
    if target.get("reminder_rating") == "irrelevant":
        effect, message = "muted", "This reminder is muted. Changing the topic will leave it muted."
    elif target.get("due", target.get("created", "")) > str(today):
        effect, message = "future", "This reminder is not due yet. Changing the topic will leave its date unchanged."
    else:
        before, after, status = topic_suggestions(root, state, project, current, today, client, key, cue, source_checks)
        if status in ("ambiguous_name", "unavailable_note"):
            effect, message = "unclear", "This topic looks like a note request. Try a different topic."
        elif before and after:
            effect, message = "already_visible", "This reminder already appears for this topic."
        elif after:
            effect, message = "added", "This reminder would appear among the first five suggestions for this topic."
        else:
            effect, message = "outside_top_five", "This reminder would fall outside the first five suggestions."
    if target.get("cue") and target["cue"] != cue:
        message += " Approval would replace the previous topic for this reader."
    message += " This preview uses today's visible items and the topic alone. Nothing has been saved."
    return dict(preview, topic_effect=dict(current=before, proposed=after, status=effect), preview_text=message)


def feedback_report(root, state, project, items, today, query, key, client=None, *, source_checks=None):
    rating = recovery_request(query)
    if not rating:
        events = reminder_history(state, project, items, client)
        result = reminder_feedback(items, [e for e in events if e["date"] <= str(today)], query, key)
        if result.get("rating") == "topic" and "cue" in result:
            return preview_topic(root, state, project, items, today, client, result, source_checks)
        return result
    if rating == "passage_summary":
        events = reminder_history(state, project, items, client, as_of=today)
        latest = {e["passage"]: e for e in events if e["rating"] in RECOVERY_RATINGS}
        helped = sum(e["rating"] == "passage_helped" for e in latest.values())
        checkpoints = len({e["id"] for e in latest.values()})
        days = [e["date"] for e in latest.values()]
        line = (f"You rated {helped} of {len(latest)} extra passages helpful. "
                f"Checkpoints covered — {checkpoints}. Ratings from {min(days)} through {max(days)}."
                if latest else "No visible ratings for extra passages. Helpfulness is unknown.")
        return dict(saved=False, rated=len(latest), helpful=helped, checkpoints=checkpoints,
                    progress_text=line + " Only the latest visible rating per suggestion counts. Unrated passages are unknown.")
    target = resolve_recovery(root, project, items, key, client)
    if not target:
        return dict(saved=False, preview=True, progress_text="I couldn't verify that passage. Ask to resume again before rating it.")
    effect = ("Mark this passage helpful and allow it again." if rating == "passage_helped"
              else "Mark this passage unhelpful and hide this version for this checkpoint.")
    return dict(saved=False, preview=True, rating=rating, target=target, recovery_key=key,
                progress_text=f"{target['source']}\n{target['passage']}\n{effect} Confirm the passage and readers. Nothing saved.")


def graph_links(pages):
    links = defaultdict(set)
    aliases = defaultdict(set)
    for name in pages:
        aliases[Path(name).stem].add(name)
    for name, page in pages.items():
        for ref in page["refs"]:
            target = ref if ref in pages else ref + ".md"
            hits = aliases.get(ref.removesuffix(".md"), set())
            if target not in pages and len(hits) == 1:
                target = next(iter(hits))
            if target in pages:
                links[name].add(target)
    return links


def downstream(reverse, source):
    return dependents_of(reverse, reverse[source])


def dependents_of(reverse, direct):
    affected, todo = set(direct), list(direct)
    while todo:
        for other in reverse[todo.pop()] - affected:
            affected.add(other)
            todo.append(other)
    return affected


def evidence_graph(pages, items):
    """Use the same visible record, wiki and source links for warnings and their explanations."""
    edges = graph_links(pages)
    for name, page in pages.items():
        edges[name].update(ref.partition("#")[0] for ref in page["refs"] if ref.startswith(("raw/", "inbox/")))
    for item in items:
        edges.setdefault(item["id"], set())
        for source in item.get("procedure_sources", []):
            edges[item["id"]].add(source["id"])
            edges[source["id"]].update(ref.strip().partition("#")[0] for ref in source["evidence"].split(",") if ref.strip())
            edges[source["id"]].update(source.get("links", ()))
            if source.get("unchecked"):
                edges[source["id"]].add("unavailable/" + source["id"])
        for field in ("evidence", "assumptions", "prerequisite"):
            for ref in item.get(field, "").split(","):
                key = ref.strip().partition("#")[0]
                if key:
                    edges[item["id"]].add(key)
    return edges


def source_impact(pages, items, roots=None, *, passage_issues=None, baseline=None, checkpoint_tokens=None):
    """Trace only visible dependencies, including cycles and cross-note references."""
    edges = evidence_graph(pages, items)
    reverse, sources = defaultdict(set), set()
    pending, visited = list(edges if roots is None else roots), set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        if checkpoint_tokens is not None and name in pages:
            sources.add(name)
            # A previously reachable note may now be outside the current scope.
            for ref in pages[name]["refs"]:
                if ref.startswith("wiki/") and ref not in pages and ref + ".md" not in pages:
                    sources.add(ref)
                    reverse[ref].add(name)
        for target in edges.get(name, ()):
            reverse[target].add(name)
            if target.startswith(("raw/", "inbox/")):
                sources.add(target)
            elif target in edges:
                pending.append(target)
            elif re.fullmatch("[a-f0-9]{16}", target) or target.startswith(("wiki/", "unavailable/")):
                sources.add(target)
    for key, issue in (passage_issues or {}).items():
        if key in visited:
            yield dict(path=issue["path"], direct=[key], affected=sorted({key} | downstream(reverse, key)),
                       passage_status=issue["status"])
    notes_left, originals_left = 32, 16
    ordered = sorted(sources)
    if checkpoint_tokens:
        # New links must not displace previously tracked evidence under either limit.
        ordered.sort(key=lambda name: hashlib.sha256(name.encode()).hexdigest() not in checkpoint_tokens)
    for source in ordered:
        path = source if source.startswith(("raw/", "inbox/")) else None
        if checkpoint_tokens is not None:
            # Count excess or unavailable sources without tracing the graph again for each one.
            if source in pages and notes_left:
                notes_left -= 1
            elif source.startswith("raw/") and originals_left:
                originals_left -= 1
            else:
                yield dict(path=None, direct=[], affected=[])
                continue
            # Attach fingerprints to the citing records, never to a page name in the register.
            direct, seen, pending = set(), set(), list(reverse[source])
            while pending:
                key = pending.pop()
                if key in seen:
                    continue
                seen.add(key)
                if key in pages:
                    pending.extend(reverse[key])
                else:
                    direct.add(key)
            yield dict(path=source, direct=sorted(direct),
                       affected=sorted(dependents_of(reverse, direct)))
            continue
        # A single file may support records approved against different revisions.
        # Keep the digest private and traverse only the edges for each revision.
        groups = defaultdict(list)
        for key in sorted(reverse[source]):
            groups[baseline(path, key) if baseline and path else None].append(key)
        for direct in groups.values():
            yield dict(path=path, direct=direct, affected=sorted(dependents_of(reverse, direct)))


def passage_alert(impact, issues):
    status = impact["passage_status"]
    if status == "interpretation":
        return dict(**impact, state="needs review", reason=issues[impact["direct"][0]]["reason"])
    return dict(**impact, state="disputed" if status == "disputed" else "unchecked")


def evidence_alerts(pages, items, roots=None, check_source=None):
    shared = {} if check_source else {r["id"]: r for r in items if r["kind"] == "claim" and r.get("quote")}
    issues = {}
    for impact in source_impact(pages, items, roots, baseline=getattr(check_source, "baseline", None)):
        if impact["path"] is None:
            yield dict(**impact, state="unchecked", reason="Linked knowledge is unavailable. Recheck the decision.")
            continue
        for key in impact["direct"]:
            item = shared.get(key)
            if item and item.get("evidence", "").partition("#")[0] == impact["path"]:
                if issue := quotation_issue(item, impact["path"]):
                    issues[key] = issue
        status = check_source(impact) if check_source else "unchecked"
        if isinstance(status, tuple):
            status, passages = status
            issues.update(passages)
        if status != "unchanged":
            yield dict(**impact, state=status)
    if issues:
        for impact in source_impact(pages, items, roots, passage_issues=issues):
            if "passage_status" in impact:
                yield passage_alert(impact, issues)


def warning_report(pages, items, scope, alerts, local=None, *, explain_revision=None):
    """Explain current evidence risks along visible links without running a model."""
    records = {r["id"]: r for r in items}
    decision = scope["decision_id"]
    lines = [challenge_statement(records[decision])]
    edges = evidence_graph(pages, items)
    previous = {decision: None}
    pending = deque([decision])
    while pending:
        parent = pending.popleft()
        for key in sorted(edges.get(parent, ())):
            if key in previous or key not in records and key not in pages:
                continue
            previous[key] = parent
            pending.append(key)
            if key in pages:
                records[key] = dict(kind="note", text=key)
    passages = {p["id"]: p for p in local["passages"]} if local is not None else {}
    reviews = local["human_reviews"] if local is not None else {}
    paths = []
    omitted = 0

    def explain(key, reason):
        nonlocal omitted
        if len(paths) >= 5:
            omitted += 1
            return
        path = [key]
        while path[-1] != decision:
            path.append(previous[path[-1]])
        path.reverse()
        paths.append(path)
        lines.append("\n" + reason)
        lines.extend(challenge_statement(records[k]) for k in path[1:])
        row = records[key]
        if row.get("quote"):
            lines.append(f'Recorded quotation — “{row["quote"]}”')
        if key in reviews:
            review = reviews[key]
            lines.append(f'Your private review ({review["date"]}) — {review["verdict"]}. {review["reason"]}')

    explained_revisions = set()
    interpreted = {a["direct"][0] for a in alerts if a.get("passage_status") == "interpretation"}
    for alert in alerts:
        if decision not in alert["affected"]:
            continue
        for key in alert["direct"]:
            if key not in previous:
                continue
            passage = passages.get(key, {})
            if alert["state"] == "disputed":
                reason = "You questioned whether this quotation supports the claim."
            elif alert.get("passage_status") == "interpretation":
                reason = alert["reason"]
                if local is None:
                    reason += " Check the original locally. This connection cannot verify it."
            elif local is None and alert["path"] and key in interpreted:
                continue
            elif "passage_status" in alert:
                reason = passage_reason(passage)
            elif not alert["path"]:
                if key in explained_revisions:
                    continue
                reason = "A linked premise is unavailable. Check whether it was revised or withdrawn."
                if local is not None and explain_revision and len(paths) < 5:
                    if revision := explain_revision(records[key]):
                        reason += "\n" + revision
                        explained_revisions.add(key)
            elif local is None:
                reason = "Check the original locally. This connection cannot verify it."
            else:
                if (alert["state"] == "changed" and passage.get("status") == "changed"
                        and passage["path"] == alert["path"]):
                    reason = passage_reason(passage)
                else:
                    reason = f'The source is {alert["state"]}. Recheck it before acting.'
            if alert["path"]:
                reference = alert["path"]
                if passage.get("locator") and passage["path"] == reference:
                    reference += "#" + passage["locator"]
                reason += "\nReference — " + reference
            explain(key, reason)
    for pair in scope.get("counterevidence", ()):
        if decision in pair["affected_decisions"]:
            reason = f'Possible conflict with “{comparison_statement(pair, "candidate")}”. {pair["question"]}'
            if pair.get("references"):
                reason += "\nCompare against — " + ", ".join(pair["references"])
            explain(pair["anchor"], reason)
    if scope.get("unavailable_support") and not any(not a["path"] for a in alerts):
        lines.append("A linked premise is unavailable. Check the missing link locally.")
    if scope.get("gap"):
        lines.append(scope["gap"])
    if omitted or scope.get("counterevidence_truncated"):
        lines.append("More checks remain. Ask about one premise at a time.")
    elif not paths and not scope.get("unavailable_support") and not scope.get("gap"):
        lines.append("No current evidence warning is visible. This does not establish that the decision is sound.")
    if local is None:
        lines.append("Ask locally about source changes or private reviews.")
    return dict(saved=False, decision_id=decision, warning_paths=paths, omitted_warnings=omitted,
                counterevidence_truncated=scope.get("counterevidence_truncated", False),
                evidence_text="\n".join(lines))


def evidence_text(report, items):
    """Explain visible evidence without turning a literal match into a judgment."""
    records = {r["id"]: r for r in items}
    remote = "verification" in report
    assessments = report["assessments"]
    total = len(assessments)
    pending = sum(a["verdict"] == "unassessed" for a in assessments)
    lines = ["Evidence review"]
    if total > 1:
        lines.append(f"{total - pending} of {total} claims assessed for meaning.")
        verdicts = Counter(row["verdict"] for row in assessments)
        lines.append(f"Opposed {verdicts['opposes']} · Insufficient {verdicts['insufficient']} · "
                     f"Unassessed {pending} · Supported {verdicts['supports']}")
    if remote:
        lines.append(report["verification"])
    if any(row.get("reviewer") == "local-model" for row in assessments):
        lines.append("Model judgments can mistake a plausible inference for evidence. "
                     "Read the passage and check each disputed detail before acting.")
    _, links, unavailable = trace_support(items, list(records))
    dependents = defaultdict(set)
    for link in links:
        dependents[link["support"]].add(link["record"])
    if unavailable or report.get("unavailable_support"):
        lines.append("Some linked evidence is unavailable. Check the missing links before relying on it.")
    if report.get("gap"):
        lines.append(report["gap"])
    lines.extend(report["warnings"])
    if report.get("warning"):
        lines.append(report["warning"])

    def statement(row):
        return row["text"] + ("\nConditions — " + row["constraints"] if row.get("constraints") else "")

    def section(blocks, label, render=None):
        omitted = shown = 0
        for block in blocks:
            if shown >= 5:
                omitted += 1
                continue
            if render:
                block = render(block)
            if len(block) > 3000:
                omitted += 1
            else:
                lines.append(block)
                shown += 1
        if omitted:
            lines.append(f"{label} — {omitted} omitted for length or space. Review the full records locally.")

    decisions = {key: statement(r) for key, r in records.items() if r["kind"] == "decision"}
    if focus := report.get("decision_check"):
        lines.append("Decision — " + decisions[focus["id"]])
        for field in ("expected", "outcome"):
            if focus.get(field):
                lines.append(field.capitalize() + " — " + focus[field])
    elif "topic" in report:
        section(("Decision — " + value for value in decisions.values()), "Decisions")

    def alerts():
        for alert in report.get("evidence_alerts", ()):
            affected = [decisions[k] for k in alert["affected"] if k in decisions]
            message = "Source " + alert["state"] + " — " + (alert["path"] or "linked record unavailable")
            if alert.get("passage_status") == "interpretation":
                continue  # The full comparison appears alongside the claim.
            if alert["state"] == "disputed":
                message = "You questioned support for “" + statement(records[alert["direct"][0]]) + "”"
            if affected:
                message += "\nRevisit — " + " / ".join(affected)
            yield message

    section(alerts(), "Source warnings")
    section((f"Possible conflict\nLinked {comparison_statement(p, 'anchor')}\n"
             f"Compare with {comparison_statement(p, 'candidate')}\n{p['question']}"
             for p in report.get("counterevidence", ())), "Comparisons")
    if report.get("counterevidence_truncated"):
        lines.append("More comparisons may exist. Narrow the question to one decision.")

    human = report.get("human_reviews", {})

    def priority(row):
        if row["id"] in human and human[row["id"]]["verdict"] != "supports":
            return -1
        if row["source_check"] not in ("exact", "unverified") or row["verdict"] == "opposes":
            return 0
        if row.get("calculation_relation") == "opposes" or row.get("scope_warning"):
            return 1
        return {"insufficient": 2, "unassessed": 3, "supports": 4}[row["verdict"]]

    def describe(row):
        claim = records[row["id"]]
        verdict = {"supports": "Yes, according to the reviewer", "opposes": "No, the quotation opposes this claim",
                   "insufficient": "Insufficient evidence", "unassessed": "Meaning not assessed"}[row["verdict"]]
        block = [f"Claim — {statement(claim)}"]
        reference = claim.get("evidence", "")
        if reference.startswith(("raw/", "wiki/", "inbox/")) and "," not in reference:
            if claim.get("locator") and "#" not in reference:
                reference += "#" + claim["locator"]
            block.append("Reference — " + reference)
        if claim.get("quote"):
            label = "Exact quotation" if row["source_check"] == "exact" else "Recorded quotation"
            block.append(f'{label} — “{claim["quote"]}”')
            if row["source_check"] == "exact":
                block.append("Does the quotation match the original? Yes, exactly.")
        terms = row.get("check_terms")
        if row.get("withheld_suggestion") == "supports":
            verdict = "Unresolved. A wording check flagged the model’s suggestion of support"
        elif terms:
            verdict = "The model suggests support. Check the added wording"
        block.append("Does it support the claim? " + verdict + ".")
        if row.get("scope_warning") and row["scope_warning"] not in row.get("reason", ""):
            block.append("Check scope — " + row["scope_warning"])
        if row.get("calculation") and row["calculation"] not in row.get("reason", ""):
            block.append("Arithmetic only — " + row["calculation"])
        if row.get("reason"):
            reviewer = {"local-model": "Model judgment", "wording-check": "Wording check",
                        "causal-language-check": "Causation check"}.get(row.get("reviewer"), "Review")
            block.append(reviewer + " — " + row["reason"])
        if terms:
            block.append("The cited words do not use " +
                         ", ".join(f"“{word}”" for word in terms) +
                         ". Could the passage be true while the claim is false?")
        review = human.get(row["id"])
        if review:
            block.append(f'Your private review ({review["date"]}) — {review["verdict"]}. {review["reason"]}')
            if row["verdict"] not in (review["verdict"], "unassessed"):
                block.append("Your review and the automated assessment disagree. Recheck the quotation.")
        if not focus and (row["verdict"] != "supports" or terms or review and review["verdict"] != "supports"):
            affected = downstream(dependents, row["id"]) & decisions.keys()
            if len(affected) > 3:
                block.append(f"Revisit {len(affected)} linked decisions. Ask about one decision for details.")
            elif affected:
                block.append("Revisit — " + " / ".join(decisions[key] for key in sorted(affected)))
        return "\n".join(block)

    section(sorted(assessments, key=priority), "Claims", describe)
    section((r["kind"].capitalize() + " to check — " + statement(r)
             for r in items if r["kind"] in ("assumption", "hypothesis")), "Premises")
    section(("Conflicting evidence flagged in " + path for path in report.get("conflicts", ())), "Flagged notes")
    section(("Missing citation — " + path for path in report.get("gaps", ()) if path.startswith("wiki/")), "Notes")
    section(("Related note — " + hit["path"] for hit in report.get("results", ())), "Related notes")
    if total:
        lines.append("A text match confirms wording only. Check the full context and source independence.")
    else:
        lines.append("No visible claims to assess. Which source and passage should we check?")
    if focus:
        lines.append(focus["question"])
    return "\n".join(lines)


def practice_alerts(items, check_source=None, *, records=(), query=""):
    roots = {r["id"] for r in items if r["kind"] == "procedure" or r.get("tests_draft")}
    if request := reuse_request(query or ""):
        drafts = matching_drafts(records, request[1])
        if len(drafts) != 1:
            return []
        draft, = drafts
        roots = {r["id"] for r in items if r["kind"] == "procedure" and supported_procedure(r, drafts)}
        if not roots:
            # Completed examples are absent from active memory. Check only the visible draft's support.
            roots = {r["id"] for r in draft["examples"] + draft["exceptions"] + draft["trials"]}
            items = [*items, *(r for r in records if r["id"] in roots)]
    return list(evidence_alerts({}, items, roots, check_source))


def decision_review(items, alerts=None):
    decisions = {r["id"]: r["text"] for r in items if r["kind"] == "decision"}
    report = decision_conflicts(items, decisions)
    affected = defaultdict(set)
    for alert in alerts or ():
        for key in alert["affected"]:
            affected[key].add(alert["state"])
    for pair in report.get("counterevidence", []):
        for key in pair["affected_decisions"]:
            affected[key].add("possible conflict")
    review = dict(counterevidence=report.get("counterevidence", []),
                  counterevidence_truncated=report.get("counterevidence_truncated", False),
                  decisions_to_review=[dict(id=key, decision=text, reasons=sorted(affected[key]))
                                       for key, text in decisions.items() if key in affected])
    if alerts is None:
        lines = []
        for pair in review["counterevidence"]:
            names = " / ".join(decisions[key] for key in pair["affected_decisions"])
            lines.extend(["Possible conflict", f"Affected decision — {names}", "Linked " + comparison_statement(pair, "anchor"),
                          "Compare with " + comparison_statement(pair, "candidate"), pair["question"]])
        if not lines:
            lines.append("No possible conflicts found for visible active decisions. This does not verify their premises.")
        if review["counterevidence_truncated"]:
            lines.append("Only ten comparisons shown. Ask about a specific decision for a focused review.")
        review["conflict_summary"] = "\n".join(lines)
    return review


def normalize_vector(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 8192
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in values)):
        raise ValueError("Invalid embedding")
    norm = math.hypot(*values)
    if not norm or not math.isfinite(norm):
        raise ValueError("Invalid embedding length")
    return [v/norm for v in values]


def embed_batch(model, texts):
    """Only an operator-configured local runtime can receive scoped page text."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", model) or "cloud" in model.lower():
        raise ValueError("Expected a local model name")
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=30)
    try:
        body = json.dumps(dict(model=model, input=texts, truncate=True)).encode()
        connection.request("POST", "/api/embed", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Embedding request failed")
        payload = json.loads(response.read(4 * 1024 * 1024))
        if not isinstance(payload, dict):
            raise ValueError("Expected embedding object")
        return payload.get("embeddings")
    finally:
        connection.close()


class EmbeddingSession:
    """Reuse only current document vectors in this process. Queries are never cached."""
    def __init__(self, model=None):
        self.model = os.environ.get("SECOND_BRAIN_EMBED_MODEL", "") if model is None else model
        self.cache = {}
        self.warning = None

    def vectors(self, pages, query):
        self.warning = None
        allowed = {p["digest"] for p in pages.values()}
        self.cache = {key: vec for key, vec in self.cache.items() if key in allowed}
        if not self.model or not query.strip() or not pages:
            return None
        pending = {p["digest"]: (p["title"] + "\n" + p["body"])[:4096]
                   for p in pages.values() if p["digest"] not in self.cache}
        inputs = [(None, query[:4096]), *pending.items()]
        try:
            dimension = None
            for offset in range(0, len(inputs), 16):
                batch = inputs[offset:offset + 16]
                results = embed_batch(self.model, [text for _, text in batch])
                if not isinstance(results, list) or len(results) != len(batch):
                    raise ValueError("Unexpected embedding count")
                for (key, _), vec in zip(batch, results, strict=True):
                    normalized = normalize_vector(vec)
                    if key is None:
                        direction = normalized
                        dimension = len(direction)
                    elif len(normalized) == dimension:
                        self.cache[key] = normalized
                    else:
                        raise ValueError("Embedding dimensions changed")
            if any(len(v) != dimension for v in self.cache.values()):
                raise ValueError("Embedding dimensions changed")
            documents = {n: dict(sha256=p["digest"], vector=self.cache[p["digest"]]) for n, p in pages.items()}
            return dict(query=direction, documents=documents, local=True)
        except (OSError, http.client.HTTPException, ValueError, OverflowError, RecursionError):
            self.cache.clear()
            self.warning = "Local embeddings unavailable. Used lexical, graph and shared-term ranking."
            return None


def bridge_terms(pages, matched, tokens):
    """Find indirect matches through two or more distinctive words in a direct hit."""
    if not matched or not tokens:
        return {}
    frequency = Counter(t for page in pages.values() for t in page["terms"])
    bridges = {}
    for seed in sorted(matched, key=lambda n: (-matched[n], n))[:8]:
        terms = {t for t in pages[seed]["terms"] - tokens if len(t) > 3
                 and 1 < frequency[t] <= max(2, len(pages) // 8)}
        if len(terms) < 2:
            continue
        for name, page in pages.items():
            if name in matched:
                continue
            overlap = terms & page["terms"]
            if len(overlap) < 2:
                continue
            score = sum(1 / frequency[t] for t in sorted(overlap)) / math.sqrt(len(terms) * len(page["terms"]))
            if score >= 0.08 and (name not in bridges or score > bridges[name][0]):
                bridges[name] = score, seed, sorted(overlap)[:5]
    return bridges


def vector_scores(pages, vectors):
    """Optional caller-provided query and document embeddings, bound to current content."""
    if not vectors:
        return {}
    if not isinstance(vectors, dict) or not isinstance(vectors.get("documents"), dict):
        raise ValueError("Expected query and documents in vector input")
    query = normalize_vector(vectors.get("query"))
    scores = {}
    for name, page in pages.items():
        doc = vectors["documents"].get(name)
        if isinstance(doc, dict) and doc.get("sha256") == page["digest"]:
            vec = normalize_vector(doc.get("vector"))
            scores[name] = sum(x*y for x, y in zip(query, vec, strict=True))
    return scores


def quoted_paths(query):
    """A quoted wiki path selects an existing scoped key. Never open a user-supplied path."""
    return set(re.findall(r'["“](wiki/[^"\n”]+\.md)["”]', query))


def clarified_title(query):
    match = re.search(r'(?:^|[?.!]\s+)i mean (?:the )?(.+?) note[.!?]?$', " ".join(query.casefold().split()))
    return match[1].strip(' "“”') if match else ""


def page_aliases(meta):
    raw = meta.get("aliases", "")
    try:
        return parse_sources(raw, inline=raw.startswith("[")) if raw else []
    except ValueError:
        return []


def named_pages(pages, query):
    """Recognize complete names, preferring explicit quotes over incidental matches."""
    phrase = " ".join(query.casefold().split())
    quoted = set(re.findall(r'["“]([^"”]+)["”]', phrase))
    explicit, implicit = defaultdict(set), defaultdict(set)
    for path, page in pages.items():
        for value in [page["title"], *page_aliases(page["meta"])]:
            name = " ".join(value.casefold().split())
            if not name:
                continue
            if name in quoted:
                explicit[name].add(path)
            elif " " in name and name in phrase and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", phrase):
                implicit[name].add(path)
    matched = defaultdict(list)
    for name, paths in (explicit or implicit).items():
        for path in paths:
            matched[path].append(name)
    return matched


def rank_pages(pages, query, today, vectors=None, *, expand=True):
    paths = quoted_paths(query)
    if paths:
        return [dict(path=n, score=1, reasons=["exact path"], sha256=pages[n]["digest"])
                for n in sorted(paths)] if paths <= pages.keys() else []
    title = clarified_title(query)
    if title:
        return [dict(path=n, score=1, reasons=["exact name"], matched_names=[title], sha256=p["digest"])
                for n, p in sorted(pages.items()) if " ".join(p["title"].casefold().split()) == title]
    tokens = words(query)
    scores, reasons = Counter(), defaultdict(list)
    links = graph_links(pages)
    names = named_pages(pages, query)
    if not tokens and vectors is None and not names:
        return []
    if tokens:
        db = sqlite3.connect(":memory:")
        try:
            db.execute("CREATE VIRTUAL TABLE docs USING fts5(path UNINDEXED,title,body, tokenize='porter unicode61')")
            db.executemany("INSERT INTO docs VALUES (?,?,?)", ((n, p["title"], p["body"]) for n, p in pages.items()))
            sql = "SELECT path FROM docs WHERE docs MATCH ? ORDER BY rank,path"
            expr = " OR ".join(sorted(tokens)[:50])
            for i, (n,) in enumerate(db.execute(sql, (expr,))):
                scores[n] += 3 / (1 + i / 10)
                reasons[n].append("FTS5")
        finally:
            db.close()
    for name, p in pages.items():
        matched = tokens & p["terms"]
        if matched:
            scores[name] += len(matched)
            reasons[name].append("terms " + ", ".join(sorted(matched)))
    if expand:
        for name, (score, seed, terms) in bridge_terms(pages, scores, tokens).items():
            scores[name] += score
            reasons[name].append(f"shared with {seed}: {', '.join(terms)}")
    minimum = 0.42 if vectors and isinstance(vectors, dict) and vectors.get("local") else 0
    for name, score in vector_scores(pages, vectors).items():
        if score > minimum:
            scores[name] += 4 * score
            reasons[name].append(f"cosine {score:.3f}")
    seeds = {n for n in scores if not reasons[n][0].startswith("shared with ")}
    for name, targets in links.items():
        for target in sorted(targets):
            for src, dest in ((name, target), (target, name)):
                if src in seeds and dest not in seeds:
                    scores[dest] += 0.5
                    reasons[dest].append("linked to " + src)
    for name in scores:
        p = pages[name]
        if p["meta"].get("updated"):
            age = (today - date.fromisoformat(p["meta"]["updated"])).days
            scores[name] += 0.3 / (1 + max(0, age)/90)
            reasons[name].append("updated " + p["meta"]["updated"])
        if p["meta"].get("priority") == "high":
            scores[name] += 0.5
            reasons[name].append("high priority")
        if any(t.startswith(("raw/", "inbox/")) for t in p["refs"]):
            scores[name] += 0.1
            reasons[name].append("cited")
    first = max(scores.values(), default=0) + 1
    for name in names:
        scores[name] += first
        reasons[name].append("exact name")
    return [dict(path=n, score=round(scores[n], 4), reasons=reasons[n], sha256=pages[n]["digest"],
                 **({"matched_names": names[n]} if n in names else {}))
            for n in sorted(scores, key=lambda n: (-scores[n], n))]


def historical_context(root, project, query, budget, today, client=None):
    """An explicit archive request never mixes live memory, vectors or current pages into the answer."""
    if not query.strip() or len(query) > 4096:
        raise ValueError("Name the topic to look up in archived notes")
    pages = scoped_pages(root, project, client, historical=True)
    hits = rank_pages(pages, query, today, expand=False)
    return package(project, pages, [], query, budget, today, ranked=hits, historical=True)


def package(project, pages, items, query, budget, today, vectors=None, *, ranked=None, check_source=None, historical=False,
            page_excerpts=None, displayed=None):
    if type(budget) is not int or not 160 <= budget <= 64000:
        raise ValueError("Choose a budget of 160 to 64000 characters")
    if not isinstance(query, str) or len(query) > 4096:
        raise ValueError("Expected a short text query")
    hits = ranked if ranked is not None else rank_pages(pages, query, today, vectors)
    choices = defaultdict(list)
    for hit in hits:
        for name in hit.get("matched_names", []):
            choices[name].append(hit["path"])
    ambiguous = next((paths for paths in choices.values() if len(paths) > 1), None)
    if ambiguous or (not hits and (quoted_paths(query) or clarified_title(query))):
        status = "ambiguous_name" if ambiguous else "unavailable_note"
        message = ("Which note did you mean? Give its title or path." if ambiguous else
                   "The requested note is unavailable in this scope.")
        if historical:
            message = "Historical notes only. " + message
        shown = []
        for path in sorted(ambiguous or []):
            option = f'{pages[path]["title"]} ({path})'
            if len(message) + len(option) + 1 > budget - 12:
                option = path
            if len(message) + len(option) + 1 <= budget - 12:
                message += "\n" + option
                shown.append(path)
        if ambiguous and len(shown) < len(ambiguous):
            message += " [partial]"
        return dict(version=1, project=project, context_status=status, package=message, choices=shown,
                    included=[], omitted=len(hits) + len(items), truncated=0, evidence_alerts=[],
                    reminders=[], challenges=[], review_pairs=[], missing=[])
    if not query:
        hits = [dict(path=n) for n, p in pages.items()
                if n.startswith("wiki/projects/") or p["meta"].get("priority") == "high"]

    def alerts(roots):
        return evidence_alerts(pages, items, roots, check_source)

    return assemble(project, pages, items, hits, query, words(query), words, budget, today, alerts,
                    historical=historical, page_excerpts=page_excerpts, displayed=displayed)


LONG_HANDOFF = 12000


def reader_handoff(project, pages, items, query, budget, today, vectors, *, expected=None, check_source=None):
    """Keep comparison inputs separate from retrieval, including the larger preview."""
    if expected is None:
        return package(project, pages, items, query, budget, today, vectors, check_source=check_source)
    displayed = set()
    hits = rank_pages(pages, query, today, vectors)
    result = package(project, pages, items, query, budget, today, ranked=hits,
                     check_source=check_source, displayed=displayed)
    report = compare_handoff(result, displayed, expected)
    if (report.get("missing") and budget < LONG_HANDOFF and (result["omitted"] or result["truncated"])):
        expanded = set()
        package(project, pages, items, query, LONG_HANDOFF, today, ranked=hits,
                check_source=check_source, displayed=expanded)
        recovered = [i for i in report["missing"] if expected[i - 1] in expanded]
        report["recovered_with_more_space"] = recovered
        if recovered:
            hint = "“Give me a longer handoff for …” with the same topic." if query else "“Give me a longer handoff.”"
            report["review_text"] += f" A longer preview included positions {recovered}. Ask {hint}"
    return report


def proposals(text):
    return [row for row in extract_candidates(text, KINDS) if row['kind'] != 'checkpoint']


def review_session(text, project, clients, known, records=(), *, today=None, selection=None, trial_check=None):
    return session_review(text, project, clients, known, KINDS, records, today=today, selection=selection,
                          trial_check=trial_check)


def recommendations(pages, items, today):
    due, stale = [], []
    for r in items:
        if r["kind"] not in ("intention", "question", "hypothesis", "decision", "assumption", "card"):
            continue
        if r.get("due", r["created"]) <= str(today):
            entry = {k: r[k] for k in ("id", "kind", "text", "origin", "due") if k in r}
            if r["kind"] == "decision" and ("confidence" in r or r.get("expected")):
                entry.update({k: r[k] for k in ("topic", "confidence", "expected", "constraints") if k in r})
            due.append(entry)
    for name, page in pages.items():
        meta = page["meta"]
        reviewed = meta.get("last_reviewed")
        interval = int(meta.get("review_days", 365 if meta.get("evergreen") == "true" else 90))
        if not reviewed or date.fromisoformat(reviewed) + timedelta(days=interval) <= today:
            stale.append(name)
    return dict(due=sorted(due, key=lambda r: r.get("due", "")), review=sorted(stale))


def schedule_report(items, today, request, reviews=None):
    """Only the private management view receives postponed project records."""
    postponed = request["scope"] == "postponed"
    page = int(request["page"] or 1)
    count = request["days"] or ("1" if request["tomorrow"] else "7")
    days = int(count) if count.isdigit() else COUNT_WORDS[count]
    end = today + timedelta(days=days)
    start = (page - 1) * 5
    risks = {r["id"]: r for r in (reviews or {}).get("priorities", []) if r["kind"] == "decision"}
    kinds = {"intention"} if request["scope"] else {"intention", "decision"}
    rows = []
    for item in items:
        if item["kind"] not in kinds:
            continue
        due = item.get("deferred_until" if postponed else "due")
        if (item["state"] != "active" or not due or due <= str(today)
                or (not postponed and item.get("deferred_until", "") > str(today))
                or (not request["scope"] and due > str(end))
                or (item.get("expires") and item["expires"] <= due)):
            continue
        risk = risks.get(item["id"])
        detail = risk["text"] if risk else record_line(item)
        if item["kind"] == "intention" and item.get("constraints"):
            detail += "\nConditions — " + item["constraints"]
        reason = risk["reason"] if risk else ("Postponed until this date." if postponed else
                 "Review the decision." if item["kind"] == "decision" else "Open commitment.")
        rows.append(dict(id=item["id"], kind=item["kind"], due=due, text=detail, reason=reason))
    rows.sort(key=lambda r: (r["due"], r["text"].casefold(), r["id"]))
    shown = rows[start:start + 5]
    heading = ("Postponed commitments (private)" if postponed else "Upcoming commitments" if request["scope"]
               else f"Commitments and decision reviews — {today + timedelta(days=1)} through {end} UTC")
    lines = [heading]
    if not postponed:
        lines.append("Postponed work stays hidden until its return date.")
    if not shown:
        lines.append("No visible scheduled work in this view." if not rows else f"No entries on page {page}.")
    for n, row in enumerate(shown, start + 1):
        lines.append(f'{n}. {row["text"]}\n   {row["reason"]}')
    remaining = max(0, len(rows) - start - len(shown))
    if remaining:
        lines.append(f'{remaining} more. Ask “{request["question"].capitalize()} page {page + 1}.”')
    if (reviews or {}).get("comparisons_omitted"):
        lines.append("Some conflicts were omitted. Ask about a specific decision.")
    return dict(priorities=shown, remaining_priorities=remaining, briefing_page=page, total=len(rows),
                attention_text="\n".join(lines))


def briefing_report(pages, items, records, today, alerts, query="", *, reader=None):
    """Build one view from the caller's authorized records and evidence checks."""
    request = schedule_request(query)
    if request and request["scope"] == "postponed":
        return dict(local_required=True, attention_text="Ask your local assistant to inspect postponed commitments.")
    if request and request["scope"] == "upcoming":
        return schedule_report(items, today, request)
    research = investigations(items, records)
    report = recommendations(pages, items, today)
    report.update(open_trials=open_trials(items, records, alerts), unrated_trials=unrated_trials(records),
                  procedure_reviews=procedure_reviews(items, records, alerts), rating_reviews=rating_reviews(records),
                  evidence_alerts=alerts, **decision_review(items, alerts))
    for field in ("opposing", "review_pairs", "challenges", "semantic_pairs", "warnings"):
        report[field] = research[field]
    if request:
        reviews = attention_summary(items, report, today, "review_decisions")
        reviews["comparisons_omitted"] = report["counterevidence_truncated"]
        return schedule_report(items, today, request, reviews)
    report.update(attention_summary(items, report, today, query))
    # Bind the displayed position to the underlying record, before any reminder annotations.
    decisions = {r["id"]: r for r in records if r["kind"] == "decision" and r.get("state") == "active"}
    start = (report["briefing_page"] - 1) * 5 + 1
    report["decision_choices"] = [
        dict(number=n, selection=decision_selection(decisions[row["id"]], n, reader))
        for n, row in enumerate(report["priorities"], start)
        if row["kind"] == "decision" and row.get("id") in decisions
    ]
    return report


def attention_summary(items, report, today, query=""):
    """Rank each action once. Never shorten an action by removing its conditions."""
    by_id = {row["id"]: row for row in items}
    cards = {key: row for key, row in by_id.items() if row["kind"] == "card"}
    due = {row["id"] for row in report["due"]}
    risks = {row["id"]: row["reasons"] for row in report["decisions_to_review"]}
    procedures = {row["id"]: row for row in report["procedure_reviews"]}
    candidates = []
    mode = briefing_mode(query or "") or query
    page_request = BRIEFING_PAGE.fullmatch(mode or "")
    page = int(page_request[1]) if page_request else 1
    focused = mode == "recurring_mistakes"
    all_rows = focused or mode in ("full_briefing", "review_decisions", "due_work")
    full = all_rows or bool(page_request and page_request[2])
    comparisons = defaultdict(list)
    covered = set()
    for pair in report["counterevidence"]:
        covered.add(frozenset((pair["anchor"], pair["candidate"])))
        for key in pair["affected_decisions"]:
            comparisons[key].append(f'Compare “{comparison_statement(pair, "anchor")}” with “{comparison_statement(pair, "candidate")}”.')
    passages = defaultdict(set)
    changed_paths = defaultdict(dict)
    unchecked = set()
    unavailable = set()
    indirect = set()
    for alert in report["evidence_alerts"]:
        for key in alert["affected"]:
            if "passage_status" in alert:
                passages[key].add(alert["passage_status"])
                if alert["passage_status"] == "interpretation":
                    comparisons[key].append(alert["reason"])
            elif alert["state"] == "unchecked":
                unchecked.add(key)
                if alert.get("path") is None:
                    (unavailable if key in alert.get("direct", ()) else indirect).add(key)
            elif alert["state"] in ("changed", "missing") and alert["path"]:
                changed_paths[key][alert["path"]] = alert["state"]

    def add(rank, kind, text, reason, key=None):
        if focused and not mistake_warning(by_id.get(key, {}), today, include_older=True):
            return
        if mode == "review_decisions" and key not in risks:
            return
        if mode == "due_work" and kind != "recall" and (key not in due or not by_id[key].get("due")):
            return
        item = by_id.get(key, {})
        date_key = item.get("due") or "9999-12-31"
        preferred = item.get("reminder_rating") in ("useful", "missed")
        candidate = dict(kind=kind, text=text, reason=reason)
        if key:
            candidate["id"] = key
        candidates.append(((rank, date_key, not preferred, text.casefold()), candidate))

    for row in items:
        key, kind = row["id"], row["kind"]
        warning = mistake_warning(row, today, include_older=focused)
        if kind == "card" or kind == "procedure" and (not warning or key in procedures):
            continue
        reasons = []
        rank = 6
        if key in risks:
            states = risks[key]
            urgent = set(states) & {"changed", "missing", "possible conflict"}
            rank = 0 if urgent or key in passages else 3
            if "possible conflict" in states:
                reasons.append("Possible conflict. Check both statements before acting.")
            if key in changed_paths:
                reasons.append("Evidence " + " and ".join(sorted(set(changed_paths[key].values()))) + ".")
            if key in unavailable:
                reasons.append("Evidence unchecked. A direct link is unavailable. If the claim was revised, "
                               "ask the local assistant to revisit this decision.")
            if key in indirect:
                reasons.append("Evidence unchecked. An indirect link is unavailable. "
                               "Ask locally why this decision was flagged.")
            if key in unchecked and key not in unavailable and key not in indirect:
                reasons.append("Evidence unchecked. Review the supporting source locally.")
            if key in passages:
                if "interpretation" in passages[key]:
                    reasons.append("Check whether the quotation supports the claim.")
                if "disputed" in passages[key]:
                    reasons.append("You questioned whether a quotation supports a linked claim. Check the evidence.")
                if issues := passages[key] - {"disputed", "interpretation"}:
                    reasons.append("Quotation needs review (" + ", ".join(sorted(issues)) + ").")
        if key in due and row.get("due"):
            overdue = row["due"] < str(today)
            rank = min(rank, 1 if overdue else 2)
            reasons.append(("Overdue since " if overdue else "Due today, ") + row["due"] + ".")
            if kind == "decision" and ("confidence" in row or row.get("expected")):
                reasons.append("What actually happened?")
        if warning:
            rank = min(rank, 4)
            reasons.append(warning)
        if not reasons and key in due and kind in ("intention", "question", "hypothesis", "assumption"):
            rank = 4 if kind == "intention" else 5
            reasons.append({"intention": "Open commitment.", "question": "Unanswered question."}.get(
                kind, "What observation would overturn this?"))
        if reasons:
            detail = record_line(row)
            if row.get("constraints") and kind not in ("lesson", "procedure", "correction", "decision", "claim", "assumption"):
                detail += "\nConditions — " + row["constraints"]
            if key in changed_paths:
                detail += "\n" + "\n".join(f"   {path} ({state})" for path, state in sorted(changed_paths[key].items()))
            if key in comparisons:
                detail += "\n" + "\n".join(dict.fromkeys(comparisons[key]))
            add(rank, kind, detail, " ".join(reasons), key)

    for key, review in procedures.items():
        rank = 3 if review["reason"] == "Evidence unchecked" else 0
        reason = review["reason"].rstrip(".") + ". " + review["next_step"]
        if warning := mistake_warning(by_id.get(key, {}), today, include_older=focused):
            reason += " " + warning
        add(rank, "procedure", review.get("topic") or "Procedure", reason, key)
    for alert in report["evidence_alerts"]:
        if any(key in risks or key in procedures for key in alert["affected"]):
            continue
        if alert["state"] in ("changed", "missing") and alert["path"]:
            add(0, "source", alert["path"], f'Source {alert["state"]}. Recheck the linked knowledge.')
        elif "passage_status" in alert:
            key, = alert["direct"]
            if alert["state"] == "disputed":
                add(0, "claim", by_id[key]["text"], "You questioned this claim. Check the evidence.", key)
            else:
                add(3, "claim", by_id[key]["text"], 'Ask “Which quotes need review?” to check this claim.', key)
    for pair in report["opposing"] + report["review_pairs"]:
        keys = frozenset(pair["compare"])
        if keys not in covered:
            covered.add(keys)
            left, right = (by_id[key]["text"] for key in pair["compare"])
            add(3, "research", f'Compare “{left}” with “{right}”.', "Possible conflict. Check scope and dates.")
    for review in report.get("rating_reviews", []):
        add(2, "rating", review["text"], review["reason"], review["id"])
    for trial in report["open_trials"] + report.get("unrated_trials", []):
        detail = f'{trial["task"]} — Success means {trial["expected"]}.'
        if trial["constraints"]:
            detail += " " + trial["constraints"]
        urgent = not trial.get("draft_visible", True) or bool(set(trial.get("source_warnings", ())) - {"unchecked"})
        add(0 if urgent else 4, "trial", detail, trial["prompt"], trial["id"])
    ready = sum(key in due and prerequisite_met(card, cards, today) for key, card in cards.items())
    if ready:
        add(6, "recall", f"Recall cards due — {ready}", "Ask for a quiz when ready.")
    if report["review"]:
        notes = f'Notes due for review — {len(report["review"])}'
        if full:
            notes += "\n" + "\n".join(report["review"])
        add(7, "pages", notes, "Check whether their guidance is current.")

    candidates.sort(key=lambda pair: pair[0])
    start = (page - 1) * 5
    end = len(candidates) if all_rows else start + 5
    shown = [row for _, row in candidates[start:end]]
    remaining = max(0, len(candidates) - end)
    remaining_urgent = sum(order[0] == 0 for order, _ in candidates[end:])
    lines = []
    if page_request:
        pages = max(1, math.ceil(len(candidates) / 5))
        if page > pages:
            size = f"{pages} pages" if pages > 1 else "1 page"
            lines.append(f"The current briefing has {size}. Ask “Show my briefing page {pages}.”")
        elif shown:
            lines.append(f"Briefing page {page} of {pages}.")
    for n, row in enumerate(shown, start + 1):
        detail = row["text"]
        if not full and len(detail) > 600:
            detail = (f'Long {row["kind"]} — ask “Show my briefing page {page} in full.” '
                      'or request the full briefing to read it with its conditions.')
        lines.append(f'{n}. {detail}\n   {row["reason"]}')
    if not lines:
        lines.append({"recurring_mistakes": "No visible recurring mistakes are flagged. Unreported outcomes are unknown.",
                      "review_decisions": "No visible decisions were flagged. This does not verify their premises.",
                      "due_work": "No visible deadlines or available recall cards are due."}.get(
                          mode, "No visible items need review today."))
    if remaining:
        urgent = f", including {remaining_urgent} urgent" if remaining_urgent else ""
        lines.append(f'{remaining} more{urgent}. Ask “Show my briefing page {page + 1}.” or “Show my full briefing.”')
    if report["counterevidence_truncated"]:
        lines.append("Some conflicts were omitted. Ask about a specific decision.")
    return dict(priorities=shown, remaining_priorities=remaining, remaining_urgent=remaining_urgent,
                briefing_page=page, attention_text="\n".join(lines))
