"""Traceable local signals for the assistant. No inferred claim is automatically verified."""
from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter
from itertools import combinations
import re
import hashlib
import json

from assistant_core import current_items, dependents_of, evidence_graph, graph_links, page_aliases, scoped_pages, source_impact, passage_alert
from assistant_progress import record_line
from assistant_reasoning import CONDITION, REVISION_NOTICE, SCOPE_PREFIX, passage_reason, quotation_issue, retired_lines
from knowledge import INGEST, files, registry
from session_work import CITATION_CHANGE, CLAIM_REVIEW, CLAIM_REVISION, DECISION_REVISION, FORECAST_REVISION, counterevidence_for
from session_work import HUMAN_JUDGMENT, HUMAN_REVIEW, REVIEW_HISTORY, REVIEW_HISTORY_TARGET, comparison_statement
from wiki_references import prose, reference_targets


def source_version(root, name):
    """Bound work per file and refuse traversal, aliases, linked paths and non-files."""
    if (not name.startswith("raw/") or any(c in name for c in ("\\", ":", "\x00"))
            or any(part in ("", ".", "..") for part in name.split("/"))):
        return "unchecked", None
    path = root / name
    try:
        if path.resolve() != path or path.is_symlink() or path.is_junction():
            return "unchecked", None
        if not path.exists():
            return "missing", None
        if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            return "unchecked", None
        with path.open("rb") as stream:
            data = stream.read(8 * 1024 * 1024 + 1)
        if len(data) <= 8 * 1024 * 1024:
            return "present", hashlib.sha256(data).hexdigest()
    except (OSError, RuntimeError, ValueError):
        pass
    return "unchecked", None


def decision_originals(root, items, tracked=()):
    """Trace current decision links, keeping separate limits for notes and originals."""
    decisions = {r["id"]: r for r in items if r["kind"] == "decision"}
    if not decisions:
        return
    pages = {}
    if any("wiki/" in r.get(field, "") for r in items for field in ("evidence", "assumptions", "prerequisite")):
        try:
            pages = scoped_pages(root, next(iter(decisions.values()))["project"])
        except (OSError, ValueError, RuntimeError):
            # An unreadable wiki leaves note links unchecked. Direct citations still work.
            pass
    for impact in source_impact(pages, items, decisions, checkpoint_tokens=tracked):
        name = impact["path"]
        status, digest = "unchecked", None
        if name in pages:
            status, digest = "present", pages[name]["digest"]
        elif name and name.startswith("raw/"):
            status, digest = source_version(root, name)
        yield impact, [decisions[k] for k in impact["affected"] if k in decisions], status, digest


def checkpoint_originals(root, state, rows, today):
    """Keep comparison data local, separate from both shared items and approval pins."""
    for row in rows:
        if row.get("kind") != "checkpoint" or row["state"] != "active":
            continue
        items = current_items(state, row["project"], today)
        versions = {}
        for impact, _, status, digest in decision_originals(root, items):
            if status == "unchecked":
                continue
            token = hashlib.sha256(impact["path"].encode()).hexdigest()
            for key in impact["direct"]:
                versions.setdefault(key, {})[token] = digest or status
        if versions:
            state.setdefault("checkpoint_sources", {})[row["id"]] = versions


def compare_originals(root, state, items, anchor):
    versions = state.get("checkpoint_sources", {}).get(anchor, {})
    changes, unchecked, matched = [], 0, 0
    tracked = {token for sources in versions.values() for token in sources}
    reachable = defaultdict(set)
    for impact, decisions, status, digest in decision_originals(root, items, tracked):
        name = impact["path"]
        if not name:
            unchecked += 1
            continue
        token = hashlib.sha256(name.encode()).hexdigest()
        for decision in decisions:
            reachable[decision["id"]].add(token)
        if status == "unchecked":
            unchecked += 1
            continue
        previous = {versions.get(key, {}).get(token) for key in impact["direct"]} - {None}
        if len(previous) != 1:
            unchecked += 1
            continue
        old = previous.pop()
        if old == (digest or status):
            if digest:
                matched += 1
            else:
                unchecked += 1
            continue
        change = "missing" if not digest else "now present" if old == "missing" else "changed"
        changes.append(dict(path=name, change=change, decisions=[record_line(r) for r in decisions]))
    report = dict(changes=changes, unchecked=unchecked, matched=matched)
    if tracked:
        # Only consider fingerprints held by current records. A second visible route
        # to the same source still counts, even when the original citation disappeared.
        graph = evidence_graph({}, items)
        edges = {key: refs & graph.keys() for key, refs in graph.items()}
        lost = []
        for row in items:
            if row["kind"] != "decision":
                continue
            key = row["id"]
            cited = dependents_of(edges, [key]).intersection(versions)
            if any(token not in reachable[key] for ref in cited for token in versions[ref]):
                lost.append(record_line(row))
        if lost:
            report["lost_support"] = lost
    return report


def evidence_version(root, item):
    name = item.get("evidence", "").partition("#")[0]
    return source_version(root, name)[1] if "," not in name else None


def review_binding(item, passage):
    fields = {k: item.get(k) for k in ("id", "project", "text", "topic", "constraints", "evidence", "locator", "quote")}
    return hashlib.sha256(json.dumps([fields, passage["sha256"]], sort_keys=True).encode()).hexdigest()


