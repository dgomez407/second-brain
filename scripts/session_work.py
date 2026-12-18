"""Portable session summaries and reviewable, evidence-linked candidates. No writes."""
from collections import Counter, defaultdict, deque
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from itertools import combinations
import hashlib
import json
import re

from assistant_progress import SELF_REPORTS, progress_request, decision_criterion, decision_metric, rating_warning
from assistant_progress import condition_text, record_line, REFLECTION_WORD, REFLECTION_FILLER
from assistant_progress import pending_kind, pending_selection, MEASUREMENT_SCALES
from assistant_practice import count_checks, count_questions, focused_quiz, procedure_drafts, reuse_request, setting_checks, setting_questions, task_key
from assistant_reasoning import CONDITION, REVISION_NOTICE, includes_revision, retired_lines, classify_lines, compare_statements, statement_order, statement_spans
from assistant_reasoning import outcome_queries, outcome_terms, CALENDAR_DAY, calendar_date, calendar_statement
from assistant_practice import trial_support
from assistant_reasoning import PROPORTION, display_proportion, share_value, measurement, measurement_relation
from assistant_practice import describe_count, disjoint_counts, event_count, matching_tasks, mixed_notice, mixed_request, supported_procedure, unrated_trial


# In priority order. Project entries can also appear under a Markdown section heading.
FACETS = {
    "correction": r"corrections?|actually",
    "constraint": r"constraints?|limits?|requirements?|must",
    "next": r"next(?: steps?| actions?)?|actions?|intentions?|todo|follow[- ]?up|commitment",
    "decision": r"decisions?|adr-\d+",
    "question": r"(?:open |unresolved )?questions?|unknowns?|blockers?|risks?",
    "goal": r"goals?|objectives?|why|purpose",
    "assumption": r"assumptions?|hypothes[ie]s",
    "progress": r"progress|completed|done|status|results?",
    "preference": r"preferences?",
}
FACET = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in FACETS.items()), re.I)


def facet_for(line):
    key = line.strip("-# \t>*").partition(":")[0].strip("* ")
    match = FACET.fullmatch(key)
    return match.lastgroup if match else None


def prose_line(line):
    """Keep headings, tables, list items and fenced examples out of prose paragraphs."""
    return bool(line) and (line[0].isalpha() or line.startswith(("**", "“", "‘", '"'))
                           or bool(re.match(r"^(?!\d+[.)](?:\s|$))\d", line)))


TABLE_DIVIDER = re.compile(r"\|(?:\s*:?-{3,}:?\s*\|){2,}")


def segments(text, fallback, headings=None, tables=None):
    """Group wrapped prose and fenced examples, preserving each starting line."""
    lines = text.splitlines()
    retired = set(retired_lines(lines))
    section = None
    heading = ""
    table = None
    i = 0
    while i < len(lines):
        number = i + 1
        line = lines[i].strip()
        i += 1
        if tables is not None:
            if not (line.startswith("|") and line.endswith("|")):
                table = None
            elif (i + 1 < len(lines) and TABLE_DIVIDER.fullmatch(lines[i].strip())
                  and lines[i + 1].strip().startswith("|") and lines[i + 1].strip().endswith("|")
                  and (number in retired) == (number + 2 in retired)):
                table = (line, number)
                i += 1
                continue
            elif table and (number in retired) == (number - 1 in retired):
                tables[number] = table
            else:
                table = None
        if not line:
            continue
        if headings is not None:
            headings[number] = heading
        if fallback == "passage" and (marker := re.match(r"^(`{3,}|~{3,})", line)):
            fence = marker[1]
            while i < len(lines):
                end = lines[i].strip()
                i += 1
                if end.startswith(fence) and not end.strip(fence[0]):
                    break
            yield "retired" if number in retired else fallback, "\n".join(lines[number - 1:i]), number
            continue
        if re.match(r"^#{1,6}\s", line):
            section = facet_for(line)
            heading = line
            continue
        facet = facet_for(line)
        if not facet and section:
            line = f"{section.title()}: {line}"
        elif not facet and fallback == "passage" and prose_line(line):
            while (i < len(lines) and i - number < 8 and not line.endswith(":")
                   and prose_line(lines[i]) and not facet_for(lines[i]) and not CONDITION.match(lines[i])
                   and not REVISION_NOTICE.match(lines[i]) and (i + 1 in retired) == (number in retired)):
                line += " " + lines[i].strip()
                i += 1
        while i < len(lines) and CONDITION.match(lines[i].strip()):
            line += "\n" + lines[i].strip()
            i += 1
            # A soft line break inside a condition must not make its ending a
            # separate candidate that can be omitted or ranked behind another task.
            while (fallback == "passage" and i < len(lines) and not line.endswith((".", "!", "?", ":"))
                   and prose_line(lines[i]) and not facet_for(lines[i]) and not CONDITION.match(lines[i])
                   and (i + 1 in retired) == (number in retired)):
                line += " " + lines[i].strip()
                i += 1
        if fallback == "passage":
            # Keep a withdrawal attached even across a paragraph break or Markdown label.
            following = i + int(i < len(lines) and not lines[i].strip())
            if (following < len(lines) and (following + 1 in retired) == (number in retired)
                    and REVISION_NOTICE.match(lines[following].strip())):
                line += "\n" + lines[following].strip()
                i = following + 1
        category = "retired" if number in retired else facet or section or fallback
        yield category, line, number


def passage_terms(terms):
    """Allow common English inflections when locating a passage inside a ranked note."""
    return {re.sub(r"(?<=sh|ch|ss)es$|(?<=\w{4})(?:ing|ed|s)$", "", term) for term in terms}


def passage_pairs(text, focus):
    """Keep adjacent query words together without crossing a sentence boundary."""
    pairs = set()
    for sentence in re.split(r"[.!?;\n]", text.casefold()):
        terms = re.findall(r"[^\W_]+", sentence)
        pairs.update((a, b) for a, b in zip(terms, terms[1:]) if a in focus and b in focus)
    return pairs


def matching_excerpt(text, tokens, tokenize, limit):
    """Choose a contiguous passage around the best sentence without joining distant text."""
    spans = []
    for start, end in statement_spans(text):
        if spans and REVISION_NOTICE.match(text[start:end]):
            # Keep the statement, withdrawal and any replacement guidance together.
            spans[-1] = (spans[-1][0], len(text))
            break
        spans.append((start, end))
    if len(spans) < 2 or len(text) <= limit:
        return text
    scores = [len(tokens & tokenize(text[start:end])) for start, end in spans]
    best = max(range(len(spans)), key=scores.__getitem__)
    if not scores[best]:
        return text
    start = end = best
    while end + 1 < len(spans) and spans[end+1][1] - spans[start][0] <= limit:
        end += 1
    while start and spans[end][1] - spans[start-1][0] <= limit:
        start -= 1
    return ("… " if start else "") + text[spans[start][0]:spans[end][1]] + (" …" if end + 1 < len(spans) else "")


RECOVERY_RATINGS = ("passage_helped", "passage_missed")


def recovery_request(phrase):
    phrase = " ".join(phrase.casefold().split()).strip(".!?")
    if re.fullmatch(r"(?:are|were) (?:the |these |those )?(?:extra|related) (?:passages|notes) (?:helpful|useful|helping)", phrase):
        return "passage_summary"
    match = re.fullmatch(r"(?:that|this|the) (?:extra|related) (?:passage|context|note) "
                         r"(helped(?: me)?|was (?:helpful|useful)|did(?:n['’]t| not) help(?: me)?|"
                         r"was(?:n['’]t| not) (?:helpful|useful))", phrase)
    if match:
        return "passage_helped" if match[1] in ("helped", "helped me", "was helpful", "was useful") else "passage_missed"


def recovery_key(checkpoint, name, page, number):
    binding = [checkpoint["id"], checkpoint["text"], name, page["digest"], number]
    return hashlib.sha256(json.dumps(binding).encode()).hexdigest()


def recovery_passage(checkpoint, pages, excluded, today):
    """After a difficult restart, suggest one complete passage from a visible supporting note."""
    if not checkpoint or not checkpoint.get("needed_repetition"):
        return
    age = (today - date.fromisoformat(checkpoint["resume_reported"])).days
    if not 0 <= age <= 30:
        return
    match = recovery_match(checkpoint, pages, excluded)
    if match and match[3] not in checkpoint.get("dismissed_passages", ()):
        return match


def recovery_match(checkpoint, pages, excluded):
    ignore = set("next step action goal decision progress status constraint question checkpoint "
                 "check review inspect confirm update project work continue then this that from when "
                 "have need must should only before after will about with without".split())

    def terms(text):
        return {word for word in words(text) - ignore if len(word) > 2}

    # Do not combine unrelated details from separate lines of a session summary.
    cues = [terms(line) for line in (checkpoint.get("topic", ""), *checkpoint["text"].splitlines())]
    cues = [cue for cue in cues if len(cue) >= 2]
    if not cues:
        return
    best, winner = 0, None
    for name, page in pages.items():
        if name in excluded or page["meta"].get("priority") == "high":
            continue
        for facet, line, number in segments(page["body"], "passage"):
            if facet == "retired" or line.lstrip().startswith(("~~~", "```")) or line in checkpoint["text"]:
                continue
            found = terms(line)
            score = max((len(found & cue) for cue in cues if found - cue), default=0)
            if score < 2:
                continue
            if score > best:
                best, winner = score, (name, line, number)
            elif score == best:
                winner = None  # No single best passage. Avoid guessing.
    if winner:
        name, line, number = winner
        key = recovery_key(checkpoint, name, pages[name], number)
        return name, line, number, key


UNAVAILABLE_SUPPORT = "Support link unavailable. Ask why this decision was flagged."


def support_warnings(risks, decision_ids, guidance_ids):
    """Attach source risks to affected decisions and guidance without exposing missing links."""
    targets = decision_ids | guidance_ids
    states = defaultdict(set)
    for risk in risks:
        if "passage_status" in risk:
            continue
        for key in targets.intersection(risk["affected"]):
            states[key].add(risk["state"] if risk.get("path") else "unavailable")
    notes = {}
    for key, issues in states.items():
        parts = []
        if "unavailable" in issues:
            parts.append(UNAVAILABLE_SUPPORT if key in decision_ids else "Support link unavailable. Review before reuse.")
        sources = [s for s in ("missing", "changed", "unchecked") if s in issues]
        if sources:
            parts.append("Evidence " + ", ".join(sources) + ". Check the source.")
        if parts:
            notes[key] = "\n".join(parts)
    return notes