def judgment_versions(root, reviewed):
    """Recheck saved claim and source fingerprints without exporting paths or reasons."""
    versions = {}
    counts = Counter()
    for item, review in reviewed:
        path = item.get("evidence", "").partition("#")[0]
        if path not in versions and len(versions) < 16:
            versions[path] = source_version(root, path)
        status, digest = versions.get(path, ("unchecked", None))
        if not digest:
            counts[status] += 1
        elif review_binding(item, dict(sha256=digest)) != review["binding"]:
            counts["changed"] += 1
        else:
            counts["unchanged"] += 1
            counts[review["verdict"]] += 1
    return counts


def current_review(reviews, item, passage):
    review = reviews.get(item["id"])
    if review and passage["status"] == "exact" and review["binding"] == review_binding(item, passage):
        return review


def citation_baseline(items, pins):
    """Resolve a pin only for its original path, including procedure examples."""
    paths = {}
    for row in items:
        for source in (row, *row.get("procedure_sources", ())):
            if source["id"] in pins:
                paths[source["id"]] = source.get("evidence", "").partition("#")[0]

    def baseline(path, key):
        return pins[key] if paths.get(key) == path else None

    return baseline


def handoff_checks(root, state):
    """Check at most sixteen relevant originals. Never send their content to a model."""
    pins = state.get("source_pins", {})
    quoted = {r["id"]: r for r in state["items"] if r.get("kind") == "claim" and r.get("quote")}
    baseline = citation_baseline(state["items"], pins)
    ledger = None
    versions = {}
    remaining = 16

    def check(impact):
        nonlocal ledger, remaining
        name = impact["path"]
        if name not in versions:
            if not remaining:
                return "unchecked"
            remaining -= 1
            versions[name] = source_version(root, name)
        status, digest = versions[name]
        if not digest:
            return status
        if ledger is None:
            ledger = {}
            log = root / "wiki/log.md"
            if log.is_file() and log.resolve() == log and log.stat().st_size <= 8 * 1024 * 1024:
                for line in prose(log.read_text(encoding="utf-8")):
                    match = INGEST.search(line)
                    if match:
                        ledger[match[1]] = match[2].lower()
        baselines = [pin for key in impact["direct"] if (pin := baseline(name, key))]
        if name in ledger:
            baselines.append(ledger[name])
        if any(not digest.startswith(old) for old in baselines):
            return "changed"
        # A quotation problem belongs to one claim, even when several cite the same file.
        issues = {}
        status = "unchanged" if baselines else "unchecked"
        for key in impact["direct"]:
            if key not in quoted:
                continue
            if not remaining:
                status = "unchecked"
                break
            remaining -= 1
            rows = {name: dict(sha256=digest, status="present")}
            passage = next(check_passages(root, [quoted[key]], rows, pins))
            if passage["status"] != "exact":
                issues[key] = passage
                continue
            review = current_review(state.get("claim_reviews", {}), quoted[key], passage)
            if review and review["verdict"] != "supports":
                issues[key] = dict(passage, status="disputed")
            elif issue := quotation_issue(quoted[key], name):
                issues[key] = issue
        return (status, issues) if issues else status

    check.baseline = baseline
    return check


def locate_quote(lines, first, last, quote):
    """Return only locations, never disclose surrounding source text."""
    snippet = "\n".join(lines[first-1:last])
    quote = quote.replace("\r\n", "\n").replace("\r", "\n")
    start = snippet.find(quote) if quote.strip() else -1
    if start < 0:
        return dict(status="mismatch")
    matches = []
    span = quote.count("\n")
    offset, line = 0, first
    while start >= 0 and len(matches) < 3:
        line += snippet.count("\n", offset, start)
        matches.append(f"L{line}-L{line + span}" if span else f"L{line}")
        offset = start
        start = snippet.find(quote, start + 1)
    if len(matches) > 1:
        return dict(status="ambiguous", matches=matches, more_matches=start >= 0)
    # Check the sentence edges, including a qualification just outside the locator.
    end = offset + len(quote)
    prefix = snippet[snippet.rfind("\n", 0, offset) + 1:offset].rstrip()
    suffix = snippet[end:].partition("\n")[0].lstrip()
    following = lines[line + span].strip() if line + span < len(lines) else ""
    adjacent = suffix.lstrip(".!? ") or following
    if not adjacent and line + span + 1 < len(lines):
        adjacent = lines[line + span + 1].strip()
    if line in retired_lines(lines[:line]) and not any(retired_lines(quote.splitlines())):
        return dict(status="incomplete", matches=matches, retired_context=True)
    if REVISION_NOTICE.match(adjacent):
        return dict(status="incomplete", matches=matches, revision_notice=True)
    clipped = (prefix and not re.fullmatch(r"(?:[-*+]|\d+[.)]|#{1,6}|>)", prefix)
               and not (prefix.endswith((".", "!", "?")) and snippet[offset - 1].isspace()))
    if suffix and suffix not in (".", "!", "?") and not (
            quote.endswith((".", "!", "?")) and snippet[end].isspace()):
        clipped = True
    if not prefix and line > 1 and SCOPE_PREFIX.search(lines[line - 2]):
        clipped = True
    if CONDITION.match(quote) or CONDITION.match(suffix.lstrip(".!? ")) or (
            not suffix.strip(".!? ") and CONDITION.match(following)):
        clipped = True
    return dict(status="incomplete" if clipped else "exact", matches=matches)


def check_passages(root, items, rows, pins):
    """Match a supplied quotation locally. A text match says nothing about entailment."""
    for item in items:
        if item["kind"] != "claim" or not item.get("quote"):
            continue
        reference = item.get("evidence", "")
        path, separator, locator = reference.rpartition("#")
        if not separator or reference in rows:
            path, locator = reference, item.get("locator", "")
        result = dict(id=item["id"], path=path, locator=locator, status="unavailable")
        record = rows.get(path)
        if not record or not record.get("sha256"):
            yield result
            continue
        result["sha256"] = record["sha256"]
        source = root / path
        line_range = re.fullmatch(r"L([1-9]\d{0,8})(?:-L?([1-9]\d{0,8}))?", locator)
        if separator and item.get("locator") and locator != item["locator"]:
            result["status"] = "conflicting-locators"
        elif locator and not line_range:
            result["status"] = "unsupported-locator"
        elif (source.is_symlink() or source.resolve() != source or not source.is_relative_to(root / "raw")
              or source.suffix.lower() not in {".txt", ".md", ".rst", ".csv", ".vtt", ".srt"}):
            result["status"] = "unsupported-source"
        else:
            try:
                with source.open("rb") as stream:
                    data = stream.read(8 * 1024 * 1024 + 1)
            except OSError:
                yield result
                continue
            if len(data) > 8 * 1024 * 1024:
                result["status"] = "too-large"
            elif hashlib.sha256(data).hexdigest() != record["sha256"]:
                result["status"] = "changed-during-review"
            else:
                try:
                    lines = data.decode("utf-8-sig").splitlines()
                except UnicodeDecodeError:
                    result["status"] = "unsupported-encoding"
                else:
                    first, last = 1, len(lines)
                    if line_range:
                        first = int(line_range[1])
                        last = int(line_range[2] or line_range[1])
                    if first > last or last > len(lines):
                        result["status"] = "invalid-range"
                    else:
                        result.update(locate_quote(lines, first, last, item["quote"]))
        changed = record["status"] == "changed" or pins.get(item["id"], record["sha256"]) != record["sha256"]
        if result.get("matches") and changed:
            result["match_status"] = result["status"]
            result["status"] = "changed"
        yield result


def source_records(root, report, *, only=None):
    rows = {r["path"]: r for r in registry(root, report, only=only)}
    if report.findings:
        report.finish()
    return rows


def audit_sources(root, pages, items, report, pins, reviews, *, roots=None):
    rows = source_records(root, report)
    gaps, disputed = [], []
    for name, page in pages.items():
        refs = [r for r in page["refs"] if r.startswith(("raw/", "inbox/"))]
        if not refs and page["meta"].get("type") != "decision":
            gaps.append(name)
        if any("[!warning] conflicting evidence" in line.casefold() for line in prose(page["body"])):
            disputed.append(name)
    for item in items:
        if item["kind"] in ("claim", "hypothesis", "assumption") and not item.get("evidence"):
            gaps.append(item["id"])
    sources, alerts = [], []
    baseline = citation_baseline(items, pins)
    passages = list(check_passages(root, items, rows, pins))
    issues = {p["id"]: p for p in passages if p["status"] not in ("exact", "changed", "unavailable")}
    by_id = {item["id"]: item for item in items}
    human = {}
    for passage in passages:
        key = passage["id"]
        if review := current_review(reviews, by_id[key], passage):
            human[key] = review
            if review["verdict"] != "supports":
                issues[key] = dict(passage, status="disputed")
        if passage["status"] == "exact" and key not in issues:
            if issue := quotation_issue(by_id[key], passage["path"]):
                issues[key] = issue

    for impact in source_impact(pages, items, roots, passage_issues=issues, baseline=baseline):
        if "passage_status" in impact:
            alerts.append(passage_alert(impact, issues))
            continue
        key = impact["path"]
        if key is None:
            gaps.extend(impact["affected"])
            alerts.append(dict(**impact, state="unchecked", reason="Linked knowledge is unavailable."))
            continue
        record = rows.get(key, {})
        status = record.get("status", "missing")
        if key.startswith("inbox/"):
            path = root / key
            if "\\" not in key and ":" not in key and ".." not in key.split("/") and path.resolve() == path and path.is_file():
                status = "unverified"
        if record.get("sha256") and any(pin != record["sha256"] for k in impact["direct"] if (pin := baseline(key, k))):
            status = "changed"
        if status in ("changed", "missing"):
            alerts.append(dict(**impact, state=status))
        elif status != "ingested" and not all(baseline(key, k) for k in impact["direct"]):
            alerts.append(dict(**impact, state="unchecked"))
        sources.append(dict(**impact, state=status, sha256=record.get("sha256"), recorded=record.get("recorded")))
    return dict(evidence_alerts=alerts, passages=passages, sources=sources, gaps=sorted(set(gaps)), conflicts=sorted(disputed),
                human_reviews=human,
                caveat="Reference, digest and literal quotation checks only. Read the cited passage before trusting a claim.")