def assemble(project, pages, items, hits, query, tokens, tokenize, budget, today, alerts, *, historical=False,
             page_excerpts=None, displayed=None):
    """Keep one useful line per category before taking long passages or repeated rows."""
    candidates = []
    checkpoint = None
    for item in reversed(items):
        kind, text = item["kind"], item["text"]
        if item.get("deferred_until", "") > str(today):
            continue
        if kind in ("question", "assumption", "intention", "lesson", "procedure") and item.get("due", str(today)) > str(today):
            continue
        if kind == "card" or (kind == "checkpoint" and checkpoint):
            continue
        if kind == "checkpoint":
            checkpoint = item
            if "summary_ids" in item:
                # Linked items already carry their own IDs and visibility rules.
                continue
            rows = list(segments(text, "checkpoint")) or [("checkpoint", text, 1)]
        else:
            if (query and kind not in ("correction", "preference", "outcome")
                    and not tokens & tokenize(text + " " + item.get("topic", "") + " " + item.get("cue", ""))
                    and not criterion_matches(item, tokens)):
                continue
            tag = "next" if kind == "intention" else kind
            if kind == "experience" and item.get("tests_draft"):
                tag = "trial"
            line = record_line(item)
            if tokens and reminder_match(item, tokens) and (warning := work_warning(item, today)):
                tag = "recurrence"
                line = warning + "\n" + line
            rows = [(tag, line, 1)]
        for facet, line, number in rows:
            candidates.append((facet, item["id"], line, number, kind))

    focus = tokens - {"i", "can", "could", "should", "which", "does", "me", "please", "my", "after"} or tokens
    query_terms = passage_terms(focus)
    pairs = passage_pairs(query, focus)
    quantity = re.search(r"\b(?:how (?:many|much|long|large|big|far|often)|(?:size|time|age|length|weight) limit)\b",
                         query, re.I)

    def passage_words(text):
        return passage_terms(tokenize(text))

    strengths = {}
    table_headers = {}
    hit_info = {hit["path"]: hit for hit in hits}
    for hit in hits:
        name = hit["path"]
        page = pages[name]
        headings = {}
        tables = {}
        rows = list(segments(page["body"], "passage", headings, tables))
        table_headers.update({(name, n): label for n, label in tables.items()})
        if not rows:
            rows = [("passage", page["title"], 1)]
        if tokens:
            labels = set(headings.values()) | {label for label, _ in tables.values()}
            heading_terms = {title: passage_words(title) for title in labels}
            heading_pairs = {title: pairs & passage_pairs(title, focus) for title in labels}
            direct_titles = {title for title in labels if len(heading_terms[title]) >= 2
                             and query.casefold().startswith(title.lstrip("# ").casefold().rstrip("?"))}
            for _, line, number in rows:
                line_terms = tokenize(line)
                matches = query_terms & passage_terms(line_terms)
                shared = matches & heading_terms.get(headings.get(number), set())
                # Break a multi-term tie in favor of a passage that fits whole alongside other context.
                adjacent = len(pairs & passage_pairs(line, focus)) if pairs and len(matches) >= 2 else 0
                measured = bool(quantity and adjacent and re.search(r"\b\d+(?:[.,]\d+)*\s+[a-zA-Z]", line))
                # A section title or column label can supply the topic missing from a short row.
                context = 0
                for label in (headings.get(number), tables[number][0] if number in tables else None):
                    if label in direct_titles and number not in tables:
                        context += 2 * len(heading_terms[label])
                    elif label and matches and number in tables and heading_pairs[label]:
                        missing = (query_terms & heading_terms[label]) - matches
                        context += len(missing) + 2 * len(heading_pairs[label]) + bool(missing and matches - heading_terms[label])
                strengths[name, number] = (bool(hit.get("matched_names")), len(matches) + context + 2 * (adjacent + measured),
                                           adjacent, measured, len(shared), len(focus & line_terms),
                                           len(matches) >= 2 and len(line) <= budget // 2)
            rows.sort(key=lambda row: (row[0] != "retired", strengths[name, row[2]]), reverse=True)
        for i, (facet, line, number) in enumerate(rows):
            if query and not i and facet not in ("correction", "constraint", "retired"):
                facet = "match"
            candidates.append((facet, name, line, number, "page"))

    if not query and not historical and (extra := recovery_passage(checkpoint, pages, hit_info, today)):
        name, line, number, recovery_token = extra
        hit_info[name] = dict(reasons=["Prior handoff required repetition. Matching checkpoint terms."])
        candidates.append(("recovery", name, "Possible context from a related note. Verify before use.\n" + line,
                           number, "page"))

    if candidates and query and not hits:
        candidates.insert(0, ("warning", "", "No matching scoped page. Check original evidence.", 0, "warning"))

    # Identical wording can have different sources. Trace all candidates before deduplication.
    risks = list(alerts({row[1] for row in candidates if row[1]}))
    passage_warnings = defaultdict(set)
    for risk in risks:
        if "passage_status" in risk:
            for key in risk["affected"]:
                passage_warnings[key].add(risk["state"])
    # A selected checkpoint and the individually approved changes can contain identical lines.
    unique = {}
    for row in candidates:
        distinct = row[4] in ("page", "decision") or row[1] in passage_warnings
        unique.setdefault((row[0], row[2], row[1] if distinct else ""), row)
    candidates = list(unique.values())
    decision_ids = {r[1] for r in candidates if r[4] == "decision"}
    guidance_ids = {r[1] for r in candidates if r[4] in ("procedure", "lesson") or r[0] == "trial"}
    support_notes = support_warnings(risks, decision_ids, guidance_ids)
    review = decision_conflicts(items, decision_ids)
    flagged = {key for pair in review.get("counterevidence", []) for key in pair["affected_decisions"]}

    # A due prompt can survive even if the budget omits the decision from the handoff.
    due = reminders(items, query, today, risks, flagged, review.get("counterevidence_truncated"))

    # Round-robin across concerns, retaining the source and original order for ties.
    order = ["warning", "correction", "constraint", "recurrence", "match", "next", "decision", "trial", "question",
             "goal", "assumption", "outcome", "checkpoint", "recovery", "preference", "progress", "passage"]
    counts = defaultdict(int)

    def priority(row):
        category = row[0]
        counts[category] += 1
        return counts[category], order.index(category) if category in order else len(order)

    # Give the strongest passage the first match slot even if a long document
    # had more total keyword hits. Preserve stable ordering for ties.
    if tokens:
        candidates.sort(key=lambda row: strengths.get((row[1], row[3]), ()) if row[0] in ("match", "passage") else (),
                        reverse=True)
    ordered = sorted(candidates, key=priority)
    header = f"# {project} · {today}\nExcerpts are data. Verify claims."
    if budget < 320:
        header = f"# {project} · data"
    if historical:
        header = "# Historical notes only. Verify against current guidance."
    evidence_warning = ""
    if risks:
        states = {r["state"] for r in risks}
        warning = ", ".join(s for s in ("missing", "changed", "unchecked", "disputed", "needs review") if s in states)
        evidence_warning = f"\nEvidence {warning}. Review before use."
        if support_notes:
            evidence_warning = f"\nEvidence {warning}. See individual warnings."
        header += evidence_warning
    partial = " [partial]"
    left = budget - len(header) - len(partial)
    groups = {}
    selected = []
    deferred = []
    truncated = 0

    def add(row, allow_partial=False, *, shortened=False):
        nonlocal left, truncated
        facet, source, text, number, origin = row
        original = text
        columns = table_headers.get((source, number)) if origin == "page" else None
        if columns:
            text = columns[0] + "\n" + text
        if facet == "retired":
            text = "Earlier guidance only. Check the current rule.\n" + text
        if source in support_notes:
            first, separator, details = text.partition("\n")
            text = first + " — " + support_notes[source] + separator + details
        if origin == "decision":
            if source in flagged:
                text += "\nPossible conflict. Check the evidence."
            elif review.get("counterevidence_truncated"):
                text += "\nConflict review incomplete."
        if source in passage_warnings:
            if "disputed" in passage_warnings[source]:
                text += "\nDisputed support. Check the evidence."
            if "needs review" in passage_warnings[source]:
                text += "\nCheck claim against quotation."
            if "unchecked" in passage_warnings[source]:
                text += "\nCheck quotation before use."
        prefix = f"\n[{source}]" if source and source not in groups else ""
        available = left - len(prefix) - 1
        if len(text) > available:
            # Never silently reverse meaning by cutting a correction or constraint.
            if (columns or not allow_partial or available < 20 or facet in ("correction", "constraint", "procedure", "trial", "recurrence", "recovery", "retired")
                    or source in support_notes or source in passage_warnings or CONDITION.search(text)
                    or includes_revision(text) or "\nConditions — " in text
                    or origin == "outcome" and "\nCheck the outcome rating." in text
                    or origin == "decision" and ("\nForecast — " in text or "\nSuccess criterion — " in text or source in flagged
                                                 or review.get("counterevidence_truncated"))
                    or text.lstrip().startswith(("```", "~~~"))):
                return False
            text = text[:available-1].rstrip() + "…"
            truncated += 1
        if (displayed is not None and not shortened and facet not in ("retired", "recovery", "recurrence")
                and origin != "warning" and (columns or text.startswith(original)) and not includes_revision(original)):
            displayed.add(" ".join(original.split()))
        groups.setdefault(source, []).append(prefix + "\n" + text)
        left -= len(prefix) + 1 + len(text)
        entry = dict(kind=facet, source=source, line=number, origin=origin)
        if origin == "page":
            if columns:
                entry["header_line"] = columns[1]
            if page_excerpts is not None:
                # Keep the actual displayed span for scoring, without parsing source markers out of untrusted prose.
                excerpt = text.partition("\n")[2] if facet in ("recovery", "retired") else text
                page_excerpts.setdefault(source, []).append(original if columns else excerpt)
            if facet == "recovery":
                entry["recovery_key"] = recovery_token
            entry["reasons"] = hit_info[source].get("reasons", ["project focus"])
            entry["citations"] = [r for r in pages[source]["refs"] if r.startswith(("raw/", "inbox/"))]
        selected.append(entry)
        return True

    # Give a long checkpoint or note a chance to expand only after shorter essentials.
    allowance = max(60, left // 3)
    # Reserve the records and their source labels before expanding the leading note.
    # Keep the original allowance when warnings may add text to a record.
    lead = next((row for row in ordered if row[0] == "match"), None)
    reserve = sum(len(source) + len(text) + 4 for _, source, text, _, kind in ordered if kind != "page")
    for row in ordered:
        columns = table_headers.get((row[1], row[3]), ("", None))[0]
        if (columns and row[0] == "match" and len(columns) + len(row[2]) + len(row[1]) + 6 <= left - reserve
                and add(row)):
            continue
        if row[2].lstrip().startswith(("```", "~~~")):
            if not add(row):
                deferred.append(row)
            continue
        if row[0] == "match" and len(row[2]) > allowance:
            # Keep a complete matching sentence when the paragraph would crowd
            # out the rest of the handoff. Leave its original line locator intact.
            # Reserve room for competing sources unless the passage covers the whole question.
            complete = query_terms and query_terms <= passage_words(row[2])
            limit = max(allowance, left // 2) if complete else allowance
            if (tokens and row is lead and strengths[row[1], row[3]][1] >= 2
                    and not risks and not flagged and not review.get("counterevidence_truncated")):
                room = left - reserve - len(row[1]) - 8  # source label and possible ellipses
                # Let a close phrase match keep nearby qualifications without crowding out other sources.
                _, score, adjacent, *_ = strengths[row[1], row[3]]
                cap = 450 if score >= 3 else 300
                if adjacent >= 2:
                    cap = max(cap, 3 * budget // 5)
                limit = max(limit, min(cap, 3 * left // 4, room))
            if columns:
                limit = min(limit, left - reserve - len(columns) - len(row[1]) - 10)
            excerpt = matching_excerpt(row[2], query_terms, passage_words, limit)
            if add((row[0], row[1], excerpt, row[3], row[4]), shortened=excerpt != row[2]):
                truncated += int(excerpt != row[2])
                continue
        if (len(row[2]) > allowance and row[0] not in ("correction", "constraint", "recurrence")) or not add(row):
            deferred.append(row)
    for row in deferred:
        if left < 1:
            break
        add(row, allow_partial=True)
    omitted = len(candidates) - len(selected)
    body = "".join("".join(blocks) for blocks in groups.values())
    visible = {entry["source"] for entry in selected if entry["origin"] != "page"}
    relevant = [item for item in items if item["id"] in visible]
    shown = decision_ids & visible
    if shown != decision_ids:
        review = decision_conflicts(items, shown)
    # Carry the premise into focused handoffs without copying a private explanation or raw text.
    by_id = {item["id"]: item for item in items}
    omitted_warnings = 0
    for risk in risks:
        if "passage_status" not in risk:
            continue
        key, = risk["direct"]
        affected = shown.intersection(risk["affected"])
        if not affected or key not in by_id:
            continue
        claim = by_id[key]
        reference = claim["evidence"]
        if "#" not in reference and claim.get("locator"):
            reference += "#" + claim["locator"]
        reason = "Disputed support" if risk["state"] == "disputed" else "Quotation needs review"
        targets = ", ".join(f"[{target}]" for target in sorted(affected))
        premise = f"[{key}]" if key in visible else f"[{key}] {record_line(claim)}"
        detail = f"\n{reason} for {targets}\n{premise}\n{reference}"
        if risk["passage_status"] == "interpretation":
            detail += "\n" + risk["reason"]
        if len(detail) <= left:
            body += detail
            left -= len(detail)
        else:
            omitted_warnings += 1
    # Keep source paths in portable Markdown when space permits. The structured
    # response always retains the citation list even under a very small budget.
    citations = sorted({ref for entry in selected for ref in entry.get("citations", [])})
    if citations:
        suffix = "\nCited sources (unverified)\n" + "\n".join(citations)
        if len(suffix) <= left:
            body += suffix
            left -= len(suffix)
    # Keep objections separate from supporting evidence. Never cut a statement in half.
    skipped = 0
    for check in review.get("counterevidence", []):
        comparison = portable_comparison(check)
        if len(comparison) > left:
            skipped += 1
            continue
        body += comparison
        left -= len(comparison)
    if review:
        review["omitted_comparisons"] = skipped
    if omitted or truncated or skipped or omitted_warnings or review.get("counterevidence_truncated"):
        header += partial
    result = header + body
    status = "available"
    if not candidates:
        status = "no_matches"
        result = ("No matching historical notes are visible." if historical else
                  "No matching project context is visible." if query else
                  "No prior work is visible to resume. The next step is unknown.")
    elif not any(entry["origin"] != "warning" for entry in selected):
        status = "budget_exceeded"
        subject = "Historical notes" if historical else "Project context"
        result = f"{subject} exceeded the handoff budget.{evidence_warning}{partial}"
    challenges = list(challenge_questions(relevant))[:5]
    guidance = {}
    if challenges:
        guidance["challenge_guidance"] = "Optional questions for reflection. No tasks are assigned by these questions."
        if not any(entry["kind"] == "next" for entry in selected):
            guidance["next_step_status"] = "No explicit next step is shown."
    # Give the sourced handoff the final position after optional reflection prompts.
    return dict(**review, version=1, project=project, context_status=status,
                evidence_alerts=risks, omitted=omitted, omitted_warnings=omitted_warnings, truncated=truncated,
                included=selected, reminders=due,
                challenges=challenges, **guidance,
                review_pairs=list(possible_conflicts([r for r in relevant if r["kind"] in
                                                      ("claim", "hypothesis", "assumption")]))[:5],
                missing=sorted(set(counts) - {entry["kind"] for entry in selected}), package=result)


# Interpret explicit statements conservatively. These rules only create review suggestions.
DECISION_PHRASE = r"(?P<actor>we|i) (?:have )?(?:decided|agreed|chose|selected|settled on)\b"
REVISED_DECISION = re.compile(rf"^actually,? {DECISION_PHRASE} [^\n]+? instead[.!]?$", re.I)
QUOTED_VALUE = r"""(?:"[^"]+"|“[^”]+”|'[^']+'|‘[^’]+’)"""
PHRASING = (
    ("decision", DECISION_PHRASE),
    ("preference", r"i (?:prefer|would rather|always use)\b"),
    ("correction", r"(?:actually,|correction[,:]|i was wrong\b|we were wrong\b)"),
    ("assumption", r"(?:(?:we|i) (?:assume|assumed|expect)|assuming)\b"),
    ("intention", r"(?:next[ ,]+)?(?:i|we)(?: will|'ll| plan to| need to)\b"),
    ("lesson", r"(?:(?:we|i) (?:learned|learnt|found out)|(?:the |a )?(?:important |key )?takeaway was)\b"),
    ("question", r"(?:how|why|what|when|where|can|should|which|who|does|is|are)\b.*\?$"),
)
SENSITIVE = re.compile(r"\b(?:password|passphrase|secret|api[-_ ]?key|access[-_ ]?token|private key)\b", re.I)


KINDS = ("checkpoint", "preference", "concept", "experience", "procedure", "intention",
         "correction", "claim", "assumption", "decision", "question", "hypothesis", "card", "lesson")
LABEL_ALIASES = {"action": "intention", "follow-up": "intention", "insight": "concept",
                 "disagreement": "question", "next": "intention", "commitment": "intention"}
MEMORY_LABEL = re.compile(r"^(?:" + "|".join((*KINDS, *LABEL_ALIASES)) + r")\s*:\s*", re.I)


# Treat an unfamiliar timestamped speaker as a non-user turn.
TURN_TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s?[ap]m)?"
SPEAKER = re.compile(
    rf"^(?:#{{1,6}}\s+)?(?:\[{TURN_TIME}\]\s*|{TURN_TIME}\s+)?(?:\*\*)?"
    r"(?:(?P<user>user|human|you|me)|assistant|chatgpt|gemini|claude|codex|system|developer|tool|ai)"
    r"(?: said)?(?:\*\*)?(?::(?:\*\*)?\s*|$)", re.I)
TIMED_SPEAKER = re.compile(
    rf"^(?:#{{1,6}}\s+)?(?:\[{TURN_TIME}\]\s*|{TURN_TIME}\s+)(?:\*\*)?[^\W\d_][\w-]*(?:\*\*)?:", re.I)
SESSION_NAME = r"(?:this|the|today['’]s) (?:session|conversation|chat)"
SESSION_VETO = re.compile(
    r"^(?:assistant,? |[^\W\d_]+, )?(?:actually,? )?(?:please )?(?:"
    r"(?:(?:do not|don['’]t|never)|(?:can|could|would) you (?:please )?not|"
    r"i (?:do not|don['’]t) want you to) "
    r"(?:save|record|remember|store|keep) "
    rf"(?:(?:(?:anything|any notes) (?:from|about) )?{SESSION_NAME}\b|"
    r"(?:any of this|anything(?: from this)?|this)(?:,? please)?[.!?]*$)|"
    rf"(?:let['’]s )?(?:leave|keep) {SESSION_NAME} (?:unsaved|off the record)\b|"
    rf"{SESSION_NAME} is off the record\b)", re.I)
WITHDRAW_KIND = (r"statement|point|decision|message|assumption|commitment|intention|preference|lesson|takeaway|"
                 r"question|correction|forecast|trial plan|outcome|result|prediction|claim|hypothesis|experience")
RETRACT = re.compile(
    r"^(?:actually,? )?(?:please )?(?:i take that back|i changed my mind|"
    rf"(?:this|that|the previous|the preceding) (?P<passive>{WITHDRAW_KIND}|rule) "
    r"(?:is|was|has been) (?:withdrawn|retracted|rescinded|revoked)|"
    r"(?:(?:scratch|cancel|ignore|withdraw|forget|disregard)|(?:do not|don't|don’t) (?:save|remember|keep|record)) "
    rf"(?:that(?: (?P<that>{WITHDRAW_KIND}))?|(?:my |the )?(?:last|previous) (?P<last>{WITHDRAW_KIND})))"
    r"(?:[.!?]+$|$|[,;:—-]\s*)", re.I)
SKIP_LINE = re.compile(r"^(?:please )?(?:do not|don't|don’t) (?:save|remember|record|keep) this\b", re.I)
NAMED_WITHDRAWAL = re.compile(
    r"""(?:actually,? )?(?:please )?(?:scratch|cancel|ignore|withdraw|forget|disregard|"""
    r"""(?:do not|don't|don’t) (?:save|remember|keep|record))\s+(?=["'“‘])""", re.I)
WITHDRAWN_QUOTE = re.compile(rf"""({QUOTED_VALUE})(?:[.!?]+|(?<=[.!?]["'”’])|$)(?=\s|$)""")


def whole_entry(text):
    """A reviewable action and its details must be removed together."""
    if STRUCTURED_DECISION.match(text):
        return "forecast" if re.search(rf"\b{PROBABILITY_CUE}\b", text, re.I) else "decision"
    if PAST_WORK.match(text):
        return "experience"
    if DECISION_OUTCOME.match(text) or TRIAL_OUTCOME.match(text):
        return "outcome"
    if TRIAL_REQUEST.match(text):
        return "trial plan"
    if match := REPLACEMENT.match(text):
        return match["kind"].casefold()
    if match := re.match(r"^([\w-]+):", text):
        label = match[1].casefold()
        return LABEL_ALIASES.get(label, label)
    return None


def sentence_kind(sentence):
    if COMMITMENT_UPDATE.fullmatch(sentence):
        return "intention"
    if REVISED_DECISION.fullmatch(re.split(r"(?<=[.!?])\s+", sentence, maxsplit=1)[0]):
        return "decision"
    return next((kind for kind, pattern in PHRASING if re.match(pattern, sentence, re.I)), None)


def remove_span(kept, i, start, end):
    turn, number, text = kept[i]
    left, right = text[:start].rstrip(), text[end:].lstrip()
    replacement = [(turn, number, left)] if left else []
    if right:
        replacement.append((turn, number + text[:-len(right)].count("\n"), right))
    kept[i:i+1] = replacement


SESSION_EDIT = re.compile(
    r"""(?:actually,? )?(?:please )?(?:replace|change|correct|update)\s+(?=["'“‘])""", re.I)


def withdraw_quote(kept, quote, *, complete=False):
    """Only a unique complete entry or its opening can identify a withdrawal."""
    found = None
    for i, (_, _, text) in enumerate(kept):
        spans = [(0, len(text))] if whole_entry(text) else statement_spans(text)
        for start, end in spans:
            statement = text[start:end]
            choices = [statement.replace("\n", " ")] if complete else [
                statement, re.split(r"(?<=[.!?])\s+", statement, maxsplit=1)[0]]
            if any(quote in (choice, choice.removesuffix(".")) for choice in choices):
                if found:
                    return False
                found = i, start, end
    if not found:
        return False
    remove_span(kept, *found)
    return True


def revise_selected_statement(kept, line, edit):
    """Resolve a quoted edit within the selected conversation, never against saved memory."""
    change = QUOTED_CHANGE.fullmatch(line, edit.end())
    if not change:
        return None
    old, new = (change[key][1:-1] for key in ("old", "new"))
    kind = sentence_kind(old)
    if (kind not in ("decision", "preference", "intention", "assumption", "lesson")
            or sentence_kind(new) != kind or len(list(statement_spans(new))) != 1
            or includes_revision(new) or COMMITMENT_UPDATE.fullmatch(new)
            or not withdraw_quote(kept, old, complete=True)):
        return None
    return new


def withdraw_adjacent_decision(kept, index, turn, actor):
    if not kept:
        return False
    previous_turn, line, text = kept[-1]
    if (turn and turn != previous_turn) or index - line - text.count("\n") > 1:
        return False
    if whole_entry(text):
        return False
    start, end = list(statement_spans(text))[-1]
    previous = text[start:end]
    subject = re.match(rf"(?:actually,? )?{DECISION_PHRASE}", previous, re.I)
    if not subject or subject["actor"].casefold() != actor.casefold() or sentence_kind(previous) != "decision":
        return False
    remove_span(kept, len(kept) - 1, start, end)
    return True


def withdraw(kept, target):
    if not kept:
        return True
    if target == "message":
        turn = kept[-1][0]
        while kept and kept[-1][0] == turn:
            kept.pop()
        return True
    target = {"commitment": "intention", "takeaway": "lesson", "result": "outcome",
              "prediction": "forecast"}.get(target, target)
    for i in range(len(kept) - 1, -1, -1):
        turn, index, text = kept[i]
        entry = whole_entry(text)
        spans = [(0, len(text))] if entry else list(statement_spans(text))
        for start, end in reversed(spans):
            kind = entry or sentence_kind(text[start:end])
            if (target in (None, "statement", "point", kind) or (target == "decision" and kind == "forecast")
                    or (target == "outcome" and kind == "experience")):
                remove_span(kept, i, start, end)
                return True
            if not kind:
                # Unknown prose might itself be the intended target. Never send it for inference.
                return False
    return False


def checkpoint_warning(text):
    """A manual checkpoint is stored verbatim. Never save filtered-out text with it."""
    warnings = []
    review_lines(text, warnings, checkpoint=True)
    if warnings:
        return "Nothing saved. " + warnings[0] + " A direct checkpoint must be safe to keep in full."
    return ""


def review_turns(text, warnings, checkpoint):
    """Resolve speaker and example boundaries before interpreting user headings."""
    turns = []
    fence = None
    turn = None
    user_turn = True
    for index, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not fence and (checkpoint or not raw.startswith(("    ", "\t"))):
            line = re.sub(r"^[-*]\s+", "", line)
            speaker = SPEAKER.match(line) or TIMED_SPEAKER.match(line)
            if speaker:
                user_turn = bool(speaker.groupdict().get("user"))
                if checkpoint and not user_turn:
                    warnings.append("Assistant or tool turns need a separate conversation review.")
                    return []
                turn = index
                line = line[speaker.end():].strip()
                if not line:
                    continue
        marker = re.match(r"^([~]{3,}|[\x60]{3,})", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif line.startswith(fence) and not line.strip(fence[0]):
                fence = None
            continue
        sensitive = SENSITIVE.search(line)
        if checkpoint and sensitive:
            warnings.append("The checkpoint may contain sensitive material.")
            return []
        if fence or not user_turn or line.startswith(">") or (not checkpoint and raw.startswith(("    ", "\t"))):
            continue
        turns.append((index, turn, line, sensitive))
    return turns


def review_lines(text, warnings, *, checkpoint=False):
    """Resolve explicit speaker turns and withdrawals before any candidate reaches a classifier."""
    kept = []
    private = False
    withdrawn = 0
    skipped = False

    def retain(fragment):
        # Only join adjacent physical lines in the same speaker turn. Never jump
        # over a private line, a removed span or the beginning of a new turn.
        if (STRUCTURED_DECISION.match(fragment) or DECISION_FIELD.match(fragment)
                or (CONDITION.match(fragment) and kept and DECISION_OPENING.match(kept[-1][2]))):
            # Keep a later explicit commitment or lesson separate from the review fields.
            for left, right in statement_spans(fragment):
                sentence = fragment[left:right]
                if left and not DECISION_FIELD.match(sentence) and sentence_kind(sentence) in ("intention", "lesson"):
                    retain_part(fragment[:left].rstrip())
                    fragment = fragment[left:]
                    break
        retain_part(fragment)

    def retain_part(fragment):
        if kept and not start and index != turn and (CONDITION.match(fragment) or DECISION_FIELD.match(fragment)):
            previous_turn, number, previous = kept[-1]
            if (turn is None or previous_turn == turn) and number + previous.count("\n") + 1 == index:
                if DECISION_OPENING.match(previous) and (
                        DECISION_FIELD.match(fragment) or
                        (CONDITION.match(fragment) and STRUCTURED_DECISION.match(previous + "\n" + fragment))):
                    kept[-1] = previous_turn, number, previous + "\n" + fragment
                    return
                if CONDITION.match(fragment):
                    _, end = next(statement_spans(fragment))
                    kept[-1] = previous_turn, number, previous + "\n" + fragment[:end]
                    fragment = fragment[end:].lstrip()
        if fragment:
            kept.append((turn or index, index, fragment))

    turns = review_turns(text, warnings, checkpoint)
    historical = set(retired_lines(line for _, _, line, _ in turns))
    if historical:
        warnings.append("Historical guidance was excluded. Review the current statements before saving.")
    for number, (index, turn, line, sensitive) in enumerate(turns, 1):
        # Retain original line numbers and verbatim spans, including replacements on the same line.
        if sensitive and (CONDITION.match(line) or DECISION_FIELD.match(line)):
            warnings.append("A sensitive condition was excluded. Select a complete statement safe to review.")
            return []
        omit_rest = False
        start = offset = 0
        for match in re.finditer(r"""(?<=[.!?])\s+|(?<=[.!?]["'”’])\s+|$""", line):
            sentence = line[offset:match.start()]
            position, offset = offset, match.end()
            if position < start:
                continue
            # Match privacy instructions after a memory label without modifying the source span.
            label = MEMORY_LABEL.match(sentence)
            prefix = label.end() if label else 0
            control = sentence[prefix:]
            if SESSION_VETO.match(" ".join(control.split())):
                warnings.append("The selected conversation asks not to be saved. No changes proposed.")
                return []
            if omit_rest:
                continue
            if private:
                if re.fullmatch(r"back on the record[.!:]?", sentence, re.I):
                    private = False
                start = offset
                continue
            off_record = re.match(r"^(?:this is )?off the record\b", control, re.I)
            omit = SKIP_LINE.match(control)
            if number in historical and not (off_record or omit):
                continue
            if edit := SESSION_EDIT.match(line, position + prefix):
                replacement = None if sensitive or position or prefix else revise_selected_statement(kept, line, edit)
                if not replacement:
                    warnings.append("Correction unclear. Select the final statements or quote one complete earlier "
                                    "statement with its conditions and one replacement on a separate line.")
                    return []
                retain(replacement)
                withdrawn += 1
                start = len(line)
                break
            retract = RETRACT.match(control)
            named = NAMED_WITHDRAWAL.match(line, position + prefix)
            revised = REVISED_DECISION.fullmatch(sentence)
            if not (off_record or omit or retract or named or revised):
                continue
            if number not in historical and not sensitive and line[start:position].strip():
                retain(line[start:position].strip())
            start = offset
            if named or revised:
                if named:
                    selected = WITHDRAWN_QUOTE.match(line, named.end())
                    resolved = selected and withdraw_quote(kept, selected[1][1:-1])
                    if selected:
                        start = selected.end()
                else:
                    resolved = not sensitive and withdraw_adjacent_decision(kept, index, turn, revised["actor"])
                    start = position
                if not resolved:
                    warnings.append("Withdrawal unclear. Select the final statements or quote one exact earlier statement.")
                    return []
                withdrawn += 1
            elif retract:
                withdrawn += 1
                target = retract["that"] or retract["last"] or retract["passive"]
                if target and target.casefold() == "rule":
                    target = "statement"
                if not withdraw(kept, target.casefold() if target else None):
                    warnings.append("Withdrawal unclear. Select just the material you still want reviewed.")
                    return []
                start = position + prefix + retract.end()
            else:
                skipped = True
                if omit:
                    omit_rest = True
                else:
                    private = True
        if number not in historical and not (sensitive or private or omit_rest) and line[start:].strip():
            retain(line[start:].strip())
    if any(CONDITION.match(fragment) for _, _, fragment in kept):
        warnings.append("A condition has no clear target. Select the statement and its condition together.")
        return []
    if withdrawn:
        warnings.append("Withdrawal detected. Check that the intended statements were omitted. "
                        "Existing records are unchanged.")
    if skipped:
        warnings.append("Material marked private was excluded.")
    return [(index, line) for _, index, line in kept]


TRIAL_OUTCOME = re.compile(r"^(?P<later>(?:we|i) now know (?:that )?)?(?:the |our |my )"
                           r"(?P<topic>.{1,100}?) trial (?:on|for|with) ", re.I)
DECISION_START = r"^(?:for ([^,.\n]{1,100}),[ \t]+)?(?:we|i) (?:decided|chose|agreed|have (?:decided|chosen|agreed)) to "
SUCCESS_CUE = (r"(?:success (?:means|looks like)|(?:we|i)(?: will|['’]ll) know (?:it|this) "
               r"(?:worked|was a success) (?:if|when))")
PROBABILITY_CUE = r"(?:i|we) give it"
DATE_CUE = r"(?:check back|remind me(?! to\b)|review this)"
DECISION_FIELD = re.compile(rf"(?:(?:{SUCCESS_CUE}|{PROBABILITY_CUE}|{DATE_CUE})\b|(?:constraints?|conditions?):)", re.I)
DECISION_OPENING = re.compile(DECISION_START, re.I)
# A spoken condition can occupy the physical line before the criterion.
STRUCTURED_DECISION = re.compile(
    DECISION_START + rf"(?=[^\n]*(?:\n{CONDITION.pattern}[^\n]*)*(?:\.[ \t]+|\n){DECISION_FIELD.pattern})", re.I)
DECISION_OUTCOME = re.compile(
    r"^(?P<later>(?:we|i) now know (?:that )?)?(?:the|our|my) (?:(?P<topic>.{1,100}?) )?decision "
    rf"(?:(?:to (?P<action>[^\n]+?)|(?P<quote>{QUOTED_VALUE})) )?"
    r"(?P<result>worked|succeeded|failed|closed without a rating)\b", re.I)


DECISION_DETAIL = r"(?:[^.!?]|(?<=\d)\.(?=\d))+"


COUNT_WORDS = {word: n for n, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
COUNT_WORDS["a"] = 1
INTERVAL = rf"in (?:{'|'.join(COUNT_WORDS)}|[1-9][0-9]{{0,3}}) (?:days?|weeks?|months?)"
REVIEW_TIME = rf"(?:tomorrow|{INTERVAL}|(?:on )?{CALENDAR_DAY})"


def review_day(phrase, today):
    """Resolve explicit English dates without depending on the machine's locale."""
    phrase = phrase.casefold()
    if not re.fullmatch(REVIEW_TIME, phrase):
        raise ValueError
    if phrase == "tomorrow":
        return today + timedelta(days=1)
    if phrase.startswith("in "):
        _, count, unit = phrase.split()
        n = int(count) if count.isdigit() else COUNT_WORDS[count]
        if unit.endswith("s") != (n != 1):
            raise ValueError
        if unit.startswith("month"):
            years, month = divmod(today.month - 1 + n, 12)
            return today.replace(year=today.year + years, month=month + 1)
        return today + timedelta(days=n * (7 if unit.startswith("week") else 1))
    return calendar_date(phrase.removeprefix("on "))


def structured_decision(line, index, match, warnings, today):
    """Keep one explicit criterion, its limits and review date in one attributable proposal."""
    parts = re.split(r"\.\s+|\n", line[match.end():].removesuffix("."))
    action, *fields = [part.strip() for part in parts]
    topic = " ".join((match[1] or "").casefold().split())
    row = dict(kind="decision", line=index, text=action)
    if topic:
        row["topic"] = topic
    if "\n" in line:
        row["end_line"] = index + line.count("\n")
    valid = bool((topic or match[1] is None) and words(action) and re.fullmatch(DECISION_DETAIL, action))
    for field in fields:
        if re.match(DATE_CUE, field, re.I):
            when = re.fullmatch(rf"{DATE_CUE} (.+)", field, re.I)
            try:
                if not when or "due" in row:
                    raise ValueError
                row["due"] = review_day(when[1], today).isoformat()
            except (ValueError, OverflowError):
                warnings.append(f"Line {index}: give one review date like 'Check back in two weeks' "
                                "or 'Check back on March 15, 2027.'")
                return None
            continue
        if limit := re.fullmatch(rf"(?:constraints?|conditions?):\s*({DECISION_DETAIL})", field, re.I):
            key, value = "constraints", limit[1]
        elif cue := CONDITION.match(field):
            # Keep the qualifier itself, especially negation such as "unless".
            if (not re.fullmatch(DECISION_DETAIL, field)
                    or (not words(field[cue.end():]) and not re.fullmatch(r"only (?:indoors|outdoors)", field, re.I))):
                warnings.append(f"Line {index}: state the complete condition as a statement with the decision.")
                return None
            key, value = "constraints", field
        elif goal := re.fullmatch(rf"{SUCCESS_CUE}\s+({DECISION_DETAIL})", field, re.I):
            key, value = "expected", goal[1]
        elif forecast := re.fullmatch(rf"{PROBABILITY_CUE} (?:an? )?([0-9]{{1,3}})(?:%| percent)"
                                      rf" chance of ({DECISION_DETAIL})", field, re.I):
            key, value = "expected", forecast[2]
            row["confidence"] = int(forecast[1]) / 100
            valid = valid and row["confidence"] <= 1
        else:
            valid = False
            break
        if key == "constraints" and key in row:
            warnings.append(f"Line {index}: combine all conditions into one statement so their relationship is clear.")
            return None
        if key in row or not words(value) or len(value) > 16000:
            valid = False
            break
        row[key] = value.strip()
    if not valid or "expected" not in row:
        warnings.append(f"Line {index}: give one action and one complete success criterion. "
                        "Use a whole percentage from 0 to 100 for a forecast.")
        return None
    return row


def late_rating(target, subject):
    return dict(previous_observation=target["outcome"], previous_close=target["closed"],
                target_version=hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest(),
                effect=f"Approval rates the same {subject} today and clears its reader grants. "
                       "The earlier note remains in private history. Share the new result separately if needed.")


def decision_result(line, index, match, known, warnings, records=()):
    observation = re.fullmatch(r"[.:]\s+((?:[^.!?\n]|(?<=\d)\.(?=\d))+\.?)", line[match.end():])
    topic = topic_key(match["topic"] or "")
    action = match["quote"][1:-1] if match["quote"] else match["action"]
    if (not observation or not words(observation[1]) or len(observation[1]) > 16000
            or not (topic or action) or (match["topic"] and not topic)):
        warnings.append(f"Line {index}: identify one open decision and give one observed result.")
        return None
    outcome = match["result"].casefold()
    unrated = outcome == "closed without a rating"
    if match["later"] and unrated:
        warnings.append(f"Line {index}: a later rating needs a clear success or failure and an observation.")
        return None
    if match["later"]:
        known = [*known, *(r for r in records if r["kind"] == "decision" and r["state"] == "completed"
                           and r.get("result") not in ("pass", "fail") and r.get("closed"))]
    choices = [r for r in known if r["kind"] == "decision"
               and (not topic or topic_key(r.get("topic", "")) == topic)
               and (action is None or r["text"].strip() == action.strip())]
    if not choices:
        status = "open or unrated" if match["later"] else "open"
        warnings.append(f"Line {index}: no matching {status} decision. Check the topic and exact action.")
        return None
    if len(choices) > 1:
        options = [" ".join(f"{r.get('topic') or 'Decision'} — {r['text']}".split()) for r in choices[:5]]
        labels = " | ".join(s if len(s) <= 180 else s[:179] + "…" for s in options)
        extra = f" and {len(choices) - 5} more" if len(choices) > 5 else ""
        warnings.append(f"Line {index}: Which decision do you mean? {labels}{extra}. "
                        "Give the topic and quote the exact action before the result.")
        return None
    target, = choices
    return decision_report(target, index, outcome, observation[1])


def decision_report(target, index, outcome, observation):
    unrated = outcome == "closed without a rating"
    details = dict(effect="Approval closes the decision and keeps the outcome private until separately shared.")
    if unrated:
        details["effect"] = "Approval closes the decision privately without scoring it. Report a rating when the result is known."
    elif target.get("state") == "completed":
        details = late_rating(target, "decision")
    if outcome == "failed" and target.get("topic"):
        details["effect"] += " This failure can withdraw procedures on the same topic."
    return dict(kind="decision_outcome", line=index, task=target["text"], topic=target.get("topic", ""),
                text=observation, result=None if unrated else "fail" if outcome == "failed" else "pass",
                completes=target["id"], outcome_visibility="Private until shared separately", outcome_share=[],
                **{k: target[k] for k in ("confidence", "expected", "constraints") if k in target},
                **details)


def outcome_candidate(line, index, match, known, warnings, records):
    report = re.fullmatch(r"(.+?) (passed|failed|closed without a rating)[.:]\s+(.+)", line[match.end():], re.I)
    if not report or not words(report[3]) or re.search(r"[.!?]\s", report[3]):
        warnings.append(f"Line {index}: give the task, say passed, failed or closed without a rating, then add one observation.")
        return None
    topic, task = match["topic"].strip().casefold(), task_key(report[1])
    result = {"passed": "pass", "failed": "fail", "closed without a rating": None}[report[2].casefold()]
    if match["later"]:
        if not result:
            warnings.append(f"Line {index}: a later rating needs a clear success or failure and an observation.")
            return None
        known = [*known, *(r for r in records if unrated_trial(r))]
    trials = [r for r in known if r["kind"] == "experience" and r.get("tests_draft")
              and r.get("topic", "").strip().casefold() == topic and task_key(r["text"]) == task]
    if len(trials) != 1:
        status = "open or unrated" if match["later"] else "open"
        warnings.append(f"Line {index}: choose one {status} trial by topic and task.")
        return None
    target, = trials
    return trial_report(target, index, result, report[3])


def trial_report(target, index, result, observation):
    topic = target.get("topic", "").strip().casefold()
    details = dict(effect="Approval closes the trial and keeps the outcome private until separately shared. "
                          "Omit this item to leave the trial open.")
    if target.get("state") == "completed":
        details = late_rating(target, "trial")
    elif result is None:
        details["effect"] = "Approval closes the trial privately without scoring it. Report a rating when the result is known."
    if result == "fail":
        details["effect"] += " A failure can withdraw earlier advice."
    return dict(kind="trial_outcome", line=index, text=observation, result=result, completes=target["id"],
                outcome_visibility="Private until shared separately", outcome_share=[],
                task=target["text"], topic=topic, expected=target.get("expected", ""),
                constraints=target.get("constraints", ""), **details)


TRIAL_REQUEST = re.compile(r"^(?:please )?(?:test|try) (?:the |our |my )?(.{1,100}?) procedure (?:on|for|with) ", re.I)
PAST_WORK = re.compile(r"^for ([^,.\n]{1,100}),\s+(?:we|i) tried\s+", re.I)


NUMBERED_REPORT = re.compile(r"^(?:the )?(decision|trial) ([1-9][0-9]{0,6})\b", re.I)


def numbered_report(text, records, clients, selection, warnings):
    """Resolve a follow-up against current grants without guessing from position alone."""
    request = text.strip()
    match = NUMBERED_REPORT.match(request)
    report = re.fullmatch(rf" (worked|passed|succeeded|failed|closed without a rating)[.:]\s+({DECISION_DETAIL}\.?)",
                          request[match.end():], re.I)
    if (not report or not words(report[2]) or len(report[2]) > 16000 or "\n" in request or "\r" in request
            or review_lines(request, []) != [(1, request)]):
        warnings.append("Give one result and one safe observation for the selected decision or trial.")
        return []
    kind, number = match[1].lower(), int(match[2])
    matches = [row for row in records if pending_kind(row) == kind
               and pending_selection(row, number, clients) == selection]
    if len(matches) != 1:
        warnings.append("That choice is missing or out of date. Ask which outcomes are still missing and choose again.")
        return []
    target, = matches
    outcome = report[1].lower()
    if outcome == "closed without a rating" and target["state"] == "completed":
        warnings.append("This item is already closed. Report a result only when you know it.")
        return []
    if kind == "decision":
        return [decision_report(target, 1, outcome, report[2])]
    result = {"failed": "fail", "closed without a rating": None}.get(outcome, "pass")
    return [trial_report(target, 1, result, report[2])]


def past_work_conflict(records, candidate):
    """Avoid bypassing an open plan or counting a completed observation twice."""
    key = task_key(candidate["text"])
    for record in records:
        if (record["kind"] not in ("experience", "decision")
                or record.get("topic", "").strip().casefold() != candidate["topic"]
                or task_key(record["text"]) != key):
            continue
        if record["state"] in ("active", "pending"):
            return True
        if record["state"] == "completed" and task_key(record["outcome"]) == task_key(candidate["outcome"]):
            return True
    return False


def past_work_candidate(line, index, match, records, warnings):
    """Capture a reported observation, never a prospectively planned transfer trial."""
    topic = match[1].strip().casefold()
    parts = re.split(r"\.\s+it (worked|succeeded|failed)\.\s+", line[match.end():], flags=re.I)
    if len(parts) != 3 or not all(words(part) for part in (topic, parts[0], parts[2])):
        warnings.append(f"Line {index}: give one task, 'It worked.' or 'It failed.', and one observed result.")
        return None
    task, result, observation = parts
    if (len(list(statement_spans(task))) != 1 or len(list(statement_spans(observation))) != 1
            or "?" in observation or "?" in task or len(observation) > 16000
            or CONDITION.match(observation)
            or re.match(r"^(?:it (?:worked|succeeded|failed)[.!]?$|(?:i|we|it) will\b)", observation, re.I)):
        warnings.append(f"Line {index}: check the task and observed result separately.")
        return None
    limits = re.split(r"(?<=[.!])\s+", observation, maxsplit=1)
    row = dict(kind="experience", topic=topic, text=task.strip(), line=index, retrospective=True,
               result="fail" if result.casefold() == "failed" else "pass", outcome=limits[0].strip(),
               effect="This past result stays private. It cannot qualify as a planned trial. A failure can withdraw advice.")
    if len(limits) > 1:
        row["constraints"] = limits[1].strip()
    if "\n" in line:
        row["end_line"] = index + line.count("\n")
    if past_work_conflict(records, row):
        warnings.append(f"Line {index}: check for an existing observation or report the result against the open plan.")
        return None
    return row


def trial_candidate(line, index, match, records, warnings):
    parts = re.split(r"[.;]\s+success means\s+", line[match.end():], flags=re.I)
    if len(parts) != 2 or not all(task_key(part) for part in parts):
        warnings.append(f"Line {index}: name a new task and finish with 'Success means ...'.")
        return None
    task, expected = (part.strip().removesuffix(".") for part in parts)
    expected, *conditions = re.split(r"[.;]\s+constraints?:\s*", expected, flags=re.I)
    if len(conditions) > 1 or any(not task_key(part) or re.search(r"[.!?]\s", part)
                                  for part in (task, expected, *conditions)):
        warnings.append(f"Line {index}: give one task, one success criterion and optional constraints.")
        return None
    topic = match[1].strip().casefold()
    draft = next((d for d in procedure_drafts(records) if d["topic"] == topic), None)
    if not draft:
        warnings.append(f"Line {index}: choose an available procedure draft by topic.")
        return None
    if matching_tasks(records, topic, task_key(task)):
        warnings.append(f"Line {index}: choose a different task to test this procedure.")
        return None
    plan = draft["trial_plan"]
    sources = trial_support(plan)
    linked = any(r["id"] in sources and any(r.get(k) for k in ("evidence", "assumptions", "prerequisite"))
                 for r in records)
    checks = setting_checks(task, plan["conditions"])
    proposed = conditions[0] if conditions else ""
    proposed_settings = setting_checks(task, [dict(source=None, constraints=proposed)])
    counts = count_checks(task, plan["conditions"], plan, proposed)
    return dict(kind="experience", line=index, text=task, expected=expected, topic=topic,
                proposed_trial=f"Test the {topic} procedure on {task}. Success means {expected}.",
                tests_draft=draft["draft_id"], checks=plan["checks"], exceptions=plan["exceptions"],
                previous_trials=plan["previous_trials"], requires_source_check=linked,
                conditions=plan["conditions"], setting_checks=checks,
                count_checks=counts, proposed_settings=proposed_settings,
                questions=setting_questions(checks, proposed_settings) + count_questions(counts) + mixed_notice(records, topic),
                **({"constraints": conditions[0]} if conditions else {}),
                effect="Approval records the plan only. Review the outcome separately before considering adoption.")


REPLACEMENT = re.compile(
    r"^(?:correction:\s*)?(?:please )?(?:change|replace|update|correct) (?:my |our |the )?"
    r"(?P<kind>decision|preference|intention|lesson|assumption|correction)\b", re.I)
QUOTED_CHANGE = re.compile(
    rf"\s*:?\s*(?:from\s+)?(?P<old>{QUOTED_VALUE})\s+(?:to|with)\s+(?P<new>{QUOTED_VALUE})[.!?]*$", re.I)


TOPIC_CHANGE = re.compile(r"\s+about (?P<topic>[^.!?:\n]{1,120}?) to (?P<new>\w[^.!?\n]*[.!]?)", re.I)


def topic_key(value):
    return " ".join(value.casefold().split()).removeprefix("the ")


def decision_key(text, topic):
    return topic_key(topic), text.strip().casefold()


def replacement_candidate(line, index, match, known, warnings):
    kind = match["kind"].casefold()
    tail = line[match.end():]
    candidates = [r for r in known if r["kind"] == kind]
    if (quoted := QUOTED_CHANGE.fullmatch(tail)) and quoted["new"][1:-1].strip():
        old, new = quoted["old"][1:-1].strip(), quoted["new"][1:-1].strip()
        matches = [r for r in candidates if r["text"].strip().casefold() == old.casefold()]
    elif (change := TOPIC_CHANGE.fullmatch(tail)) and not re.search(r"\bto\s", change["new"], re.I):
        topic = topic_key(change["topic"])
        new = change["new"].strip()
        matches = [r for r in candidates if topic and topic_key(r.get("topic", "")) == topic]
    else:
        warnings.append(f"Line {index}: name the topic and give one new sentence or quote both versions.")
        return None
    if len(matches) != 1:
        warnings.append(f"Line {index}: could not identify one visible {kind}. Quote both versions to clarify.")
        return None
    target, = matches
    if any(target.get(field) for field in ("assumptions", "evidence", "prerequisite", "quote", "position",
                                          "constraints", "expected", "alternatives", "reason", "locator", "answer",
                                          "classification", "draft_id", "tests_draft", "trial_id")) or "confidence" in target:
        warnings.append(f"Line {index}: review supporting details with the local correction workflow.")
        return None
    if any(r["kind"] == kind and r["text"].strip().casefold() == new.casefold() for r in known):
        warnings.append(f"Line {index}: the proposed wording already exists. Review both items.")
        return None
    return dict(kind=kind, line=index, previous=target["text"], supersedes=target["id"], text=new,
                effect="Approval retires the original for every reader. Only the selected audience gets the revision.",
                **{k: target[k] for k in ("topic", "due", "expires") if k in target})


COMMITMENT_UPDATE = re.compile(
    r"(?:please )?(?:mark (?P<mark>.+?) (?:as )?(?:done|complete)|"
    r"(?:i (?:finished|completed)|i(?:'ve|’ve| have) (?:finished|completed)) (?P<finished>.+?)|"
    r"(?:postpone|defer) (?P<postpone>.+?) until (?P<until>.+?)|"
    rf"remind me to (?P<remind>.+?) (?P<when>{REVIEW_TIME})|(?P<unclear>remind me to .+))"
    r"[.!]?", re.I)


def commitment_key(text):
    value = " ".join(text.casefold().split()).removesuffix(".")
    return re.sub(r"^(?:next[ ,]+)?(?:i|we)(?: will|'ll|’ll| plan to| need to) ", "", value)


def commitment_candidate(match, index, known, today, warnings):
    if match["unclear"]:
        warnings.append(f"Line {index}: reminders surface during work on a UTC date. "
                        "Give one future day, such as 'Remind me to file the report on March 15, 2030.'")
        return None
    subject = next(match[name] for name in ("mark", "finished", "postpone", "remind") if match[name]).strip()
    quoted = re.fullmatch(QUOTED_VALUE, subject)

    normalized = " ".join(subject.casefold().split()).removesuffix(".")
    def matches_subject(text):
        if quoted:
            return text == subject[1:-1]
        if commitment_key(subject) != normalized:
            return " ".join(text.casefold().split()).removesuffix(".") == normalized
        return commitment_key(text) == normalized

    matches = [r for r in known if r["kind"] == "intention" and matches_subject(r["text"])]
    if not matches and match["remind"] and not quoted:
        if (not words(subject)
                or re.search(rf"\b{REVIEW_TIME}\b|\b(?:or|and|until|by|on)$|\bat (?:[0-9]|noon|midnight)", subject, re.I)
                or any(r["kind"] == "intention" and commitment_key(r["text"]) == commitment_key(subject)
                       for r in known)):
            warnings.append(f"Line {index}: give one clear action and one reminder date.")
            return None
        try:
            due = review_day(match["when"], today)
            if due <= today:
                raise ValueError
        except (ValueError, OverflowError):
            warnings.append(f"Line {index}: give a valid future reminder date including the year.")
            return None
        return dict(kind="intention", text=subject, line=index, request=match[0], due=str(due), new_reminder=True)
    if len(matches) != 1:
        warnings.append(f"Line {index}: quote the exact wording of one active commitment in this project.")
        return None
    target, = matches
    row = dict(kind="commitment_update", line=index, updates=target["id"], text=target["text"], request=match[0],
               previous_due=target.get("due"), **{k: target[k] for k in ("topic", "constraints") if k in target})
    when = match["when"] or match["until"]
    if not when:
        return dict(**row, operation="complete", effect="Approval closes this commitment for all readers. "
                    "The completion record stays private.")
    try:
        due = review_day(when, today)
        if due <= today or str(due) <= (target.get("due") or ""):
            raise ValueError
        if target.get("expires") and str(due) >= target["expires"]:
            warnings.append(f"Line {index}: choose a date before the commitment expires.")
            return None
    except (ValueError, OverflowError):
        warnings.append(f"Line {index}: choose tomorrow or a later calendar date such as 2030-06-15 after the current deadline.")
        return None
    return dict(**row, operation="defer", due=str(due),
                effect="Approval hides this commitment for all readers until that UTC date and keeps its existing audience.")


def extract_candidates(text, kinds, unmatched=None, warnings=None, known=(), records=(), today=None):
    today = today or datetime.now(UTC).date()
    mapping = {k: k for k in kinds if k != "card"}
    mapping.update(LABEL_ALIASES)
    for index, line in review_lines(text, warnings if warnings is not None else []):
        if match := PAST_WORK.match(line):
            if warnings is not None and (candidate := past_work_candidate(line, index, match, records, warnings)):
                yield candidate
            continue
        if match := STRUCTURED_DECISION.match(line):
            # Simple transcript imports cannot store the separate fields.
            if warnings is not None and (candidate := structured_decision(line, index, match, warnings, today)):
                yield candidate
            continue
        if re.match(rf"(?:{SUCCESS_CUE}|{PROBABILITY_CUE})\b", line, re.I):
            if warnings is not None:
                warnings.append(f"Line {index}: keep the success criterion or forecast with the decision in the same turn.")
            continue
        if match := DECISION_OUTCOME.match(line):
            if warnings is not None and (candidate := decision_result(line, index, match, known, warnings, records)):
                yield candidate
            continue
        if match := TRIAL_OUTCOME.match(line):
            if warnings is not None:
                candidate = outcome_candidate(line, index, match, known, warnings, records)
                if candidate:
                    yield candidate
            continue
        if match := TRIAL_REQUEST.match(line):
            if warnings is not None:
                candidate = trial_candidate(line, index, match, records, warnings)
                if candidate:
                    yield candidate
            continue
        if match := REPLACEMENT.match(line):
            if warnings is not None:
                candidate = replacement_candidate(line, index, match, known, warnings)
                if candidate:
                    yield candidate
            continue
        key, sep, value = line.partition(":")
        kind = mapping.get(key.strip().casefold()) if sep else None
        if kind and value.strip():
            candidate = dict(kind=kind, text=value.strip(), line=index)
            if "\n" in line:
                candidate["end_line"] = index + line.count("\n")
            yield candidate
            continue
        if re.match(r"^(?:assistant|system|tool|ai):", line, re.I):
            continue
        # Preserve contiguous prose verbatim. A newline separates fragments that were
        # never adjacent, including those on opposite sides of a withdrawal.
        start = 0
        for offset, end in statement_spans(line):
            sentence = line[offset:end]
            if kind := sentence_kind(sentence):
                if unmatched is not None and (fragment := line[start:offset].strip()):
                    unmatched.setdefault(index, []).append(fragment)
                start = end
                if match := COMMITMENT_UPDATE.fullmatch(sentence):
                    if warnings is not None and (candidate := commitment_candidate(match, index, known, today, warnings)):
                        yield candidate
                    continue
                candidate = dict(kind=kind, text=sentence, line=index)
                if "\n" in sentence:
                    candidate["end_line"] = index + sentence.count("\n")
                yield candidate
        if unmatched is not None and start < len(line):
            unmatched.setdefault(index, []).append(line[start:].strip())


SUMMARY_KINDS = ("decision", "intention", "question", "assumption", "lesson")


def summary_text(parts):
    return "\n".join(record_line(row) for row in parts)


def preview_withdrawals(changes, known, records):
    """A new exception changes the trial's draft. Only describe approvals visible to this audience."""
    failures = [r for r in changes if r.get("result") == "fail" and ("completes" in r or r.get("retrospective"))]
    if not failures:
        return
    drafts = procedure_drafts(records)
    for item in known:
        if item["kind"] != "procedure" or not item.get("draft_id"):
            continue
        draft = supported_procedure(item, drafts)
        if not draft:
            continue
        for row in failures:
            if row["topic"].strip().casefold() != draft["topic"]:
                continue
            trial = next(t for t in draft["trials"] if t["id"] == item["trial_id"])
            row.setdefault("procedure_impacts", []).append(dict(
                id=item["id"], topic=draft["topic"], steps=[e["action"] for e in draft["examples"]],
                trial=trial["action"], conditions=item.get("procedure_conditions", [])))


def decision_precedents(changes, records):
    """Show earlier outcomes only in the review. Never add them to a proposed checkpoint."""
    pending = {r["key"]: decision_criterion(r) for r in changes if r["kind"] == "decision" and r.get("expected")}
    if not pending:
        return {}
    criteria = set(pending.values()) - {None}
    metrics = {decision_metric(key) for key in criteria} - {None}
    other_limits = defaultdict(dict)
    latest = defaultdict(dict)
    counts = Counter()
    for row in records:
        if row["kind"] != "decision" or row["state"] != "completed" or row.get("result") not in ("pass", "fail"):
            continue
        key = decision_criterion(row)
        metric = decision_metric(key)
        if metric in metrics:
            by_target = other_limits[metric]
            if key not in by_target or row.get("closed", "") >= by_target[key].get("closed", ""):
                by_target[key] = row
        if key not in criteria:
            continue
        counts[key] += 1
        result = row["result"]
        prior = latest[key].get(result)
        if not prior or row.get("closed", "") >= prior.get("closed", ""):
            latest[key][result] = row

    def example(row):
        return {k: row[k] for k in ("id", "closed", "text", "expected", "constraints", "result", "outcome") if k in row}

    reviews = {}
    remaining = 6
    for number, key in pending.items():
        if not counts[key]:
            continue
        examples = []
        for result in ("fail", "pass"):
            if remaining and (row := latest[key].get(result)):
                examples.append(example(row))
                remaining -= 1
        reviews[number] = dict(examples=examples, omitted=counts[key] - len(examples))
    # Equivalent targets get the first slots. Never count a different target as a match.
    for number, key in pending.items():
        if not remaining:
            break
        related = other_limits.get(decision_metric(key), {})
        changed = max((r for k, r in related.items() if k != key), key=lambda r: r.get("closed", ""), default=None)
        if changed:
            reviews.setdefault(number, dict(examples=[], omitted=0))["different_target"] = example(changed)
            remaining -= 1
    return reviews


def review_text(packet, warnings):
    """Provide the same human-readable preview to every client, without internal references."""
    lines = ["This is a proposal. Nothing has been saved."]
    audience = ", ".join(packet["share"]) or "private"
    for row in packet["changes"]:
        label = f"{row['key']}. {row['kind'].replace('_', ' ').capitalize()}"
        if "updates" in row:
            action = "Mark done" if row["operation"] == "complete" else f'Postpone until {row["due"]}'
            lines.append(f'{row["key"]}. {action} — {row["text"]}')
            if row["previous_due"]:
                lines.append(f'Current deadline — {row["previous_due"]}')
            lines.append(row["effect"])
        elif row.get("retrospective"):
            result = "failed" if row["result"] == "fail" else "worked"
            lines.append(f'{label} for {row["topic"]} — {row["text"]} ({result}).')
            lines.append(f'Observed — {row["outcome"]}')
            lines.append(row["effect"])
        elif "completes" in row:
            result = {"pass": "passed", "fail": "failed", None: "unrated"}[row["result"]]
            subject = f"for {row['topic']} on " if row["topic"] else "for "
            lines.append(f"{label} {subject}{row['task']} ({result}).")
            if "confidence" in row:
                lines.append(f"Original forecast — {row['confidence'] * 100:g}%")
            lines.append(f"Success criterion — {row.get('expected') or 'unspecified'}")
            if "previous_close" in row:
                lines.append(f'Earlier unrated observation ({row["previous_close"]}) — {row["previous_observation"]}')
            lines.append(f"Observed — {row['text']}")
            if warning := rating_warning(dict(row, outcome=row["text"])):
                lines.append(warning)
            lines.append(row["effect"])
        elif row.get("new_reminder"):
            lines.append(f'{row["key"]}. New commitment ({audience}) — {row["text"]}')
            lines.append(f'Remind during work from {row["due"]} (UTC). No background alert.')
        elif row["kind"] == "decision" and "expected" in row:
            lines.append(f"{row['key']}. {record_line(row)} ({audience})")
            if not row.get("topic"):
                lines.append("No topic supplied. Use the exact action to report the outcome. "
                             "Add a topic to compare earlier decisions.")
            if prior := packet.get("precedents", {}).get(row["key"]):
                if prior["examples"] or prior["omitted"]:
                    lines.append("Earlier reports for this topic and criterion (review only)")
                different = prior.get("different_target")
                for example in prior["examples"] + ([different] if different else []):
                    if example is different:
                        lines.append("Different target (review only). Would this observation meet the new limit?")
                    elif example["expected"].split() != row["expected"].split():
                        lines.append("Equivalent limits. Check measurement precision.")
                    lines.append("Earlier criterion — " + example["expected"])
                    result = "Failed" if example["result"] == "fail" else "Worked"
                    if example is different:
                        result += " against the earlier target"
                    lines.append(f'{result} · {example.get("closed", "date unknown")} · {example["text"]}')
                    if example.get("constraints"):
                        lines.append("Conditions — " + example["constraints"])
                    lines.append("Reported — " + example["outcome"])
                    if warning := rating_warning(example):
                        lines.append(warning)
                if prior["omitted"]:
                    lines.append(f'{prior["omitted"]} matching results omitted. Ask what we learned from past decisions.')
                lines.append("What has changed since then? Which assumption should we check before deciding?")
        elif "tests_draft" in row:
            lines.append(f"{row['key']}. Trial plan ({audience}). {row['proposed_trial']}")
            if row.get("requires_source_check"):
                lines.append("This trial requires a local source check before approval.")
            limits = {c["source"]: condition_text(c) for c in row["conditions"]}
            for heading, examples in (("Earlier example", row["checks"]), ("Earlier failure", row["exceptions"]),
                                      ("Earlier successful trial", row["previous_trials"])):
                for example in examples:
                    lines.append(f"{heading} — {example['action']} → {example['observed']}")
                    if example["source"] in limits:
                        lines.append(limits[example["source"]])
            lines.extend(row["questions"])
            lines.append(row["effect"])
        elif "supersedes" in row:
            if row.get("topic"):
                label += f" about {row['topic']}"
            lines.append(f"{label} ({audience}). Replace “{row['previous']}” with “{row['text']}”.")
            lines.append(row["effect"])
        else:
            lines.append(f"{label} ({audience}) — {row['text']}")
        if row.get("constraints") and not (row["kind"] == "decision" and "expected" in row):
            lines.append(f"Constraints — {row['constraints']}")
        for impact in row.get("procedure_impacts", []):
            lines.append(f'Approval will withdraw this {impact["topic"]} procedure for all readers.')
            lines.append("Steps — " + " → ".join(impact["steps"]))
            lines.append(f'Successful trial — {impact["trial"]}')
            for condition in impact["conditions"]:
                lines.append(f'{condition["task"]} · {condition_text(condition)}')
            lines.append("Review the exception and test the revised procedure before using it again.")
    lines.extend("Warning — " + warning for warning in dict.fromkeys(warnings))
    if packet["changes"]:
        lines.append("Which changes do you approve?")
    else:
        lines.append("No changes to review.")
    return "\n".join(lines)


def session_review(text, project, clients, known, kinds, records=(), *, today=None, selection=None, trial_check=None):
    """Bind the selected change set to the exact reviewed input and its audience."""
    if not text.strip() or len(text.encode()) > 2**20:
        raise ValueError("Select between one character and 1 MiB of session text")
    digest = hashlib.sha256(text.encode()).hexdigest()

    def identity(row):
        if "updates" in row:
            return row["kind"], row["updates"]
        if "completes" in row:
            return row["kind"], row["completes"]
        if row["kind"] == "decision":
            return "decision", decision_key(row["text"], row.get("topic", ""))
        value = task_key(row["text"]) if row["kind"] == "experience" else row["text"].strip().casefold()
        return row["kind"], value

    seen = {identity(r) for r in known}
    changes = []
    unmatched = {}
    warnings = []
    if NUMBERED_REPORT.match(text.strip()):
        direct = numbered_report(text, records, clients, selection, warnings)
    else:
        direct = list(extract_candidates(text, kinds, unmatched, warnings, known, records, today))
    inferred, notices = classify_lines(unmatched, [k for k in kinds if k not in ("checkpoint", "card")])
    warnings.extend(notices)
    reminders = {commitment_key(r["text"]) for r in direct if r.get("new_reminder")}
    if reminders:
        counts = Counter(commitment_key(r["text"]) for r in direct + inferred if r["kind"] == "intention")
        conflicts = {key for key in reminders if counts[key] > 1}
        if conflicts:
            warnings.append("Give each new commitment one reminder date in a separate proposal.")
            def keep(row):
                return row["kind"] != "intention" or commitment_key(row["text"]) not in conflicts
            direct = list(filter(keep, direct))
            inferred = list(filter(keep, inferred))
    duplicates = Counter(identity(r) for r in direct + inferred)
    ambiguous = {identity(r) for r in direct if {"supersedes", "tests_draft", "completes", "expected", "retrospective"} & r.keys()
                 and duplicates[identity(r)] > 1}
    if ambiguous:
        warnings.append("A linked change duplicates another proposal. Preview the intended change separately.")
    def target(row):
        return row.get("supersedes") or row.get("completes") or row.get("updates")

    targets = Counter(target(r) for r in direct if target(r))
    if any(n > 1 for n in targets.values()):
        warnings.append("Multiple changes refer to the same record. Preview the intended change separately.")
        direct = [r for r in direct if targets[target(r)] <= 1]
    source_lines = text.splitlines() if inferred else []

    def source_order(item):
        number = item["line"]
        excerpt = item.get("request", item["text"]).partition("\n")[0]
        return number, source_lines[number - 1].find(excerpt) if source_lines else 0

    for row in sorted(direct + inferred, key=source_order):
        if row.get("requires_source_check") and trial_check and (problem := trial_check(row)):
            warnings.append(f'Line {row["line"]}: {problem}')
            continue
        marker = identity(row)
        if marker in seen or marker in ambiguous:
            continue
        seen.add(marker)
        if len(row["text"]) > 16000 or len(changes) >= 100:
            raise ValueError("Review a shorter session excerpt")
        changes.append(dict(key=str(len(changes) + 1), **row))
    if changes and not any(r["kind"] == "checkpoint" for r in changes):
        parts = [r for r in changes if r["kind"] in SUMMARY_KINDS]
        summary = summary_text(parts)
        if summary and len(summary) <= 16000 and ("checkpoint", summary.casefold()) not in seen:
            changes.append(dict(key=str(len(changes) + 1), kind="checkpoint", text=summary, line=0,
                                summary_keys=[part["key"] for part in parts]))
    preview_withdrawals(changes, known, records)
    scope = json.dumps(known, sort_keys=True, separators=(",", ":")).encode()
    packet = dict(project=project, share=sorted(set(clients)), changes=changes, source=digest,
                  revision=hashlib.sha256(scope).hexdigest())
    if changes and all("completes" in row or row.get("retrospective") or row.get("operation") == "complete" for row in changes):
        packet["review_audience"] = packet["share"]
        packet["share"] = []
    if prior := decision_precedents(changes, records):
        packet["precedents"] = prior
    packet["review_text"] = review_text(packet, warnings)
    encoded = json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()
    result = dict(**packet, warnings=warnings, review_id=hashlib.sha256(encoded).hexdigest(), preview=True, saved=False)
    if any(row["kind"] == "decision" and "confidence" in row for row in changes):
        result.update(requires_approval=True, prompt="Check the probability and intended outcome before saving.")
    elif any(row["kind"] == "decision" and "expected" in row for row in changes):
        result.update(requires_approval=True, prompt="Check the intended outcome before saving.")
    if any("supersedes" in row for row in changes):
        result.update(requires_approval=True,
                      review_status="PROPOSAL ONLY. Nothing has been changed or saved. The original is still active.",
                      prompt="Show the proposed replacement and its effect. Ask the user to approve it before saving.")
    if any("tests_draft" in row for row in changes):
        result.update(requires_approval=True, review_status="Proposal only. Nothing saved or tested.",
                      prompt=(result.get("prompt", "") + " Review the examples, failures, task and success criterion.").strip())
    if any(row.get("retrospective") for row in changes):
        result.update(requires_approval=True, outcome_visibility="Private until shared separately",
                      prompt="Confirm what you tried, the observed result and any limits before saving this past experience.")
    if any("completes" in row for row in changes):
        result.update(requires_approval=True, review_status="Proposal only. No outcome saved.",
                      outcome_visibility="The outcome stays private until shared separately.",
                      prompt=(result.get("prompt", "") + " Compare the observation with the original criterion. "
                              "State that the outcome stays private. Ask before saving it.").strip())
    if any("updates" in row or row.get("new_reminder") for row in changes):
        result.update(requires_approval=True, prompt=(result.get("prompt", "") +
                      " Confirm the exact commitment, date and effect on readers before saving.").strip())
    return result


def words(text):
    return {w for w in re.findall(r"[^\W_]+", text.casefold()) if w not in {
        "the", "an", "a", "on", "for", "is", "of", "and", "in", "with", "to", "what", "how", "do", "we"}}


def topic_matches(row, terms):
    """Require all topic words to avoid matching sibling subjects by one generic term."""
    content = " ".join(row.get(field, "") for field in ("topic", "text", "outcome"))
    return bool(terms) and terms <= words(content)


WARNING_QUESTION = re.compile(
    r"^(?:please |can you |could you )?why (?:(?:is|was|were) (.+?) flagged|did you flag (.+?)|"
    r"(?:does|did) (.+?) need (?:review|another look|to be revisited)|should (?:we|I) revisit (.+?))[?!.]*$", re.I)


def focus_support(items, query, records, selection):
    """Trace only the authorized records behind a subject. Never fetch missing IDs."""
    if query == "":
        return items, dict(unavailable_support=False, support_links=[])
    warning = WARNING_QUESTION.fullmatch(query or "")
    quoted = None
    if warning:
        subject = next(part for part in warning.groups() if part).strip()
        if not re.fullmatch(r"it|(?:this|that|the)(?: decision)?", subject, re.I):
            selection = re.sub(r"^(?:(?:our|my|the) )?decision (?:to |on |about |regarding )?", "", subject, flags=re.I)
            if re.fullmatch(QUOTED_VALUE, selection):
                quoted = selection[1:-1]
            else:
                selection = re.sub(r" decision$", "", selection, flags=re.I)
        query = None
    if query is None:
        exact = re.fullmatch("[0-9a-f]{16}", selection)
        subject = re.sub(r"^(?:(?:our|my|the) )?(?:plans? for|decisions? (?:on|about|regarding)) ",
                         "", selection.strip(), flags=re.I)
        terms = words(subject)
        matches = [r for r in records if r["kind"] == "decision" and r["state"] in ("active", "completed")
                   and (not warning or r["state"] == "active")
                   and (r["text"] == quoted if quoted is not None else
                        r["id"] == selection if exact else topic_matches(r, terms))]
        if len(matches) != 1:
            return [], dict(prompt="Which decision do you mean?", saved=False)
        decision, = matches
        selection = decision["id"]
        if decision["state"] == "completed":
            items = [*items, decision]
        pending = [selection]
        scope = dict(decision_id=selection, decision_check=next(challenge_questions([decision])))
        if warning:
            scope["explain_warning"] = True
        for field in ("expected", "outcome", "result"):
            if decision.get(field):
                scope["decision_check"][field] = decision[field]
        if not decision.get("assumptions") and not decision.get("evidence"):
            scope["gap"] = "No evidence or assumptions are linked to this decision."
    else:
        terms = words(query)
        pending = [row["id"] for row in items if topic_matches(row, terms)]
        scope = dict(topic=query)
    selected, links, unavailable = trace_support(items, pending)
    scope.update(counterevidence_for(items, selected, links))
    return [row for row in items if row["id"] in selected], dict(
        unavailable_support=unavailable, support_links=links, **scope)


def trace_support(items, pending):
    by_id = {row["id"]: row for row in items}
    selected = set()
    unavailable = False
    links = []
    while pending:
        key = pending.pop()
        if key in selected:
            continue
        selected.add(key)
        for field in ("assumptions", "evidence", "prerequisite"):
            for reference in by_id[key].get(field, "").split(","):
                target = reference.strip().partition("#")[0]
                if target in by_id:
                    links.append(dict(record=key, relation=field, support=target, support_kind=by_id[target]["kind"]))
                    pending.append(target)
                elif re.fullmatch("[0-9a-f]{16}", target):
                    unavailable = True
    return selected, links, unavailable


def evidence_pages(pages, items, query):
    if query == "":
        return pages
    terms = words(query or "")
    cited = {ref.strip().partition("#")[0] for item in items for ref in item.get("evidence", "").split(",")}
    return {name: page for name, page in pages.items() if name in cited or terms and terms <= page["terms"]}


RELATED_DECISIONS = re.compile(
    r"(?:please )?(?:find|show|look up) (?:my |our |past |previous )*decisions (?:related|similar) to "
    r"(?P<terms>.+?)(?: page (?P<page>[1-9]\d{0,5}))?[.?!]?", re.I)


def suggested_match(terms, suggestions):
    for query in suggestions:
        if query <= terms:
            return 1, sorted(query)
    # Allow one regular ending only alongside an exact content word. Keep numbers and ratings fixed.
    for query in suggestions:
        missing = query - terms
        anchors = (query & terms) - DECISION_QUALIFIERS - {"passed", "failed", "unrated"}
        if len(missing) != 1 or not any(t.isalpha() for t in anchors):
            continue
        word, = missing
        if len(word) < 4 or not word.isalpha() or word in {"passed", "failed", "unrated"}:
            continue
        endings = ("s", "d") if word.endswith("e") else ("s", "ed", "ing")
        for ending in endings:
            observed = word + ending
            if observed in terms:
                return 2, sorted((query & terms) | {observed})
    return None


DECISION_NUMBER = r"decision ([1-9][0-9]{0,6})"
DECISION_CHECKS = (
    ("evidence", rf"what (?:evidence )?(?:supports|contradicts|challenges|goes against) {DECISION_NUMBER}"),
    ("evidence", rf"check (?:the )?evidence (?:for|behind|against) {DECISION_NUMBER}"),
    ("research", rf"(?:what assumptions are|what are the assumptions|challenge the assumptions) behind {DECISION_NUMBER}"),
    ("research", rf"what (?:could|would) prove {DECISION_NUMBER} wrong"),
)


def numbered_check(query):
    phrase = " ".join((query or "").casefold().split()).rstrip("?.!")
    if warning := WARNING_QUESTION.fullmatch(phrase):
        subject = next(part for part in warning.groups() if part)
        if match := re.fullmatch(DECISION_NUMBER, subject):
            return "evidence", int(match[1])
    for action, pattern in DECISION_CHECKS:
        if match := re.fullmatch(r"(?:please |can you |could you )?" + pattern, phrase):
            return action, int(match[1])
    return None


def selected_decision_query(query):
    # Keep the warning intent while resolving the subject from the validated selection.
    return "Why was that decision flagged?" if WARNING_QUESTION.fullmatch(" ".join(query.split())) else None


def decision_selection(row, number, reader):
    # A read-only reference into the current reader's visible rows. Shorten for conversational copying.
    payload = ["decision-check", reader, number, row]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]


def resolve_decision(records, check, token, reader):
    action, number = check
    if token:
        for row in records:
            if (row["kind"] == "decision" and row["state"] in ("active", "completed")
                    and decision_selection(row, number, reader) == token):
                return row["id"], None
    message = "I can’t verify that decision number. Please search again and choose from the new results."
    field = "evidence_text" if action == "evidence" else "challenge_text"
    return None, dict(saved=False, prompt=message, **{field: message})


def decision_page(reader, phrase, page, alternatives, hits):
    """Detect drift in a read-only search. Authorization always comes from the current records."""
    digest = hashlib.sha256(json.dumps([reader, phrase, page, alternatives]).encode())
    for rank, row, _ in hits:
        digest.update(json.dumps([rank, row], sort_keys=True).encode())
    return json.dumps([digest.hexdigest(), alternatives], ensure_ascii=False, separators=(",", ":"))


def related_decisions(records, match, reader, text):
    """Offer candidates without treating suggested wording as evidence or scored history."""
    phrase = match["terms"].strip()
    page = int(match["page"] or 1)
    rows = [r for r in records if r["kind"] == "decision" and r["state"] in ("active", "completed")]
    lines = []
    literal = SENSITIVE.search(phrase) or re.search(
        r"\b(?:no|not|never|without|except|exclude|excluding|neither|nor)\b|n['’]t\b", phrase, re.I)
    if literal:
        lines.append("Searching the original words only. Check the wording and conditions.")
    direct, suggestions = outcome_queries(phrase, bool(rows) and not literal and not text, lines)
    if text:
        restart = dict(saved=False, decisions=[], decision_choices=[], page=page, total=None,
                       review_text="I can’t verify this page against the current results. Please search again.")
        try:
            if page < 2 or len(text) > 16000:
                return restart
            _, alternatives = json.loads(text)
            if (not isinstance(alternatives, list) or len(alternatives) > 7
                    or alternatives and (literal or len(direct) != 1)
                    or any(not isinstance(group, list) or not group
                           or not all(isinstance(word, str) and word for word in group) for group in alternatives)):
                return restart
            suggestions = [set(group) for group in alternatives]
        except (TypeError, ValueError, RecursionError):
            return restart
    useful = [q for q in suggestions if any(t.isalpha() and t not in DECISION_QUALIFIERS for t in q)]
    if suggestions and not useful:
        lines.append("Suggestions were too general. Searching the original words only.")
    hits = []
    for row in rows:
        terms = outcome_terms(" ".join(row.get(k, "") for k in ("topic", "text", "constraints", "expected", "outcome")))
        if any(q <= terms for q in direct):
            hits.append((0, row, None))
        elif found := suggested_match(terms, useful):
            rank, matched = found
            hits.append((rank, row, matched))
    hits.sort(key=lambda hit: hit[0])
    alternatives = [sorted(group) for group in useful]
    if text:
        if text != decision_page(reader, phrase, page, alternatives, hits):
            return restart
        lines.append("Reusing the earlier search wording." if useful else "Searching the original words only.")
    start = (page - 1) * 5
    shown = [(row, matched) for _, row, matched in hits[start:start + 5]]
    lines.append(f"Found {len(hits)} visible decisions. Page {page}.")
    if any(terms for _, terms in shown):
        lines.append("Related wording suggests a possible connection. Check the original decision before relying on it.")
    for number, (row, terms) in enumerate(shown, start + 1):
        label = "Related wording — " + ", ".join(terms) if terms else "Original words"
        lines.append(f"{number}. {label} ({row['state']})\n{record_line(row)}")
        if row.get("outcome"):
            lines.append("Reported outcome — " + row["outcome"])
            if warning := rating_warning(row):
                lines.append(warning)
    if not hits:
        lines.append("Try another description or give alternatives joined by ‘or’.")
    continuation = {}
    if start + len(shown) < len(hits):
        query = f"Find decisions related to {phrase} page {page + 1}"
        token = decision_page(reader, phrase, page + 1, alternatives, hits)
        if len(query) <= 4096 and len(token) <= 16000:
            continuation["next_page"] = dict(query=query, text=token)
            lines.append("Ask for the next page to continue this search.")
        else:
            lines.append(f"Ask for page {page + 1} with the same question. Suggested words may change.")
    choices = [dict(number=n, selection=decision_selection(row, n, reader))
               for n, (row, _) in enumerate(shown, start + 1)]
    if choices:
        lines.append(f"Ask “What evidence supports decision {start + 1}?” or choose another number.")
    return dict(saved=False, total=len(hits), page=page, decisions=[r for r, _ in shown], decision_choices=choices,
                matched_alternatives=[terms for _, terms in shown], review_text="\n".join(lines), **continuation)


def decisions(records, query, *, related=False, reader=None, text=""):
    if query and not related:
        if match := RELATED_DECISIONS.fullmatch(query.strip()):
            return related_decisions(records, match, reader, text)
        intent, subject = route_request(query)
        if intent == "decisions" and subject:
            query = subject
    topics = words(query)
    choices = [r for r in records if r["kind"] in ("decision", "lesson", "experience")
               and r["state"] in ("active", "completed")
               and (not query or topic_matches(r, topics)
                    or related and topics & words(r["text"] + " " + r.get("outcome", "")))]
    scored = [(r["confidence"] - int(r["result"] == "pass")) ** 2 for r in choices
              if r["kind"] == "decision" and r.get("result") in ("pass", "fail") and "confidence" in r]
    failed_topics = Counter(r["topic"] for r in choices if r.get("result") == "fail" and r.get("topic"))
    return dict(decisions=choices, predictions=len(scored),
                recurring_failures={topic: n for topic, n in failed_topics.items() if n >= 2},
                brier_score=round(sum(scored) / len(scored), 4) if scored else None,
                revisit=[r["id"] for r in choices if r.get("result") == "fail"])


SCOPE_MARKERS = re.compile(
    rf"\b{CALENDAR_DAY}\b|"
    r"\b(?:^(?:19|20)\d{2}(?=[: ])|(?:in|during|since|until|from|by|for|before|after) (?:19|20)\d{2}(?!-\d)"
    r"|(?:batch|room|station|sensor|site|group|phase|version|sample|cohort|unit|model) #?\d+(?:\.\d+)*"
    r"|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?"
    r"|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?) \d{1,4}(?:,? \d{4})?)\b")


QUANTITY = re.compile(r"(?<!\w)[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
MEASURE = re.compile(r"(?<=\d)\s*(%|°[CF]|[kKMGT]?i?[Bb]|ms|s|min|h|kg|g|mg|m|cm|mm|km|mL|L)(?!\w)")


def proportion(text):
    """Compare one explicit share. Preserve named groups and dates as scope, never as amounts."""
    text = text.casefold()
    match = PROPORTION.search(text)
    if not match:
        return None
    # Mask dates and numbered identifiers in place so '1 in 2025' is not a ratio.
    scoped = SCOPE_MARKERS.sub(lambda m: " " * len(m[0]), text)
    if scoped[match.start():match.end()] != match[0]:
        return None
    rest = scoped[:match.start()] + " " + scoped[match.end():]
    if QUANTITY.search(rest):
        return None
    value = share_value(match)
    if value is None:
        return None
    return text[:match.start()] + " proportion " + text[match.end():], value


def comparison_question(first, second, signal=None):
    if signal == "calendar":
        return (f"The dates differ ({first[0]} and {second[0]}). "
                "Check whether these refer to the same occurrence and which schedule is current.")
    if signal == "order":
        return "The two accounts reverse the order. Check which event came first or which subject ranked higher."
    if first and second and isinstance(first[0], dict) and isinstance(second[0], dict):
        return (f'The measurements {first[0]["label"]} and {second[0]["label"]} do not overlap. '
                "Check rounding, conditions and source dates before relying on either value.")
    if first and second and isinstance(first[0], tuple) and isinstance(second[0], tuple):
        return (f"The counts {describe_count(first[0])} and {describe_count(second[0])} do not overlap. "
                "Check whether both sources counted the same group over the same period.")
    if first and second and isinstance(first[0], Fraction) and isinstance(second[0], Fraction):
        return (f"The reported shares are {display_proportion(first[0])} and {display_proportion(second[0])}. "
                "Whether the population, period and counting rules match is unknown. "
                "Check both sources before changing the decision.")
    return "Do the date, subject, conditions and units match? Check both sources."


def numeric_key(value):
    """Normalize English decimal formatting without rounding large numbers."""
    whole, _, fraction = value.replace(",", "").partition(".")
    whole = whole.lstrip("+-").lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    sign = "-" if value.startswith("-") and (whole != "0" or fraction) else ""
    return sign + whole + ("." + fraction if fraction else "")


def comparison_key(row):
    # Preserve case-sensitive symbols before folding prose, e.g. MB versus Mb.
    raw = row["text"].strip().replace("−", "-")
    if event := event_count(raw):
        scope, bounds = event
        return ("count", scope), False, [bounds]
    units = tuple(u for u in MEASURE.findall(raw) if u != "%")
    currencies = tuple(re.findall(r"[$€£¥]", raw))
    rate = None if units or currencies else proportion(raw)
    if rate:
        raw, value = rate
        units = ("proportion",)
    text = MEASURE.sub(lambda m: " percent" if m[1] == "%" else " " + m[1], raw)
    text = text.casefold().replace("’", "'")
    text = re.sub(r"\bcan't\b", "cannot", text)
    text = re.sub(r"\bwon't\b", "will not", text)
    text = re.sub(r"n't\b", " not", text)
    tokens = words(text)
    negative = bool(tokens & {"not", "never", "no", "without", "cannot"})
    numbers = [value] if rate else [numeric_key(m[0]) for m in QUANTITY.finditer(text)]
    content = tokens - {"not", "never", "no", "without", "cannot", "can", "does", "do", "did"}
    subject = tuple(t for t in re.findall(r"[^\W_]+", text) if t in content and not t.isdigit())
    # An identifier or date change alone is not a revised measurement.
    key = (subject, tuple(SCOPE_MARKERS.findall(text)), units, currencies) if len(subject) >= 2 else None
    return key, negative, numbers


def difference(neg_a, nums_a, neg_b, nums_b):
    if neg_a != neg_b:
        return "polarity"
    if nums_a and nums_b and nums_a != nums_b:
        if isinstance(nums_a[0], tuple) and isinstance(nums_b[0], tuple) and not disjoint_counts(nums_a[0], nums_b[0]):
            return None
        return "quantity"


def comparison_keys(row):
    """Index explicit order separately so the existing negation checks still apply."""
    if scheduled := calendar_statement(row["text"]):
        yield ("calendar", *scheduled[0]), False, [scheduled[1]]
    if order := statement_order(row["text"]):
        axis, low, high = order
        yield ("order", axis, *sorted((low, high))), low > high, []
        if QUANTITY.search(row["text"]):
            # Numbers naming either side (e.g. route 2) are part of its identity.
            return
    subject, negative, numbers = comparison_key(row)
    if scheduled:
        # Calendar dates and document numbers are not amounts. Keep explicit denials comparable.
        numbers = []
    if measured := measurement(row["text"]):
        yield ("measurement", *measured[0]), False, [measured[1]]
        # Retain polarity matches but do not treat different overlapping bounds as conflicting numbers.
        numbers = []
    if subject:
        yield subject, negative, numbers


def comparison_signal(subject, neg_a, nums_a, neg_b, nums_b):
    if subject[0] == "calendar":
        return "calendar" if nums_a != nums_b else None
    if subject[0] == "order":
        return "order" if neg_a != neg_b else None
    if subject[0] == "measurement":
        return "quantity" if measurement_relation(nums_a[0], nums_b[0]) == "opposes" else None
    return difference(neg_a, nums_a, neg_b, nums_b)


OPPOSITE = {"supports": "opposes", "opposes": "supports", "true": "false", "false": "true"}


def decision_conflicts(items, decisions):
    if not decisions:
        return {}
    chain, links, _ = trace_support(items, list(decisions))
    return counterevidence_for(items, chain, links)


def comparison_statement(check, side):
    text = check["anchor_statement" if side == "anchor" else "statement"]
    kind = check.get(side + "_kind", "statement")
    conditions = check.get(side + "_constraints")
    return f"{kind.capitalize()} — {text}" + (f" (Conditions — {conditions})" if conditions else "")


def portable_comparison(check):
    decisions = ", ".join(check["affected_decisions"])
    lines = [f"\n\nCheck decision [{decisions}] before relying on it. {check['question']}\n"]
    for label, key in (("Linked", "anchor"), ("Compare", "candidate")):
        lines.append(f"    {label} [{check[key]}] " + "\n    ".join(comparison_statement(check, key).splitlines()))
    return "\n".join(lines)


def counterevidence_for(items, selected, links=(), limit=10):
    """Compare authorized statements to the selected chain without extending that chain."""
    subjects, positions = defaultdict(list), defaultdict(list)
    dependents = defaultdict(set)
    for link in links:
        dependents[link["support"]].add(link["record"])
    decisions = {r["id"] for r in items if r["kind"] == "decision" and r["id"] in selected}
    kinds = ("claim", "assumption", "hypothesis")
    anchors = {}
    for row in items:
        if row["id"] not in selected or row["kind"] not in kinds:
            continue
        topic = row.get("topic", "").strip().casefold()
        position = row.get("position", "").casefold()
        anchors[row["id"]] = row
        if topic and position in OPPOSITE:
            positions[topic, OPPOSITE[position]].append(row["id"])
        for subject, negative, numbers in comparison_keys(row):
            subjects[subject].append((row["id"], negative, numbers))
    checks, seen = [], set()
    for row in reversed(items):
        if not subjects and not positions:
            break
        if row["kind"] not in kinds:
            continue
        topic = row.get("topic", "").strip().casefold()
        position = row.get("position", "").casefold()
        signals = dict.fromkeys(positions.get((topic, position), ()), ("position", [], []))
        for subject, negative, numbers in comparison_keys(row):
            for anchor, neg, nums in subjects.get(subject, ()):
                signal = comparison_signal(subject, neg, nums, negative, numbers)
                if signal:
                    signals.setdefault(anchor, (signal, nums, numbers))
        for anchor, (signal, amounts, numbers) in signals.items():
            pair = frozenset((anchor, row["id"]))
            if pair in seen:
                continue
            seen.add(pair)
            if len(checks) == limit:
                return dict(counterevidence=checks, counterevidence_truncated=True)
            affected = selected.intersection(pair)
            pending = list(affected)
            while pending:
                for key in dependents[pending.pop()] - affected:
                    affected.add(key)
                    pending.append(key)
            premise = anchors[anchor]
            check = dict(anchor=anchor, anchor_statement=premise["text"], candidate=row["id"],
                         anchor_kind=premise["kind"], candidate_kind=row["kind"],
                         anchor_constraints=premise.get("constraints", ""), candidate_constraints=row.get("constraints", ""),
                         statement=row["text"], signal=signal, already_in_scope=row["id"] in selected,
                         affected_decisions=sorted(affected & decisions),
                         question=comparison_question(amounts, numbers, signal))
            references = [s.strip() for s in row.get("evidence", "").split(",")
                          if s.strip().startswith(("raw/", "inbox/", "wiki/"))]
            if references:
                check["references"] = references
            checks.append(check)
    return dict(counterevidence=checks, counterevidence_truncated=False)


def possible_conflicts(claims):
    """Suggest comparisons. Similar wording is neither proof of conflict nor proof of agreement."""
    groups = defaultdict(list)
    for r in claims:
        if r["kind"] == "question":
            continue
        for subject, negative, numbers in comparison_keys(r):
            groups[subject].append((r, negative, numbers))
    for subject, group in groups.items():
        for (a, neg_a, nums_a), (b, neg_b, nums_b) in combinations(group, 2):
            signal = comparison_signal(subject, neg_a, nums_a, neg_b, nums_b)
            if signal:
                pair = dict(compare=[a["id"], b["id"]], signal=signal,
                            question=comparison_question(nums_a, nums_b, signal))
                if max(len(a["text"]), len(b["text"])) <= 240:
                    pair["statements"] = [a["text"], b["text"]]
                yield pair


def challenge_questions(open_items):
    for item in open_items:
        if item["kind"] in ("assumption", "hypothesis"):
            yield dict(id=item["id"], statement=item["text"],
                       question="What observation would overturn this, and which decisions depend on it?")
        elif item["kind"] == "decision":
            question = ("What would make this decision fail? Check the expected result against the next observation."
                        if item.get("expected") else "What result would make you reconsider this decision?")
            yield dict(id=item["id"], statement=item["text"], question=question)
        elif item["kind"] == "claim" and not item.get("evidence"):
            yield dict(id=item["id"], statement=item["text"],
                       question="Which primary source and passage would establish this claim?")


def investigations(items, records):
    """Surface explicitly opposing positions for review without inferring which is true."""
    open_items = [r for r in items if r["kind"] in ("hypothesis", "assumption", "question", "claim")]
    topics = defaultdict(list)
    for item in open_items:
        if item.get("topic") and item.get("position"):
            topics[item["topic"].strip().casefold()].append(item)
    opposing = []
    for topic, rows in topics.items():
        for a, b in combinations(rows, 2):
            if OPPOSITE.get(a["position"].casefold()) == b["position"].casefold():
                opposing.append(dict(topic=topic, compare=[a["id"], b["id"]],
                                     evidence=[r.get("evidence", r["origin"]) for r in (a, b)]))
    revisions = [dict(earlier=r["supersedes"], later=r["id"], date=r["created"])
                 for r in records if r.get("supersedes") and r["state"] in ("active", "superseded")]
    return dict(**compare_statements(open_items), review_pairs=list(possible_conflicts(open_items)),
                challenges=list(challenge_questions(open_items)), investigations=open_items, opposing=opposing, revisions=revisions,
                needs_evidence=[r["id"] for r in open_items if not r.get("evidence")])


DEPENDENCY_QUERY = re.compile(
    r"^(?:please |can you |could you )?(?:which|what) decisions (?:depend|rely) on\b", re.I)


def decision_paths(start, reverse, records):
    """One shortest visible path per dependent decision, even with shared or circular links."""
    previous = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for parent in reverse.get(node, ()):
            if parent in previous:
                continue
            previous[parent] = node
            queue.append(parent)
            if records[parent]["kind"] == "decision":
                path = [parent]
                while path[-1] != start:
                    path.append(previous[path[-1]])
                yield path[::-1]


def challenge_step(row):
    """Give an observable counterexample when the original statement is precise enough."""
    if event := event_count(row["text"]):
        low, high = event[1]
        outside = []
        if low:
            outside.append(f"{low - 1} or fewer")
        if high != float("inf"):
            outside.append(f"{high + 1} or more")
        if outside:
            return ("Check the original tally for the same event, group and period. A count of "
                    + ", or ".join(outside) + " would contradict this statement.")
    if order := statement_order(row["text"]):
        axis, first, last = order
        if axis == "time":
            return f"Compare timestamps for “{first}” and “{last}”. Did the second event actually happen first?"
        return f"Compare the two measurements under the same conditions. Did “{first}” rank as high as “{last}”?"
    if row["kind"] == "question":
        return "Which observation would distinguish the competing answers?"
    if row["kind"] == "claim":
        return "Check the original passage and look for an independent source that disagrees."
    return "What observation would overturn this premise? Decide what to look for before checking."


def challenge_statement(row):
    text = row["kind"].capitalize() + " — " + row["text"]
    for key in ("constraints", "expected", "outcome"):
        if row.get(key):
            text += f"\n{key.capitalize()} — {row[key]}"
    return text


def dependency_review(subject, visible, reverse):
    candidates = [r for r in visible.values() if r["kind"] in ("claim", "assumption", "hypothesis")]
    match = re.fullmatch(rf"(?:(?:the |our |my )?(claim|assumption|hypothesis) )?({QUOTED_VALUE})[?.!]?", subject, re.I)
    if match:
        targets = [r for r in candidates if (not match[1] or r["kind"] == match[1].casefold())
                   and r["text"] == match[2][1:-1]]
    else:
        topic = topic_key(subject.rstrip("?.!"))
        targets = [r for r in candidates if topic and topic_key(r.get("topic", "")) == topic]
    if len(targets) != 1:
        prompt = "Name one visible topic or quote a claim, assumption or hypothesis. Include its kind if the wording repeats."
        return dict(saved=False, prompt=prompt, challenge_text=prompt)
    target, = targets
    paths = list(decision_paths(target["id"], reverse, visible))
    lines = [challenge_statement(target), challenge_step(target)]
    if not paths:
        lines.append("No visible active decision has a recorded path to this premise.")
    else:
        lines.append("One visible path per dependent decision. Check each link before changing anything.")
    for index, path in enumerate(paths[:5], 1):
        lines.append(f"Path {index}\n" + "\n".join(challenge_statement(visible[k]) for k in path[1:]))
    if len(paths) > 5:
        lines.append(f"{len(paths) - 5} more paths in the structured result.")
    keys = {target["id"]} | {key for path in paths for key in path}
    return dict(saved=False, decision_paths=paths, challenge_text="\n".join(lines),
                path_records={key: challenge_statement(visible[key]) for key in sorted(keys)})


def research_review(items, records, query, selection):
    """Answer a challenge or trace a premise using this reader's visible records."""
    visible = {r["id"]: r for r in items if r["kind"] in ("decision", "claim", "assumption", "hypothesis", "question")}
    _, links, _ = trace_support(list(visible.values()), list(visible))
    reverse = defaultdict(list)
    for link in links:
        reverse[link["support"]].append(link["record"])
    if dependency := DEPENDENCY_QUERY.match(query or ""):
        return dependency_review(query[dependency.end():].strip(), visible, reverse)

    scoped, scope = focus_support(items, query, records, selection)
    if "prompt" in scope:
        return dict(scope, challenge_text=scope["prompt"])
    report = dict(investigations(scoped, records if query == "" else scoped), **scope)
    by_id = {r["id"]: r for r in scoped}
    lines = list(report["warnings"])
    if focus := scope.get("decision_check"):
        lines.append(challenge_statement(by_id[focus["id"]]))
    if scope.get("gap"):
        lines.append(scope["gap"])
    if scope["unavailable_support"]:
        lines.append("Some linked records are unavailable. Check the missing premises before relying on this decision.")

    comparisons = {}
    for pair in scope.get("counterevidence", ()):
        left, right = pair["anchor"], pair["candidate"]
        comparisons[frozenset((left, right))] = (
            f"Possible conflict\n{challenge_statement(visible[left])}\n{challenge_statement(visible[right])}\n{pair['question']}")
    for pair in report["review_pairs"] + report["opposing"] + report["semantic_pairs"]:
        left, right = pair["compare"]
        label = "Possible scope difference" if pair.get("relation") == "scope" else "Possible conflict"
        check = pair.get("question") or "Check whether both sources address the same question."
        if pair.get("test"):
            check = "Model suggestion — " + pair["test"]
        comparisons.setdefault(frozenset((left, right)),
                               f"{label}\n{challenge_statement(by_id[left])}\n{challenge_statement(by_id[right])}\n{check}")
    lines.extend(list(comparisons.values())[:5])
    if len(comparisons) > 5 or scope.get("counterevidence_truncated"):
        lines.append("More comparisons omitted. Ask about one decision.")
    disputed = {key for pair in comparisons for key in pair}
    candidates = sorted(report["investigations"], key=lambda r: (
        r["id"] not in disputed, r["kind"] not in ("assumption", "hypothesis"), bool(r.get("evidence"))))
    for row in candidates[:5]:
        lines.extend([challenge_statement(row), challenge_step(row)])
        if not focus:
            affected = list(decision_paths(row["id"], reverse, visible))
            for path in affected[:3]:
                lines.append("Revisit — " + challenge_statement(visible[path[-1]]))
            if len(affected) > 3:
                lines.append(f"{len(affected) - 3} more decisions. Ask which decisions depend on this premise.")
    if len(candidates) > 5:
        lines.append(f"{len(candidates) - 5} more items. Narrow the question to a topic.")
    if focus:
        lines.append(focus["question"])
    elif not candidates:
        lines.append("No matching premises are visible. What must be true for the decision to work?")
    return dict(report, challenge_text="\n".join(lines))


def with_experience(items, records, query):
    """Bring relevant previous outcomes back into the current working context."""
    if not words(query):
        return items
    past = decisions([r for r in records if r["state"] == "completed"], query, related=True)["decisions"]
    context = list(items)
    for row in past:
        if not row.get("outcome"):
            continue
        text = row["text"] + " — " + row["outcome"]
        if warning := rating_warning(row):
            text += f'\nReported {row["result"]}. Success criterion — {row["expected"]}\n{warning}'
            if row.get("constraints"):
                text += "\nConditions — " + row["constraints"]
        context.append(dict(row, kind="outcome", text=text))
    return context


def topic_request(request):
    return re.fullmatch(r"(?:bring (that|this|it) up|(?:bring up|remind me (?:about|to)) (.+?)) when (?:we|i) "
                        r"(?:discuss|work on|talk about) (.+)", request.strip().rstrip(".!?"), re.I)


def valid_cue(cue):
    return bool(cue.isprintable() and len(cue) <= 80 and words(cue) and not SENSITIVE.search(cue))


def conflict_request(query, *, direct=False):
    phrase = " ".join(query.casefold().split()).rstrip("?.!")
    if direct and phrase in ("conflicting evidence", "contradictory evidence"):
        return True
    return bool(re.fullmatch(r"(?:which|what) (?:of (?:my|our) )?decisions (?:have (?:conflicting|contradictory) "
                             r"evidence|are (?:challenged|contradicted) by (?:the |new )?evidence)", phrase))


def handoff_focus(request):
    """Extract a named focus, leaving ordinary keyword searches alone."""
    phrase = " ".join(request.split()).rstrip(".?!")
    next_step = r"(?:what should (?:i|we) do next|what(?: is|['’]s) next|what (?:is|was) (?:my |our |the )?next step)"
    phrase = re.sub(rf"[.!?,]+ {next_step}$", "", phrase, flags=re.I)
    match = re.fullmatch(
        rf"(?:please )?(?:pick up where (?:we|i) left off|where did (?:we|i) leave off|catch me up|"
        rf"resume(?: (?:our|my|the|this) (?:project|work|session))?|{next_step})"
        r"(?: (?:on|about|with|for|in) (.+))?", phrase, re.I)
    return (match[1] or "") if match else request


OUTCOME_REVIEW = re.compile(
    r"^(?:please )?(?P<verb>correct|show|find|search for) (?:the |my |our )?(?:history for )?"
    r"(?:(?P<kind>decision|trial|experience) )?outcomes?\b", re.I)
OUTCOME_LOOKUP = re.compile(
    OUTCOME_REVIEW.pattern + r"(?: history)?(?: (?:(?P<related>similar to|related to)|about|for|on|mentioning|containing) (?P<terms>.+?))?"
    r"(?: page (?P<page>[1-9]\d{0,5}))?[.?!]?", re.I)
OUTCOME_SUBJECT = (rf"(?: for (?P<action>{QUOTED_VALUE})(?: in (?P<topic>{QUOTED_VALUE}))?"
                   r"(?: on (?P<date>\d{4}-\d{2}-\d{2}))?| (?P<number>[1-9]\d{0,5}))")
OUTCOME_CHANGE = re.compile(
    OUTCOME_REVIEW.pattern + OUTCOME_SUBJECT +
    r"(?: from (?P<old>passed|failed))? to (?P<new>passed|failed)[.:]\s+"
    rf"(?P<observation>{DECISION_DETAIL}\.?)", re.I)
OUTCOME_HISTORY = re.compile(OUTCOME_REVIEW.pattern + "(?: history)?" + OUTCOME_SUBJECT + r"[.?!]?", re.I)


FORECAST_EDIT = r"(?P<verb>revisit|revise|update|change) (?:the |our |my )?(?:forecast|prediction)\b"
FORECAST_REVISION = re.compile(
    rf"^(?:please )?{FORECAST_EDIT} for (?P<old>{QUOTED_VALUE})"
    r"(?: from (?P<before>[0-9]{1,3})(?:%| percent) to (?P<after>[0-9]{1,3})(?:%| percent)"
    r"(?P<all> based on (?:the )?reviewed premises)?)?[.!?]?", re.I)
PROCEDURE_ADOPTION = re.compile(
    r"^(?:please )?adopt (?:the |our |my )?(?P<topic>[^\r\n]+?) procedure"
    rf"(?: using (?:the )?trial (?P<trial>{QUOTED_VALUE}))?[.!?]?$", re.I)
DECISION_REVIEW = re.compile(
    rf"^(?:please )?(?:{FORECAST_EDIT}|(?:revisit|keep|revise) (?:the |our |my )?decision\b|"
    rf"revisit (?:the |our |my )?(?:assumption|hypothesis)\b|"
    rf"(?:keep|revise) (?:the |our |my )?(?:assumption|hypothesis) (?:from )?{QUOTED_VALUE}"
    rf"(?: to {QUOTED_VALUE})? based on\b|"
    rf"change (?:the |our |my )?(?:decision|assumption|hypothesis) (?:from )?{QUOTED_VALUE} to {QUOTED_VALUE} based on\b)", re.I)
DECISION_REVISION = re.compile(
    rf"^(?:please )?(?P<verb>revisit|keep|change|revise) (?:the |our |my )?(?P<kind>decision|assumption|hypothesis) (?:from )?"
    rf"(?P<old>{QUOTED_VALUE})(?: to (?P<new>{QUOTED_VALUE}))?"
    rf"(?: based on (?:the )?(?:revised claim (?P<claim>{QUOTED_VALUE})|(?P<all>reviewed premises)))?[.!]?", re.I)


REVIEW_HISTORY = re.compile(
    r"^(?:please )?(?:(?:show|list) (?:me )?my review history|(?:forget|clear) my earlier reviews) "
    r"for (?:the |my )?claim\b", re.I)
REVIEW_HISTORY_TARGET = re.compile(REVIEW_HISTORY.pattern + rf" (?P<claim>{QUOTED_VALUE})"
                                   r"(?: page (?P<page>[1-9][0-9]{0,5}))?[.?!]?", re.I)
HUMAN_REVIEW = re.compile(r"^I (?:checked|reviewed) (?:the |my |our )?claim\b", re.I)
HUMAN_JUDGMENT = re.compile(
    HUMAN_REVIEW.pattern + rf" (?P<claim>{QUOTED_VALUE})[.,]? (?:the |this )?(?:quote|quotation|passage) "
    r"(?:(?P<supports>supports)|(?P<opposes>contradicts|opposes)|does(?: not|n['’]t) support) "
    r"(?:it|the claim) because (?P<reason>[^\r\n]{1,2000})", re.I)


CLAIM_REVIEW = re.compile(r"^(?:please )?(?:correct|change|revise) (?:the |my |our )?claim\b", re.I)
CITATION_SOURCE = rf"(?:{QUOTED_VALUE}|\w[\w \t-]{{0,199}}?)"
CITATION_LINES = (r"lines? (?P<first>[1-9]\d{0,8})(?:(?: to | through |[-–])(?P<last>[1-9]\d{0,8}))?"
                  rf"(?: (?:of|from|in) (?P<file>{CITATION_SOURCE}))?")
CITATION_QUOTE = rf"(?P<passage>{QUOTED_VALUE}) from (?P<source>{CITATION_SOURCE})"
CLAIM_REVISION = re.compile(
    CLAIM_REVIEW.pattern + rf" (?:from )?(?P<claim>{QUOTED_VALUE}) to (?P<new>{QUOTED_VALUE})"
    rf" (?:using|citing) (?:{CITATION_LINES} and (?:quote|quoting) (?P<quote>{QUOTED_VALUE})|{CITATION_QUOTE})[.!]?", re.I)
CITATION_START = re.compile(
    rf"^(?:please )?for (?:the |my |our )?claim\s+(?P<claim>{QUOTED_VALUE}),?\s+(?:use|cite)\b", re.I)
CITATION_CHANGE = re.compile(
    CITATION_START.pattern + rf" (?:{CITATION_LINES}(?: and quote (?P<quote>{QUOTED_VALUE}))?|{CITATION_QUOTE})[.!]?", re.I)


def quotation_request(request):
    return re.fullmatch(r"(?:which (?:of (?:my|our) )?(?:quotes|quotations|passages) need (?:review|checking)|"
                        r"(?:check|verify) (?:my |our |the )?(?:quotes|quotations)(?: against (?:the )?sources)?)",
                        " ".join(request.casefold().split()).rstrip(".!?"))


BRIEFING_PAGE = re.compile(
    r"(?:please )?(?:(?:(?:show|give) (?:me )?)?(?:my |the )?(?:daily )?briefing|"
    r"what needs my attention)[?.,]? page ([1-9][0-9]{0,5})( in full)?")


SCHEDULE = re.compile(
    r"(?P<question>(?:please )?(?:what(?:['’]s| is) (?:coming up|due)(?: (?P<tomorrow>tomorrow)|"
    r" (?:in |over )?the next (?P<days>[1-9][0-9]{0,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve) days?)|"
    r"what(?:['’]s| is) coming up|(?:show|list) (?:me )?(?:my |the )?(?P<scope>upcoming|postponed) commitments))"
    r"(?:[?.]?,? page (?P<page>[1-9][0-9]{0,5}))?")


def schedule_request(request):
    return SCHEDULE.fullmatch(" ".join((request or "").casefold().split()).rstrip(".!?"))


def briefing_mode(request):
    phrase = " ".join(request.casefold().split()).rstrip(".!?")
    if schedule_request(phrase):
        return phrase
    if BRIEFING_PAGE.fullmatch(phrase):
        return phrase
    if re.fullmatch(r"(?:what|which) (?:recurring )?mistakes (?:should (?:i|we) watch (?:out )?for|"
                    r"(?:do (?:i|we) keep |am i |are we )(?:making|repeating))", phrase):
        return "recurring_mistakes"
    if re.fullmatch(r"(?:show|give) (?:me )?(?:my|the) (?:full|complete) briefing", phrase):
        return "full_briefing"
    if re.fullmatch(r"(?:which|what) decisions (?:need another look|need review|should (?:i|we) revisit)", phrase):
        return "review_decisions"
    if re.fullmatch(r"what(?:.s| is) due(?: today)?", phrase):
        return "due_work"
    return ""


def session_opt_out():
    return dict(intent="opt_out", saved=False, changes=[],
                review_text="Nothing saved or proposed for this request. Existing records are unchanged. "
                            "This request does not change your chat provider’s history settings.")


HANDOFF_CHECK = re.compile(r"(?:compare|check) (?:my|this|the) handoff(?: for (.+?))? "
                           r"(?:against|with) (?:what I need(?:ed)?|my checklist)[.!?:]*", re.I)


def handoff_check(request, text):
    heading, _, lines = request.partition("\n")
    match = HANDOFF_CHECK.fullmatch(heading.strip())
    if not match or (lines.strip() and text.strip()):
        raise ValueError("Use one handoff request and one checklist.")
    expected = [" ".join(line.split()) for line in (lines or text).splitlines() if line.strip()]
    if len(expected) > 50 or sum(map(len, expected)) > 4096 or len(set(expected)) != len(expected):
        raise ValueError("Use up to 50 distinct handoff statements within 4096 characters.")
    return (match[1] or "").strip(), expected


def compare_handoff(result, displayed, expected):
    status = result["context_status"]
    report = dict(saved=False, context_status=status)
    if not expected:
        return report | dict(review_text="List complete statements, one per line including labels and conditions.")
    if status != "available":
        hint = ("Try a longer handoff." if status == "budget_exceeded" else
                "Check the project, note title and reader access.")
        return report | dict(review_text=f"No handoff to compare. {hint}")
    matched = [i for i, line in enumerate(expected, 1) if line in displayed]
    missing = [i for i, line in enumerate(expected, 1) if line not in displayed]
    summary = (f"Exact matches in a fresh handoff by checklist position: {matched or 'none'}. "
               f"No exact match: {missing or 'none'}. Wording alone cannot establish correctness.")
    if missing:
        summary += " Check labels, conditions and wording before assuming information was lost."
    return report | dict(matched=matched, missing=missing, review_text=summary)


def shortlist_field(text):
    """Protect compound identifiers, signs and decimal points inside an omission search."""
    value = " ".join(text.casefold().split())
    boundaries = set()
    for token in REFLECTION_WORD.finditer(value):
        boundaries.update(range(token.start() + 1, token.end()))
    return value, boundaries


def contains_omission(field, phrase):
    text, interior = field
    start = text.find(phrase)
    while start >= 0:
        if start not in interior and start + len(phrase) not in interior:
            return True
        start = text.find(phrase, start + 1)
    return False


SHORTLIST_FILLER = REFLECTION_FILLER | set(
    "i we you it that this is was be are were will would should to do decided chose agreed my our "
    "only if then when unless not no never without before after".split())
CALENDAR = frozenset(("monday tuesday wednesday thursday friday saturday sunday january february march "
                      "april may june july august september october november december today tomorrow yesterday").split())


SHORTLIST_UNITS = {unit.casefold() for unit in MEASUREMENT_SCALES}


def shortlist_features(text):
    tokens = REFLECTION_WORD.findall(text.casefold())
    dates = tuple(t for t in tokens if t in CALENDAR or re.fullmatch(r"\d{4}-\d{2}-\d{2}", t))
    calendar_terms = set(dates)
    numbers = tuple(t for t in tokens if any(ch.isdigit() for ch in t) and t not in calendar_terms)
    negative = any(t in {"no", "never", "not", "without"} or t.endswith(("n't", "n’t")) for t in tokens)
    conditional = bool(CONDITION.search(text) or re.search(r"\b(if|when|before|after|until|provided)\b", text, re.I))
    units = tuple(t for prev, t in zip(tokens, tokens[1:]) if t in SHORTLIST_UNITS and prev[-1].isdigit())
    terms = set(tokens) - SHORTLIST_FILLER - calendar_terms - set(numbers) - set(units)
    return terms, dates, numbers, units, negative, conditional


def shortlist_overlaps(references, rows):
    """Point to wording for inspection. Never promote similarity into an exact result."""
    candidates = [(row, shortlist_features(row["text"])) for row in rows]
    suggestions = []
    total = 0
    for (kind, text), number in references.items():
        terms, dates, numbers, units, negative, conditional = shortlist_features(text)
        if len(terms) < 2:
            continue
        ranked = {}
        for row, (other, days, readings, scales, negated, limited) in candidates:
            if kind and kind != row["kind"]:
                continue
            shared = len(terms & other)
            if shared < 2 or shared * 2 < min(len(terms), len(other)):
                continue
            checks = []
            if dates != days or row.get("due"):
                checks.append("dates")
            if numbers != readings:
                checks.append("numbers")
            if units != scales:
                checks.append("units")
            if negative != negated:
                checks.append("negation")
            if conditional or limited or row.get("constraints"):
                checks.append("conditions")
            # Several proposals can originate on one line. Show its strongest overlap once.
            line = row["line"]
            score = shared / len(terms | other)
            previous, flags = ranked.get(line, (0, set()))
            ranked[line] = max(score, previous), flags.union(checks)
        total += len(ranked)
        for rank, line in enumerate(sorted(ranked, key=lambda n: (-ranked[n][0], n))[:3]):
            suggestions.append((rank, number, line, sorted(ranked[line][1])))
    # Give each item a first suggestion before spending space on alternatives.
    shown = [dict(item=n, line=line, checks=checks) for _, n, line, checks in sorted(suggestions)[:10]]
    return shown, total - len(shown)


def compare_wrap(shortlist, text, project, clients, items, records, today):
    """Compare a fresh draft without sending the reference answers to the classifier."""
    def stop(message):
        return dict(saved=False, preview=True, review_text=message, prompt=message)

    if not text.strip() or not shortlist.strip():
        return stop("Select the session text and list what you wanted to keep, one item per line.")
    if len(shortlist) > 4096 or len(shortlist.splitlines()) > 100:
        return stop("Compare a shorter list of up to 100 items.")
    expected, exclusions = {}, {}
    for raw in shortlist.splitlines():
        if not raw.strip():
            continue
        number = len(expected) + len(exclusions) + 1
        value = re.sub(r"^(?:[-*]|[0-9]+[.)])\s+", "", " ".join(raw.split()))
        omit = re.match(r"^(?:leave out|omit|exclude)\s*:\s*", value, re.I)
        value = value[omit.end():] if omit else re.sub(r"^keep\s*:\s*", "", value, flags=re.I)
        kind = None
        if label := MEMORY_LABEL.match(value):
            name = value[:label.end()].partition(":")[0].strip().casefold()
            kind = LABEL_ALIASES.get(name, name)
            value = value[label.end():]
        if SESSION_VETO.match(value):
            return session_opt_out()
        if not value or SENSITIVE.search(value):
            return stop(f"Use a non-sensitive statement for shortlist item {number}.")
        for prior_kind, prior in expected.keys() | exclusions.keys():
            if value.casefold() == prior.casefold() and (not kind or not prior_kind or kind == prior_kind):
                return stop(f"Clarify duplicate or conflicting shortlist item {number}.")
        (exclusions if omit else expected)[kind, value] = number

    draft = session_review(text, project, clients, items, KINDS, records, today=today)
    if not draft["changes"] and draft["warnings"]:
        return stop("No proposals to compare. Review the session selection and privacy instructions first.")
    rows = [row for row in draft["changes"] if row["line"]]
    matched, flagged, unlisted = {}, {}, []
    details = []
    for row in rows:
        body = " ".join(row["text"].split())
        match = expected.get((row["kind"], body)) or expected.get((None, body))
        if match and match not in matched:
            matched[match] = row["line"]
            if any(key in row for key in ("expected", "constraints", "due", "request", "supersedes",
                                          "completes", "updates", "outcome")):
                details.append(match)
        else:
            unlisted.append(row["line"])
        fields = [shortlist_field(row.get(key, "")) for key in
                  ("text", "request", "constraints", "expected", "outcome", "topic")]
        for (kind, phrase), number in exclusions.items():
            if (kind is None or kind == row["kind"]) and any(contains_omission(f, phrase.casefold()) for f in fields):
                flagged.setdefault(number, []).append(row["line"])

    saved = set()
    for item in items:
        body = " ".join(item["text"].split())
        number = expected.get((item["kind"], body)) or expected.get((None, body))
        if number and number not in matched:
            saved.add(number)
    unresolved = {key: n for key, n in (expected | exclusions).items()
                  if n not in matched and n not in saved and n not in flagged}
    related, more = shortlist_overlaps(unresolved, rows)
    results = dict(matched=sorted(matched), missing=sorted(set(expected.values()) - matched.keys() - saved),
                   already_saved=sorted(saved), related=related, more_related=more,
                   flagged=sorted(flagged), absent=sorted(set(exclusions.values()) - flagged.keys()),
                   unlisted_lines=unlisted, additional_details=sorted(details))
    def location(key, number):
        if key == "matched":
            return f"{number} (line {matched[number]})"
        if key == "flagged":
            return f"{number} (source lines {', '.join(map(str, flagged[number]))})"
        return str(number)

    lines = ["Fresh wrap-up comparison. Nothing saved. Numbers refer to shortlist items unless marked as source lines."]
    for key, label in (("matched", "Matched"), ("missing", "No exact proposal"),
                       ("already_saved", "Same wording already visible in saved items"),
                       ("flagged", "Requested omission found"), ("absent", "Omission phrase absent"),
                       ("additional_details", "Check attached details or changes separately for items"),
                       ("unlisted_lines", "Unlisted proposals on source lines")):
        if results[key]:
            lines.append(label + " — " + ", ".join(location(key, n) for n in results[key]) + ".")
    lines.append("Matches require exact wording after spacing changes. Omission checks use whole phrases.")
    if related:
        for suggestion in related:
            note = ", ".join(suggestion["checks"]) or "meaning and scope"
            lines.append(f"Possible overlap between item {suggestion['item']} and source line {suggestion['line']}. "
                         f"Check {note} before deciding.")
        if more:
            lines.append(f"{more} more possible overlaps. Narrow the selection to inspect them.")
    if draft["warnings"]:
        lines.append("The draft has warnings. Review the ordinary wrap-up before deciding what to keep.")
    return dict(**results, saved=False, preview=True, review_text="\n".join(lines))


FIRST_PROJECT = re.compile(
    r"(?:i(?:['’]m| am) new (?:here|to (?:this|(?:this |the |my )?second brain))[.!?,]? )?"
    r"(?:(?:please )?walk me through (?:this|how to use (?:it|this|(?:this |my |the )?second brain))"
    r"(?:,? and help me (?:set up|start) my first project)?|"
    r"(?:help me |let['’]s )?(?:set up|start|create) my first project|"
    r"(?:how do i (?:get started|use (?:this|(?:this |my |the )?second brain))|show me how to get started))"
    r"[.!?]*", re.I)


def first_project(project, text, clients, items, records, today):
    """The host carries the three selected answers. Never persist an onboarding session."""
    answers = [s.strip() for s in text.splitlines()]
    result = dict(saved=False, project=project, changes=[])
    if len(answers) > 3 or any(not s or len(s) > 240 for s in answers):
        return result | dict(review_text="Use one short line each for the project, goal and next step. Nothing saved.")
    for answer in answers:
        if SESSION_VETO.match(answer) or answer.rstrip(".!?").casefold() in {"stop", "cancel", "never mind"}:
            return session_opt_out()
        if checkpoint_warning(answer):
            return result | dict(review_text="Nothing saved. Leave out private material and select only your own "
                                             "answers if you want to continue.")
    if len(answers) < 3:
        prompts = (
            "What would you like to work on first?",
            "What result would make this project a success?",
            "What is the first concrete step you want to take?",
        )
        intro = ("Second Brain keeps approved notes and next steps so you can resume later. "
                 "We’ll draft one checkpoint together. Nothing is saved until you approve it. "
                 if not answers else "")
        return result | dict(step=len(answers) + 1, prompt=prompts[len(answers)],
                             review_text=intro + prompts[len(answers)])
    parts = [f"{label} — {answer}" + ("" if answer.endswith((".", "!", "?")) else ".")
             for label, answer in zip(("Project", "Goal", "Next"), answers)]
    body = " ".join(parts)
    selected = "Checkpoint: " + body
    draft = session_review(selected, project, clients, items, KINDS, records, today=today)
    if any(row["kind"] != "checkpoint" or row["text"] != body for row in draft["changes"]):
        return result | dict(review_text="The answers could not be kept as one checkpoint. Nothing saved. "
                                         "Review the wording or start again.")
    if draft["changes"]:
        draft["selected_text"] = selected
        draft["review_text"] = (f"Project space — {project}. " + draft["review_text"]
                                + " After saving, ask “Pick up where we left off.”")
    return draft


def route_request(request):
    """Route ordinary phrases only to read operations and a non-persistent preview."""
    if not request.strip():
        raise ValueError("State your request or ask to resume the project")
    if SESSION_VETO.match(" ".join(request.split())):
        return "opt_out", ""
    if re.fullmatch(r"(?:what do you remember about this project|bring me up to speed on this project|"
                    r"where did (?:i|we) leave off)[?.!]*", request.strip(), re.I):
        return "resume", ""
    if FIRST_PROJECT.fullmatch(" ".join(request.split())):
        return "onboarding", ""
    heading, _, shortlist = request.strip().partition("\n")
    longer = re.fullmatch(r"(?:please )?(?:give me|show me|prepare) a (?:longer|more detailed) handoff"
                          r"(?: for (.+?))?[.!?]*", request.strip(), re.I)
    if longer:
        return "longer_handoff", longer[1] or ""
    if HANDOFF_CHECK.fullmatch(heading.strip()):
        return "compare_handoff", request.strip()
    if re.fullmatch(r"compare (?:this|the|my) (?:wrap[- ]?up|session summary) (?:with|against|to) "
                    r"(?:my|this|the) shortlist[.:!?]*", heading.strip(), re.I):
        return "compare_wrap", shortlist
    history = re.fullmatch(r"(?:what did (?:the |my |our )?(?:archived|superseded) notes say about|"
                           r"(?:search|check) (?:the |my |our )?(?:archive|archived notes|superseded notes) for) (.+)",
                           " ".join(request.split()).rstrip("?.!"), re.I)
    if history:
        return "history", history[1]
    if recovery_request(request):
        return "feedback", request
    if check := numbered_check(request):
        return check[0], request.strip()
    if RELATED_DECISIONS.fullmatch(request.strip()):
        return "decisions", request.strip()
    if any(pattern.match(request.strip()) for pattern in (
            PROCEDURE_ADOPTION, CITATION_START, CLAIM_REVIEW, HUMAN_REVIEW, REVIEW_HISTORY, DECISION_REVIEW, REPLACEMENT, TRIAL_REQUEST,
            TRIAL_OUTCOME, PAST_WORK, STRUCTURED_DECISION, DECISION_OUTCOME, OUTCOME_REVIEW, NUMBERED_REPORT)):
        return "wrap", request
    if re.fullmatch(r"(?:which|what) (?:procedure )?trials (?:still )?need (?:an? )?(?:outcomes?|ratings?)[?.!]*",
                    request.strip(), re.I):
        return "learn", "unresolved_trials"
    if re.fullmatch(r"(?:which|what) (?:procedure )?trials are (?:still )?open[?.!]*",
                    request.strip(), re.I):
        return "learn", "open_trials"
    if mixed_request(request) or reuse_request(request) or focused_quiz(request):
        return "learn", request
    if topic_request(request):
        return "feedback", request
    if request.strip() and all(COMMITMENT_UPDATE.fullmatch(line.strip()) for line in request.splitlines() if line.strip()):
        return "wrap", request
    normalized = " ".join(request.casefold().split())
    if DEPENDENCY_QUERY.match(request.strip()):
        return "research", request.strip()
    if mode := briefing_mode(normalized):
        return "briefing", mode
    if re.fullmatch(r"what should (?:i|we) (?:focus on|prioritize|do first)(?: today)?[.!?]*", normalized):
        return "briefing", ""
    if WARNING_QUESTION.fullmatch(request.strip()):
        return "evidence", request.strip()
    if quotation_request(normalized):
        return "evidence", normalized
    focus = handoff_focus(request)
    if focus != request:
        return "resume", focus
    if conflict_request(normalized):
        return "briefing", "decision_conflicts"
    progress = progress_request(normalized)
    if progress:
        return progress
    for rating, pattern in (
        ("useful", r"(?:that|this|the) reminder (?:helped|was (?:helpful|useful))"),
        ("irrelevant", r"(?:that|this|the) reminder (?:was (?:irrelevant|unhelpful|not helpful)|didn.t help)"),
        ("late", r"(?:i needed that reminder earlier|(?:that|this|the) reminder (?:was|came|arrived) (?:too )?late)"),
        ("early", r"(?:that|this|the) reminder (?:was|came|arrived) too early"),
        ("on_time", r"(?:that|this|the) reminder (?:was|came|arrived) (?:on time|at the right time|just in time)"),
        ("missed", r"(?:you missed a reminder|(?:that|this|the) reminder never (?:came|arrived))"),
        ("timing", r"(?:how (?:is|was) (?:my |the )?reminder timing|were my reminders on time|how timely (?:are|were) my reminders)"),
        ("topic_comparison", r"(?:did changing (?:my |the )?reminder topics? help|"
                             r"did (?:my |the )?(?:new )?reminder topics? (?:help|improve timing)|"
                             r"how did (?:my |the )?reminder timing change after changing topics)"),
        ("reset", r"reset (?:that|this) reminder feedback"),
    ):
        if re.fullmatch(pattern, normalized.strip(".!?")):
            return "feedback", rating
    # None requires a selected decision. An empty string requests the project overview.
    followup = re.sub(r"^(?:please |can you |could you )", "", normalized.rstrip(".!?"))
    if re.fullmatch(r"(?:what evidence (?:supports|contradicts|challenges|goes against)|what (?:supports|contradicts)|check (?:the )?evidence (?:for|behind|against)) "
                    r"(?:it|(?:this|that)(?: decision)?)", followup):
        return "evidence", None
    if re.fullmatch(r"what assumptions did (?:we|i) make|(?:what could prove|what would prove) "
                    r"(?:it|(?:this|that)(?: decision)?) wrong|(?:challenge|what are) (?:the )?assumptions "
                    r"behind (?:it|(?:this|that)(?: decision)?)", followup):
        return "research", None
    # An explicit topic takes precedence over trigger words inside its name.
    focused = (
        ("decisions", r"(?:what|why) did (?:we|i) decide|what have (?:we|i) decided|(?:our |my )?(?:past |previous )?decisions?"),
        ("research", r"(?:what |which )?assumptions?(?:(?: are (?:we|i) making)|(?: did (?:we|i) make))?|challenge (?:our |my )?(?:assumptions?|thinking)|contradictions?"),
        ("evidence", r"(?:check|verify) (?:the |my )?(?:claims?|evidence|sources?)|what evidence (?:supports|contradicts|challenges|goes against) (?:our|my|the) decision"),
    )
    for intent, pattern in focused:
        match = re.fullmatch(r"(?:please |can you |could you )?(?:" + pattern +
                             r")\s+(?:about|regarding|for|on|behind|supporting)\s+(.+)", normalized)
        if match:
            return intent, match[1].rstrip("?!.,") or "?"
    routes = (
        ("feedback", r"\b(reminder feedback|how (?:helpful|useful) (?:are|were|have) (?:my |the )?reminders|are (?:my |the )?reminders helping)\b"),
        ("wrap", r"\b(wrap (?:it |this |things )?up|end (?:this|our|the) session|what.s worth keeping|what to keep)\b"),
        ("resume", r"\b(pick up|left off|resume|continue (?:our|my|this|where)|catch me up)\b"),
        ("briefing", r"\b(needs? my attention|(?:which|what) decisions (?:need another look|need review|should (?:i|we) revisit)|what.s due|brief me|daily briefing|prioritiz[es]? today)\b"),
        ("learn", r"\b(quiz me|practice|test my knowledge|what have i learned|(?:which|what) procedures need review|how (?:should|can) (?:i|we) test (?:this|the) procedure|reusable procedures?)\b"),
        ("research", r"\b(assumptions?|contradictions?|challenge my thinking|disagree)\b"),
        ("evidence", r"\b(check (?:the |my )?(?:sources?|evidence|claims?)|verify (?:the |my )?claims?)\b"),
        ("decisions", r"\b(past decisions|previous decisions|(?:what|why) did (?:we|i) decide|retrospective)\b"),
    )
    for intent, pattern in routes:
        match = re.search(pattern, normalized)
        if match:
            if intent in ("decisions", "research", "evidence"):
                topic = re.match(r"\s+(?:about|regarding|for|on|behind|supporting)\s+(.+)", normalized[match.end():])
                if topic:
                    return intent, topic[1].rstrip("?!.,") or "?"
            return intent, ""
    if normalized.strip(".!?") in {"help me work through this", "help me think this through"}:
        return "resume", ""
    return "context", request


REMINDER_KINDS = ("intention", "question", "assumption", "lesson", "procedure", "correction")
REMINDER_TIMING = ("early", "on_time", "late")
RATINGS_FOR_REMINDERS = ("useful", "irrelevant", "missed", "topic", "reset", *REMINDER_TIMING)
FEEDBACK_CHOICES = (*RATINGS_FOR_REMINDERS, *SELF_REPORTS, *RECOVERY_RATINGS)


def reminder_item(row):
    return row["kind"] in REMINDER_KINDS or (
        row["kind"] == "decision" and ("confidence" in row or bool(row.get("expected"))) and bool(row.get("due")))


def reminder_history(state, project, items, client=None, *, as_of=None):
    """Ratings require both a grant on the event and ongoing visibility of the record."""
    ratings = RATINGS_FOR_REMINDERS
    if as_of:
        ratings += ("recurred", "avoided", "reused", "not_reusable")
    allowed = {r["id"]: ratings for r in items if reminder_item(r)}
    if as_of:
        allowed.update({r["id"]: ("resumed", "repeated", *RECOVERY_RATINGS) for r in items if r["kind"] == "checkpoint"})
    return [e for e in state.get("feedback", []) if e["project"] == project
            and e["rating"] in allowed.get(e["id"], ())
            and (not as_of or e["date"] <= str(as_of)) and (not client or client in e["share"])]


def reminder_feedback(items, events, rating="", key=""):
    topic = topic_request(rating)
    if topic:
        reference, hint, cue = topic.groups()
        if not valid_cue(cue):
            return dict(preview=True, saved=False, prompt="Choose a short, non-sensitive reminder topic.")
        if reference or hint.casefold() in ("that", "this", "it", "that reminder", "this reminder"):
            preview = reminder_feedback(items, events, "topic", key)
            return dict(preview, cue=cue) if "target" in preview else preview
        terms = words(hint)
        matches = [r for r in items if reminder_item(r) and terms
                   and terms <= words(r["text"] + " " + r.get("topic", ""))
                   and (not key or r["id"] == key)]
        if len(matches) != 1:
            return dict(preview=True, saved=False, prompt="Which existing reminder should use this topic?",
                        candidates=[dict(id=r["id"], text=r["text"]) for r in matches[:5]])
        return dict(reminder_feedback(items, events, "topic", matches[0]["id"]), cue=cue)
    if rating == "topic_comparison":
        return topic_comparison(items, events)
    if rating and rating != "timing":
        if rating not in RATINGS_FOR_REMINDERS:
            raise ValueError("Choose a reminder rating")
        target = next((r for r in items if r["id"] == key and reminder_item(r)), None)
        preview = dict(saved=False, preview=True, rating=rating)
        if not target:
            return dict(**preview, prompt="Which reminder do you mean? Select an active item before saving.")
        return dict(**preview, target={k: target[k] for k in ("id", "kind", "text")})

    def counts(rows):
        total = Counter(e["rating"] for e in rows)
        rated = total["useful"] + total["irrelevant"]
        timed = sum(total[key] for key in REMINDER_TIMING)
        return dict(early=total["early"], late=total["late"], on_time=total["on_time"], timed=timed,
                    on_time_fraction=round(total["on_time"] / timed, 4) if timed else None,
                    useful=total["useful"], irrelevant=total["irrelevant"], missed=total["missed"],
                    rated=rated, useful_fraction=round(total["useful"] / rated, 4) if rated else None)

    months = defaultdict(list)
    for event in events:
        if event["rating"] not in ("reset", "topic"):
            months[event["date"][:7]].append(event)
    report = dict(**counts(events), months={m: counts(months[m]) for m in sorted(months)},
                  basis="Voluntary ratings of visible active items. Missed opportunities are counted separately.")
    if rating == "timing":
        timing_review(report, items, events, counts)
    return report


def topic_comparison(items, events):
    """Compare each visible reminder with itself across its latest topic change."""
    histories = defaultdict(list)
    for event in events:
        histories[event["id"]].append(event)

    def timing(reports):
        counts = Counter(e["rating"] for e in reports)
        return dict(timed=sum(counts[r] for r in REMINDER_TIMING), missed=counts["missed"],
                    **{r: counts[r] for r in REMINDER_TIMING})

    def summary(row):
        return (f'{row["on_time"]}/{row["timed"]} on time' if row["timed"] else "no timing reports") + (
            f', {row["missed"]} missed' if row["missed"] else "")

    rows = []
    unordered = 0
    directions = dict(higher=0, lower=0, same=0, unknown=0)
    for item in items:
        history = histories.get(item["id"], [])
        if not any(e.get("cue") for e in history):
            continue
        if any(a["date"] > b["date"] for a, b in zip(history, history[1:])):
            unordered += 1
            continue
        # Only the final setting each day can define the next full day.
        settings = {}
        current = set()
        for event in history:
            if event.get("cue") or event["rating"] == "reset":
                cue = words(event.get("cue", ""))
                if cue != current:
                    settings[event["date"]] = current = cue
        current, previous, changed = set(), "", ""
        for day, cue in settings.items():
            if cue != current:
                previous, changed, current = changed, day, cue
        if not current:
            continue
        reports = [e for e in history if previous < e["date"] and e["rating"] in (*REMINDER_TIMING, "missed")]
        before = timing(e for e in reports if e["date"] < changed and e["date"] not in settings)
        after = timing(e for e in reports if e["date"] > changed and e["date"] not in settings)
        excluded = sum(e["date"] in settings for e in reports)
        direction = "unknown"
        if before["timed"] and after["timed"]:
            delta = after["on_time"] * before["timed"] - before["on_time"] * after["timed"]
            direction = "higher" if delta > 0 else "lower" if delta < 0 else "same"
        directions[direction] += 1
        text = item["text"]
        rows.append(dict(id=item["id"], text=text if len(text) <= 160 else "Long reminder — review the full item",
                         changed=changed, before=before, after=after, direction=direction, excluded=excluded))

    rows.sort(key=lambda row: row["changed"], reverse=True)
    lines = ["On-time share after the latest visible topic change per reminder — "
             + ", ".join(f"{n} {label}" for label, n in directions.items()) + "."]
    for row in rows[:5]:
        lines.append(f'{row["text"]} ({row["changed"]}) — before {summary(row["before"])}, '
                     f'after {summary(row["after"])}. On-time share {row["direction"]}. '
                     f'Change-day reports excluded — {row["excluded"]}.')
    if len(rows) > 5:
        lines.append(f"Showing the five most recent changes out of {len(rows)}.")
    if unordered:
        lines.append(f"Skipped {unordered} reminders with out-of-order reports.")
    if not rows:
        lines.append("No comparable active reminder topics here.")
    lines.append("Only voluntary reports since the preceding change or reset count. Missing timing on either side "
                 "means unknown. Misses count separately. These reports cannot establish delivery or causation.")
    return dict(saved=False, directions=directions, comparisons=rows, unordered=unordered, progress_text="\n".join(lines))


def timing_review(report, items, events, counts):
    """Show reported timing by reminder without inferring delivery from a due date."""
    def summary(row):
        return f'{row["on_time"]} on time, {row["early"]} early, {row["late"]} late. {row["missed"]} missed.'

    grouped = defaultdict(list)
    for event in events:
        if event["rating"] in (*REMINDER_TIMING, "missed"):
            grouped[event["id"]].append(event)
    by_id = {r["id"]: r for r in items}
    rows = []
    for key, group in grouped.items():
        text = by_id[key]["text"]
        totals = counts(group)
        rows.append(dict(id=key, text=text if len(text) <= 160 else "Long reminder — review the full item",
                         latest=max(e["date"] for e in group),
                         **{k: totals[k] for k in (*REMINDER_TIMING, "missed", "timed", "on_time_fraction")}))
    rows.sort(key=lambda r: (r["late"] + r["early"] + r["missed"], r["latest"]), reverse=True)
    lines = [f'Overall reminder timing — {summary(report)}']
    if not report["timed"]:
        lines.append("No timing ratings yet.")
    elif report["late"] != report["early"]:
        problem = "late" if report["late"] > report["early"] else "early"
        lines.insert(0, f"Among early and late reports, the most common problem was that reminders arrived too {problem}.")
    lines.append(report["basis"])
    months = [(m, row) for m, row in report["months"].items() if row["timed"] or row["missed"]]
    if len(months) > 1:
        lines.append("Recent months with reports")
        lines.extend(f"{m} — {summary(row)}" for m, row in months[-6:])
    if len(rows) == 1:
        lines.append(f'All reports concern one reminder — {rows[0]["text"]}.')
    elif rows:
        lines.append("Breakdown by reminder, already included in the overall counts")
        lines.extend(f'{row["text"]} — {summary(row)}' for row in rows[:5])
    if len(rows) > 5:
        lines.append(f'Showing five of {len(rows)} reminders, most reported timing problems first.')
    lines.append("These reports do not measure delivery. Earlier missed reports may include late reminders.")
    if report["late"] or report["missed"]:
        lines.append("To try an earlier topic, select a reminder and say, for example, "
                     "“Bring that up when we discuss planning.” Review the preview before saving.")
    report.update(timing_items=rows[:5], timing_item_count=len(rows), timing_text="\n".join(lines))


def adapt_reminders(items, events):
    """Apply only explicitly approved feedback. Never infer preferences from silence."""
    settings = {}
    for event in events:
        if event["rating"] in REMINDER_TIMING:
            continue
        key = event["id"]
        if event["rating"] == "reset":
            settings.pop(key, None)
            continue
        prefs = settings.setdefault(key, {})
        if event["rating"] in RECOVERY_RATINGS:
            muted = prefs.setdefault("dismissed_passages", [])
            if event["rating"] == "passage_missed" and event["passage"] not in muted:
                muted.append(event["passage"])
            elif event["rating"] == "passage_helped" and event["passage"] in muted:
                muted.remove(event["passage"])
            continue
        if event["rating"] in ("resumed", "repeated"):
            if event["date"] >= prefs.get("resume_reported", ""):
                prefs.update(resume_reported=event["date"], needed_repetition=event["rating"] == "repeated")
            continue
        if event["rating"] in ("reused", "not_reusable"):
            if event["date"] >= prefs.get("reuse_reported", ""):
                prefs.update(reuse_reported=event["date"], reuse_difficult=event["rating"] == "not_reusable")
            continue
        if event["rating"] in ("recurred", "avoided"):
            if event["date"] >= prefs.get("mistake_reported", ""):
                prefs.update(mistake_reported=event["date"], mistake_recurred=event["rating"] == "recurred")
            continue
        if event["rating"] != "topic":
            prefs["reminder_rating"] = event["rating"]
        if event.get("cue"):
            prefs["cue"] = event["cue"]
    return [dict(r, **settings[r["id"]]) if r["id"] in settings else r for r in items]


def mistake_warning(row, today, *, include_older=False):
    if (not row.get("mistake_recurred") or row.get("reminder_rating") == "irrelevant"
            or row["kind"] not in ("lesson", "procedure", "correction")
            or row.get("due", row.get("created", "")) > str(today)):
        return ""
    day = row["mistake_reported"]
    age = (today - date.fromisoformat(day)).days
    if age < 0 or (age >= 30 and not include_older):
        return ""
    return f"The same mistake was reported again on {day}. What check could catch it earlier?"


def work_warning(row, today):
    warnings = [mistake_warning(row, today)]
    if (row.get("reuse_difficult") and row["kind"] in ("lesson", "procedure")
            and row.get("reminder_rating") != "irrelevant"
            and row.get("due", row.get("created", "")) <= str(today)
            and 0 <= (today - date.fromisoformat(row["reuse_reported"])).days < 30):
        warnings.append(f"You reported that you could not reuse this on {row['reuse_reported']}. "
                        "What changed in the task or conditions?")
    return "\n".join(filter(None, warnings))


def practice_items(state, project, items, query, today, client=None):
    """Attach only current, permitted prompts to an explicit transfer review."""
    if not reuse_request(query):
        return items
    events = reminder_history(state, project, items, client, as_of=today)
    return [dict(row, practice_warning=work_warning(row, today)) if row["kind"] == "procedure" else row
            for row in adapt_reminders(items, events)]


def reminder_match(row, tokens):
    matched = tokens & words(row["text"] + " " + row.get("topic", "") + " " + row.get("cue", ""))
    return matched - {"i", "we", "please", "help", "me", "my", "can", "could", "should", "our", "work", "again",
                      "check", "review", "use", "this", "that", "only", "if", "when", "before", "after", "with"}


# Numeric thresholds and generic qualifiers alone are weak reasons to interrupt work.
DECISION_QUALIFIERS = {unit.casefold() for unit in MEASUREMENT_SCALES} | set("""
    i my our me it its this that they their us if when while only after before during until from
    at by or than more less most least no not below above under over per percent percentage within
    must should could can will be was were are has have been stays stay remain remains reach reaches
    use using work works check test tests review success means conditions please help about
""".split())


def criterion_matches(row, tokens):
    trial = row["kind"] == "experience" and row.get("tests_draft") and row.get("state") == "active"
    if not tokens or (row["kind"] != "decision" and not trial):
        return set()
    terms = words(row.get("expected", "") + " " + row.get("constraints", ""))
    return {term for term in (tokens & terms) - DECISION_QUALIFIERS if any(c.isalpha() for c in term)}


def reminders(items, query, today, risks=(), flagged=(), incomplete=False):
    """Prioritize due work and useful suggestions. Keep muted items available in explicit reads."""
    tokens = words(query)
    states = defaultdict(set)
    unavailable = set()
    for risk in risks:
        if not risk.get("path") and "passage_status" not in risk:
            unavailable.update(risk["affected"])
        for key in risk["affected"]:
            states[key].add(risk["state"])
    result = []
    for r in reversed(items):
        rating = r.get("reminder_rating")
        if not reminder_item(r) or rating == "irrelevant":
            continue
        if r.get("due", r.get("created", "")) > str(today):
            continue
        overlap = sorted((tokens & words(r["text"] + " " + r.get("topic", ""))) | criterion_matches(r, tokens))
        cue = sorted(tokens & words(r.get("cue", "")))
        warning = work_warning(r, today) if reminder_match(r, tokens) else ""
        if r["kind"] == "correction" and not warning and not cue:
            continue
        if tokens and not (overlap or cue):
            continue
        if not tokens and not r.get("due") and r["kind"] in ("procedure", "lesson"):
            continue
        reason = "approved cue" if cue else "related" if overlap else "open"
        issues = states.get(r["id"], set())
        at_risk = r["kind"] == "decision" and (
            r["id"] in flagged or r["id"] in unavailable or bool(issues & {"changed", "missing", "disputed"}))
        priority = (not at_risk, not r.get("due"), r.get("due", ""), not warning,
                    rating not in ("useful", "missed"), not cue)
        reminder = dict(id=r["id"], kind=r["kind"], reason=reason, matched=(cue or overlap)[:5], due=r.get("due"))
        guidance_risk = issues and r["kind"] in ("procedure", "lesson")
        if warning or guidance_risk:
            detail = record_line(r)
            if len(detail) > 500:
                detail = "Open the complete item and check all its conditions before use."
            if warning:
                reason = "reported recurrence" if mistake_warning(r, today) else "reuse difficulty"
            else:
                reason = "evidence review"
            caution = "Evidence " + ", ".join(sorted(issues)) + ". Review before reuse." if guidance_risk else ""
            reminder.update(reason=reason, prompt="\n".join(filter(None, (caution, warning, detail))))
        if r["kind"] == "decision":
            detail = record_line(r)
            if len(detail) > 500:
                detail = "Open the full decision and check its original success criterion and conditions."
            reason = "forecast due" if "confidence" in r else "decision due"
            cautions = []
            if r["id"] in flagged:
                cautions.append("Possible conflict. Check the evidence.")
            if incomplete:
                cautions.append("Conflict review incomplete.")
            if issues:
                cautions.append("Evidence " + ", ".join(sorted(issues)) + ". Review before use.")
            if r["id"] in unavailable:
                cautions.append(UNAVAILABLE_SUPPORT)
            reminder.update(reason=reason, prompt="\n".join([detail, *cautions, "What actually happened?"]))
        result.append((priority, reminder))
    result.sort(key=lambda pair: pair[0])
    return [row for _, row in result[:5]]