def checked_revision(state, text, target, new, sources, lines, **details):
    retained = {k: target[k] for k in ("topic", "constraints", "due", "expires") if k in target}
    lines.extend(f"{key.capitalize()} — {value}" for key, value in retained.items())
    kind = target["kind"]
    lines.extend([f"Approval retires the old {kind} for all readers. The new {kind} starts private.",
                  f"Approve the {kind} and its revised evidence?"])
    row = dict(key="1", kind=kind, text=new, line=1, end_line=text.count("\n") + 1, supersedes=target["id"],
               checked_sources=sources, **retained, **details)
    binding = json.dumps([state, text, row, lines], sort_keys=True).encode()
    return dict(saved=False, preview=True, requires_approval=True, source=hashlib.sha256(text.encode()).hexdigest(),
                changes=[row], review_text="\n".join(lines), review_id=hashlib.sha256(binding).hexdigest())


def resolve_premises(target, premises, successors):
    """Resolve one ordered list of explicit links without guessing revisions."""
    pairs, seen = [], set()
    for reference in target.get("assumptions", "").split(","):
        original = current = premises.get(reference.strip())
        if not original:
            return None
        while current["state"] == "superseded":
            key = current["id"]
            if key in seen or len(successors[key]) != 1 or successors[key][0]["kind"] != current["kind"]:
                return None
            seen.add(key)
            current, = successors[key]
        if current["state"] != "active" or current["id"] in seen:
            return None
        seen.add(current["id"])
        pairs.append((original, current))
    return pairs


def premise_index(records):
    premises = {r["id"]: r for r in records if r["kind"] in ("claim", "assumption", "hypothesis")}
    successors = defaultdict(list)
    for row in premises.values():
        if row.get("supersedes") and row["state"] in ("active", "superseded"):
            successors[row["supersedes"]].append(row)
    return premises, successors


def revision_explainer(root, state, records):
    """Follow only approved, in-scope revisions. The original links remain unchanged."""
    premises, successors = premise_index(records)
    check = handoff_checks(root, state)

    def explain(parent):
        if parent["kind"] not in ("decision", "assumption", "hypothesis"):
            return ""
        lines = []
        links = [key.strip() for key in parent.get("assumptions", "").split(",")]
        unresolved = len(links) != len(set(links))
        for key in dict.fromkeys(links):
            if key in premises and premises[key]["state"] == "active":
                continue
            pairs = resolve_premises({"assumptions": key}, premises, successors)
            if not pairs:
                unresolved = True
                continue
            old, latest = pairs[0]
            lines.append(f'This {parent["kind"]} still links to the earlier {old["kind"]}.')
            lines.append("Earlier wording — " + old["text"])
            lines.append("Approved replacement — " + latest["text"])
            if latest.get("constraints"):
                lines.append("Replacement conditions — " + latest["constraints"])
            for source in latest.get("evidence", "").split(","):
                path = source.strip().partition("#")[0]
                if not path.startswith("raw/"):
                    continue
                status = check(dict(path=path, direct=[latest["id"]]))
                if isinstance(status, tuple):
                    status, issues = status
                    issue = issues[latest["id"]]
                    if issue["status"] == "disputed":
                        lines.append("You questioned whether the replacement quotation supports the claim.")
                    else:
                        lines.append(issue.get("reason") or passage_reason(issue))
                reference = source.strip()
                if "#" not in reference and latest.get("locator"):
                    reference += "#" + latest["locator"]
                lines.append(f"Replacement source — {reference} ({status}).")
        if lines:
            if unresolved:
                lines.append("Also check missing, ambiguous or repeated links before revising this record.")
            if parent["kind"] != "decision":
                lines.append(f'Review the {parent["kind"]} first. Then reconsider the decision.')
            lines.append(f'No links changed. Suggested request — Revisit our {parent["kind"]} “{parent["text"]}”.')
        return "\n".join(lines)

    return explain


def review_dependencies(target, records):
    """Check each reachable premise once. Only the target's own links may change."""
    premises, successors = premise_index(records)
    direct = resolve_premises(target, premises, successors)
    if not direct:
        raise ValueError("Check the direct premises. A link is missing, duplicated, unsupported or has no unique active version.")
    graph = TopologicalSorter()
    graph.add(target["id"], *(r["id"] for _, r in direct))
    pending = [current for _, current in direct]
    seen = {r["id"] for r in pending}
    links = []
    for parent in pending:
        if parent.get("prerequisite"):
            raise ValueError("Review prerequisites in a detailed local correction.")
        if not parent.get("assumptions"):
            continue
        children = resolve_premises(parent, premises, successors)
        if not children:
            raise ValueError(f'Check the supporting links for “{parent["text"]}”. A premise is unavailable or ambiguous.')
        for old, child in children:
            if old["id"] != child["id"]:
                raise ValueError(f'Revisit the {parent["kind"]} “{parent["text"]}” first. It still cites “{old["text"]}”, '
                                 f'now replaced by “{child["text"]}”. Review that link separately.')
            graph.add(parent["id"], child["id"])
            links.append(f'“{parent["text"]}” depends on “{child["text"]}”.')
            if child["id"] not in seen:
                pending.append(child)
                seen.add(child["id"])
    try:
        graph.prepare()
    except CycleError:
        raise ValueError("The premises form a cycle. Check the supporting links before approval.") from None
    return direct, pending, links


def decision_revision_preview(root, state, items, records, text, report):
    """Review premises locally. Never infer a replacement from similarity."""
    def decline(message):
        return dict(saved=False, preview=True, changes=[], review_text=message, prompt=message)

    prediction = FORECAST_REVISION.fullmatch(text)
    match = prediction or DECISION_REVISION.fullmatch(text)
    if not match or (prediction and (prediction["verb"].casefold() == "revisit") == bool(prediction["after"])):
        return decline("Quote the exact action. For forecasts, give both percentages, for example "
                       "“Revise my forecast for ‘add a filter’ from 80% to 60%.”")
    verb = match["verb"].casefold()
    update = prediction if verb != "revisit" else None
    subject = "decision" if prediction else match["kind"].casefold()
    if not prediction and ((verb != "revisit") != bool(match["claim"] or match["all"])
                           or (verb in ("change", "revise")) != bool(match["new"])):
        return decline(f"Revisit the {subject} first. To keep or change it, refer to the reviewed premises.")
    targets = [r for r in items if r["kind"] == subject and r["text"] == match["old"][1:-1]]
    if len(targets) != 1:
        return decline(f"Quote one uniquely worded active {subject} in this project.")
    target, = targets
    forecast = subject == "decision" and "confidence" in target and bool(target.get("expected", "").strip())
    if prediction and not forecast:
        return decline("Choose an open forecast with a recorded probability and success criterion.")
    if forecast and not update and verb != "revisit":
        return decline("Review the forecast separately. Give its current and proposed percentages explicitly.")
    if (not forecast and ("confidence" in target or target.get("expected"))) or any(target.get(k) for k in (
            "evidence", "reason", "alternatives", "position", "classification", "prerequisite",
            "quote", "locator", "answer", "draft_id", "tests_draft", "trial_id", "replaces")):
        return decline("Use a detailed local correction to review the forecast or other supporting details.")
    try:
        pairs, linked, dependencies = (review_dependencies(target, records)
                                       if target.get("assumptions") or not forecast else ([], [], []))
    except ValueError as error:
        return decline(str(error))
    changed = [current for old, current in pairs if old["id"] != current["id"]]
    details = {}
    if update:
        probability = int(update["after"]) / 100
        if int(update["before"]) / 100 != target["confidence"] or probability > 1:
            return decline("Check the current percentage and give a new whole percentage from 0 to 100.")
        if changed and not update["all"]:
            return decline("A premise changed. Revisit the decision, then say “based on the reviewed premises”.")
        if not changed and probability == target["confidence"]:
            return decline("The probability and supporting premises are unchanged.")
        details.update(confidence=probability, expected=target["expected"])
    elif not changed and verb != "revisit":
        return decline("No direct premise has been superseded.")
    claim = None if prediction else match["claim"]
    if claim and (len(changed) != 1 or changed[0]["kind"] != "claim" or claim[1:-1] != changed[0]["text"]):
        return decline(f"One named claim does not match all revisions. Revisit the {subject} and review every premise.")
    new = match["new"][1:-1].strip() if not prediction and match["new"] else target["text"]
    if not new or len(new) > 16000 or any(r["kind"] == subject and r["id"] != target["id"]
                                         and r["text"].strip().casefold() == new.casefold() for r in items):
        return decline(f"Use distinct {subject} wording of at most 16000 characters.")
    readers = ", ".join(target["share"]) or "local only"
    lines = ["Nothing saved.", f'{subject.capitalize()} — {target["text"]}', f"Current readers — {readers}"]
    if forecast:
        lines.append(f'Current forecast — {target["confidence"] * 100:g}% chance of {target["expected"]}')
        if update:
            lines.append(f'Proposed probability — {probability * 100:g}%. The success criterion stays the same.')
            lines.append("Only revise before you know the outcome. The latest forecast will count toward accuracy.")
    pins, sources = state.get("source_pins", {}), {}
    registry_rows = None
    lines.extend(dependencies)
    supporting = [(None, row) for row in linked[len(pairs):]]
    for old, current in pairs + supporting:
        kind = current["kind"]
        if old is None:
            lines.append(f'Supporting {kind} — {current["text"]}')
        elif old["id"] != current["id"]:
            lines.extend([f'Previous {kind} — {old["text"]}', f'Revised {kind} — {current["text"]}'])
        else:
            lines.append(f'Unchanged {kind} — {current["text"]}')
        if current.get("constraints"):
            lines.append(f'Conditions — {current["constraints"]}')
        evidence = current.get("evidence", "")
        if kind != "claim" and not (evidence or current.get("quote") or current.get("locator")):
            lines.append("No cited source. This premise remains unverified.")
            continue
        if kind != "claim" or not current.get("quote") or not evidence.startswith("raw/") or "," in evidence:
            return decline("Review each sourced premise as a claim quoting one original.")
        if registry_rows is None:
            registry_rows = source_records(root, report)
        check = next(check_passages(root, [current], registry_rows, pins))
        if check["status"] != "exact":
            return decline(f'Check “{current["text"]}”. ' + passage_reason(check))
        if pins.get(current["id"]) != check["sha256"]:
            return decline("A claim lacks a confirmed source version. Review its citation first.")
        if review := current_review(state.get("claim_reviews", {}), current, check):
            lines.append(f'Your private review — {review["verdict"]}. {review["reason"]}')
        sources[check["path"]] = check["sha256"]
        locator = f' ({current["locator"]})' if current.get("locator") else ""
        lines.append(f'Checked quotation — {evidence}{locator} “{current["quote"]}”')
    comparisons = counterevidence_for(linked, {r["id"] for r in linked})
    for pair in comparisons["counterevidence"]:
        lines.append(f'Possible conflict — “{comparison_statement(pair, "anchor")}” and '
                     f'“{comparison_statement(pair, "candidate")}”. {pair["question"]}')
    if comparisons["counterevidence_truncated"]:
        lines.append("Only ten comparisons shown. Check remaining premises before approval.")
    if changed or update:
        for dependent in items:
            if any(target["id"] == ref.strip().partition("#")[0]
                   for field in ("assumptions", "evidence", "prerequisite") for ref in dependent.get(field, "").split(",")):
                lines.append(f'Approval will leave this {dependent["kind"]} linked to the retired version — {dependent["text"]}')
    lines.append(f"Check each premise and whether the {subject} still follows.")
    if verb == "revisit":
        lines.extend(f"{key.capitalize()} — {target[key]}" for key in ("topic", "constraints", "due", "expires") if key in target)
        if forecast:
            lines.append("To update the forecast, quote the action and give the current and proposed percentages."
                         + (" Include “based on the reviewed premises”." if changed else ""))
        elif not changed:
            lines.append(f"No premise has been replaced. What evidence would change this {subject}?")
        else:
            lines.append(f"Would you keep the {subject} or change it based on the reviewed premises?")
        return decline("\n".join(lines))
    lines.append(f"Proposed {subject} — {new}")
    if pairs:
        details["assumptions"] = ",".join(r["id"] for _, r in pairs)
    return checked_revision(state, text, target, new, sources, lines, **details)


def original_path(path):
    return (path.startswith("raw/") and not any(c in path for c in "#,\\:\r\n\x00")
            and all(part not in ("", ".", "..") for part in path.split("/")))


def named_originals(root, project, subject):
    """Resolve names from filenames and explicit source lists on visible project notes."""
    def normalize(name):
        return re.sub(r"[-_\s]+", " ", name.casefold()).strip()

    name = normalize(subject)
    names = {name, name.removeprefix("the ")} - {""}
    matches = defaultdict(set)
    for file in files(root, "raw"):
        if file.name != ".gitkeep" and normalize(file.stem) in names:
            path = file.relative_to(root).as_posix()
            if original_path(path):
                matches[path] = set()
    for note, page in scoped_pages(root, project).items():
        meta = page["meta"]
        labels = [meta.get("title", ""), *page_aliases(meta)]
        if not any(normalize(label) in names for label in labels):
            continue
        for _, path in reference_targets(page["declared_sources"], "", lambda *_: None):
            if original_path(path):
                matches[path].add(note)
    return matches


def citation_packet(state, text, row, lines):
    binding = json.dumps([state, text, row, lines], sort_keys=True).encode()
    return dict(saved=False, preview=True, changes=[row], review_text="\n".join(lines), review_audience=[],
                review_id=hashlib.sha256(binding).hexdigest())


def citation_preview(root, state, items, text, report, today):
    """Distinguish a locator repair from a private replacement of the claim itself."""
    def decline(reason):
        return dict(saved=False, preview=True, changes=[], review_text=reason, prompt=reason)

    revise = CLAIM_REVIEW.match(text)
    match = CLAIM_REVISION.fullmatch(text) if revise else CITATION_CHANGE.fullmatch(text)
    human = HUMAN_REVIEW.match(text)
    history = REVIEW_HISTORY.match(text)
    clear = history and re.match(r"^(?:please )?(?:forget|clear) ", text, re.I)
    keep = human and re.search(r"(?<=[.!?]) +keep my previous review[.!]?$", text, re.I)
    if history:
        match = REVIEW_HISTORY_TARGET.fullmatch(text)
        if not match or (clear and match["page"]):
            return decline("Quote one exact claim. Page numbers apply only when reading earlier reviews.")
    if human:
        match = HUMAN_JUDGMENT.fullmatch(text[:keep.start()] if keep else text)
        if not match or not match["reason"].strip():
            return decline('Try “I checked the claim "All passed." The quote supports it because …” and give your reason.')
    if revise and not match:
        return decline("Quote the original claim, new claim and exact passage. Give its source file or line numbers.")
    if not match:
        return decline('Quote one exact claim and its lines, for example “For the claim "Repeat succeeded.", use line 3.”')
    wording = match["claim"][1:-1]
    variants = {wording}
    if not history and not human and not revise and wording.endswith(","):
        # A comma may be inside the closing quote in ordinary English.
        variants.update((wording[:-1], wording[:-1] + "."))
    targets = [r for r in items if r["kind"] == "claim" and r["text"] in variants]
    if len(targets) != 1 or not targets[0].get("quote"):
        return decline("Choose one uniquely worded active claim with an existing quotation in this project.")
    target, = targets
    retained = state.get("claim_review_history", {}).get(target["id"], [])
    if clear:
        if not retained:
            return decline("There are no earlier private reviews to clear for this claim.")
        row = dict(key="1", kind="claim", citation_id=target["id"], text=target["text"], clear_history=True)
        return citation_packet(state, text, row, [
            "Nothing saved.", f'Claim — {target["text"]}',
            f"Remove all earlier private reviews ({len(retained)}) and keep the latest review?",
            "This includes hidden reviews. Backups and earlier copies may remain."])
    path = target.get("evidence", "").partition("#")[0]
    if not path.startswith("raw/") or "," in target.get("evidence", ""):
        return decline("Review this reference locally. Choose a claim citing one original.")
    original = path
    notes = []
    if not human and not history and (file := match["file"] or match["source"]):
        subject = file[1:-1] if file[0] in "\"'‘“" else file
        if "/" in subject or "\\" in subject:
            path = subject
        else:
            matches = named_originals(root, target["project"], subject)
            choices = sorted(matches)
            if not choices:
                return decline("No matching original found. Select a file or give its quoted raw/ path.")
            if len(choices) > 1:
                prompt = "Which original do you mean? Select the file or quote its full path.\n" + "\n".join(choices[:5])
                if len(choices) > 5:
                    prompt += f"\n{len(choices) - 5} more matches."
                return decline(prompt) | dict(choices=choices[:5], omitted=max(0, len(choices) - 5))
            path, = choices
            notes = sorted(matches[path])
        if not original_path(path):
            return decline("Name one file under raw/ without line numbers in its name.")
    switching = path != original
    if switching and not (match["quote"] or match["passage"]):
        return decline("Quote the complete passage in the new file before changing sources.")
    replacing = revise or switching
    proposed = target
    quote = target["quote"]
    if not human and not history:
        reference = path
        if match["first"]:
            reference += "#L" + match["first"] + ("-L" + match["last"] if match["last"] else "")
        if supplied := match["quote"] or match["passage"]:
            quote = supplied[1:-1]
        proposed = dict(target, evidence=reference, quote=quote)
        proposed.pop("locator", None)
    if replacing:
        new = match["new"][1:-1].strip() if revise else target["text"]
        if not new or len(new) > 16000 or any(r["kind"] == "claim" and r["text"].strip().casefold() == new.casefold()
                                             and (not switching or r["id"] != target["id"]) for r in items):
            return decline("Use distinct claim wording of at most 16000 characters.")
        if "confidence" in target or any(target.get(key) for key in (
                "position", "classification", "assumptions", "prerequisite", "reason", "alternatives", "expected",
                "draft_id", "tests_draft", "trial_id", "answer", "replaces")):
            return decline("Review the claim's other supporting details in a detailed local correction.")
        proposed["text"] = new
    if not human and not history and proposed == target:
        return decline("This claim already uses that quotation and location.")
    records = source_records(root, report, only={path})
    # A new claim gets its own reviewed source version. A locator repair must keep the original pin.
    pins = state.get("source_pins", {})
    check = next(check_passages(root, [proposed], records, {} if replacing else pins))
    if check["status"] != "exact":
        return decline(passage_reason(check))
    if not human and not history and not match["first"]:
        proposed["evidence"] += "#" + check["matches"][0]
        if proposed == target:
            return decline("This claim already uses that quotation and location.")
    impact = next(source_impact({}, items, passage_issues={target["id"]: check}))
    decisions = [r["text"] for r in items if r["kind"] == "decision" and r["id"] in impact["affected"]]
    old = target["evidence"] + (" (locator " + target["locator"] + ")" if target.get("locator") else "")
    readers = ", ".join(target["share"]) or "local only"
    lines = [f'Claim — {target["text"]}', f'Current — {old} “{target["quote"]}”',
             f'Proposed — {proposed["evidence"]} “{quote}”', f'Existing readers — {readers}']
    lines.extend(f"Source listed by — {note}" for note in notes)
    previous = state.get("claim_reviews", {}).get(target["id"])
    applicable = current_review(state.get("claim_reviews", {}), target, check)
    if (history or keep) and not applicable:
        return decline("No current private review matches this claim, its conditions and this source version.")
    if history:
        def visible(entry):
            return {key: entry[key] for key in ("date", "verdict", "reason")}

        page = int(match["page"] or 1)
        start = (page - 1) * 5
        earlier = [entry for entry in reversed(retained) if entry["binding"] == applicable["binding"]]
        shown = [visible(entry) for entry in earlier[start:start + 5]]
        lines = lines[:2]
        if target.get("constraints"):
            lines.append("Conditions — " + target["constraints"])
        lines.extend(f"Linked decision — {decision}" for decision in decisions)
        lines.append("Only the current review affects warnings. Earlier reviews were saved selectively.")
        lines.append(f'Current private review ({applicable["date"]}) — {applicable["verdict"]}. {applicable["reason"]}')
        lines.append(f"Earlier reviews, newest first — page {page} of {max(1, (len(earlier) + 4) // 5)}")
        lines.extend(f'{r["date"]} — {r["verdict"]}. {r["reason"]}' for r in shown)
        if not shown:
            lines.append("No earlier reviews on this page.")
        if len(earlier) < len(retained):
            lines.append("Reviews for other conditions or source versions are hidden.")
        return dict(saved=False, changes=[], current=visible(applicable), history=shown, review_text="\n".join(lines),
                    total=len(earlier), page=page, omitted=len(earlier) - len(shown))
    if human:
        verdict = "supports" if match["supports"] else "opposes" if match["opposes"] else "insufficient"
        judgment = dict(binding=review_binding(target, check), verdict=verdict, reason=match["reason"].strip(), date=str(today))
        lines = ["Nothing saved.", *lines[:2]]
        if target.get("constraints"):
            lines.append("Conditions — " + target["constraints"])
        if applicable:
            lines.append(f'Previous private review — {previous["verdict"]}. {previous["reason"]}')
        elif previous:
            lines.append("The previous review no longer matches this claim.")
        lines.append(f'Your private review — {verdict}. {judgment["reason"]}')
    elif previous:
        lines.append("The previous private review will no longer apply.")
        if retained and not replacing:
            lines.append("This repair also removes all retained earlier reviews.")
    lines.extend(f"Linked decision — {decision}" for decision in decisions)
    if replacing:
        lines.insert(0, "Nothing saved.")
        sources = {path: check["sha256"]}
        previous_digest = check["sha256"]
        if switching:
            status, previous_digest = source_version(root, original)
            if status not in ("present", "missing"):
                return decline("The previous original could not be checked safely. Review it locally first.")
            sources[original] = previous_digest
            lines.append("Changing sources creates a private replacement. Any earlier review stays with the old claim.")
            if status == "missing":
                lines.append("The previous original is missing. Its recorded quotation cannot be verified.")
            elif previous_digest == check["sha256"]:
                lines.append("Both files have identical contents. This is not independent corroboration.")
        if target["id"] not in pins:
            lines.append("The previous source version is unknown.")
        elif previous_digest and pins[target["id"]] != previous_digest:
            lines.append("The original changed since the earlier claim was approved.")
        lines.extend([f"Proposed claim — {new}", "Check whether the quotation supports the proposed claim.",
                      "Linked decisions keep the old reference and need separate review."])
        return checked_revision(state, text, target, new, sources, lines,
                                evidence=proposed["evidence"], quote=quote)
    row = dict(key="1", kind="claim", citation_id=target["id"], text=target["text"],
               evidence=proposed["evidence"], quote=quote, sha256=check["sha256"])
    if human:
        row["judgment"] = judgment
        if keep:
            row["keep_previous"] = True
            lines.append("Approval will retain the previous verdict and reason in private local history.")
        elif previous:
            lines.append("Approval replaces the previous verdict and reason. Any earlier retained reviews stay saved.")
        lines.append("Save this as your latest private review? The claim and decisions stay unchanged.")
    else:
        lines.append("Check that the passage supports the claim. Save this citation for the existing readers?")
    return citation_packet(state, text, row, lines)


def quotation_report(root, items, report, pins, reviews, today):
    """Explain local quotation issues and affected choices without invoking a model."""
    passages = list(check_passages(root, items, source_records(root, report), pins))
    pending = {row["id"]: row for row in passages if row["status"] != "exact"}
    by_id = {r["id"]: r for r in items}
    for row in passages:
        key = row["id"]
        review = reviews.get(key)
        if key in pending or not review or review["date"] > str(today):
            continue
        if not current_review(reviews, by_id[key], row):
            pending[key] = dict(row, status="stale", reason="The claim or original changed after review. Check both again.")
        elif review["verdict"] != "supports":
            reason = ("The saved judgment found the evidence insufficient." if review["verdict"] == "insufficient"
                      else "The saved judgment found that the quotation opposes the claim.")
            pending[key] = dict(row, status="disputed", reason=reason)
    claims = {r["id"]: r["text"] for r in items if r["kind"] == "claim"}
    decisions = {r["id"]: r["text"] for r in items if r["kind"] == "decision"}
    issues = []
    lines = []
    for alert in source_impact({}, items, passage_issues=pending):
        if "passage_status" not in alert:
            continue
        row = pending[alert["direct"][0]]
        affected = decisions.keys() & set(alert["affected"])
        reason = row.get("reason") or passage_reason(row)
        issues.append(dict(row, reason=reason, affected_decisions=sorted(affected)))
        location = row["path"] + ("#" + row["locator"] if row["locator"] else "")
        lines.append(f'{claims[row["id"]]} — {location or "No source"}')
        lines.append(reason)
        for key in sorted(affected):
            lines.append(f"Affected decision — {decisions[key]}")
    total = len(passages)
    summary = (f"Quotations needing review — {len(issues)} of {total} checked." if total
               else "No active claims with quotations were available to check.")
    if any(r.get("match_status", r["status"]) in ("ambiguous", "incomplete", "mismatch") for r in issues):
        lines.append('After reading the original, say “For the claim” followed by the exact claim in quotes '
                     'and the lines to cite. Include the complete quotation if it needs to change.')
    lines.append("A unique match alone cannot establish that the source supports a claim.")
    return dict(saved=False, checked=total, issues=issues, quotation_summary="\n".join([summary, *lines]))


def connections(pages):
    index = defaultdict(list)
    links = graph_links(pages)
    for name, page in pages.items():
        for term in page["terms"]:
            if len(term) > 3:
                index[term].append(name)
    overlap = Counter()
    for names in index.values():
        if len(names) <= 50:
            overlap.update(combinations(names, 2))
    results = []
    for a, b in sorted(overlap, key=lambda pair: (-overlap[pair], pair)):
        if b not in links[a] and a not in links[b]:
            same = pages[a]["body"].strip() == pages[b]["body"].strip()
            results.append(dict(left=a, right=b, suggestion="consolidate" if same else "compare",
                                shared=sorted(pages[a]["terms"] & pages[b]["terms"])[:10]))
            if len(results) >= 20:
                break
    return results


def activity(records):
    """Count recorded work only. No background analytics or remote telemetry."""
    attempts = [a for r in records for a in r.get("attempts", [])]
    recorded = Counter(r["kind"] for r in records)
    return dict(by_kind=recorded, by_state=Counter(r["state"] for r in records),
                corrections=sum("supersedes" in r for r in records),
                reviewed_decisions=sum(r["kind"] == "decision" and "outcome" in r for r in records),
                recall_attempts=len(attempts), successful_recalls=sum(a["success"] for a in attempts))
