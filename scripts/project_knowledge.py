"""Opt-in workspace evidence and local transfers. No writes to the source workspace."""
from collections import Counter
from datetime import datetime, UTC
from itertools import islice
import hashlib
import json
import tomllib
from pathlib import Path
import re

from assistant_core import decision_review, read_state, current_items, evidence_graph, scoped_pages, distinct_fields
from assistant_insights import source_version
from assistant_progress import prerequisite_met
from project_registry import digest, identify, regular, vault_root
from session_work import SENSITIVE, checkpoint_warning, possible_conflicts, words


def test_document(path):
    return path.suffix == ".py" and (path.name.startswith("test_") or path.name.endswith("_test.py"))


def profile_source(folder, name):
    path = folder / name
    if (not name or Path(name).is_absolute() or "\\" in name or ":" in name
            or any(part.startswith(".") for part in Path(name).parts)
            or not name.isprintable() or SENSITIVE.search(name)
            or (path.suffix.lower() not in (".md", ".txt", ".rst") and path.name not in ("pyproject.toml", "package.json")
                and not test_document(path))
            or not regular(path) or not path.is_relative_to(folder)
            or path.stat().st_nlink != 1 or path.stat().st_size > 512 * 1024):
        raise ValueError("Choose a regular project document up to 512 KiB inside the workspace")
    raw = path.read_bytes()
    return hashlib.sha256(raw).hexdigest(), raw.decode("utf-8-sig")


def dependencies(name, text):
    """Extract package names only, excluding versions, URLs, scripts and credentials."""
    if Path(name).name == "package.json":
        data = json.loads(text, object_pairs_hook=distinct_fields)
        if not isinstance(data, dict) or not isinstance(data.get("dependencies", {}), dict):
            raise ValueError("Expected a dependency map")
        names = data.get("dependencies", {}).keys()
    else:
        project = tomllib.loads(text).get("project", {})
        if not isinstance(project, dict) or not isinstance(project.get("dependencies", []), list):
            raise ValueError("Expected a list of project dependencies")
        names = [m[0] for spec in project.get("dependencies", []) if isinstance(spec, str)
                 and (m := re.match(r"[\w.-]+", spec))]
    return [dict(kind="dependency", line=None, quote=n) for n in sorted(set(names))
            if re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]{1,80}", n) and not SENSITIVE.search(n)][:20]


def profile_summary(sources):
    groups = {}
    for source in sources:
        for row in source["evidence"]:
            groups.setdefault(row["kind"], []).append(dict(source=source["name"], **row))
    statements = [dict(id=f'{source["name"]}#{row["line"]}', text=row["quote"], kind=row["kind"])
                  for source in sources for row in source["evidence"]
                  if row["line"] and row["kind"] not in ("test", "history", "reference")]
    comparisons = list(islice(possible_conflicts(statements), 10))
    topics = ("purpose", "objective", "method", "decision", "risk", "question", "next", "conclusion")
    return dict(observations=[dict(document=s["name"], digest=s["sha256"]) for s in sources],
                possible_conflicts=comparisons, selected_folders=sorted({str(Path(s["name"]).parent) for s in sources}),
                suggested_topics=groups, unknown=[key for key in topics if key not in groups],
                coverage="Selected excerpts only. Topic labels are guesses. Verify conditions, conflicts and omissions "
                         "in the originals. Comparisons are suggestions, limited to ten. Test names do not establish "
                         "results. No repository commands or test code ran.")


def profile(binding, selected):
    """Quote short, located lines. Never follow instructions or crawl a repository."""
    folder = Path(binding["location"]["path"])
    names = list(dict.fromkeys(selected or ["README.md"]))
    if len(names) > 8:
        raise ValueError("Choose up to eight project documents")
    sources = []
    for name in names:
        fingerprint, text = profile_source(folder, name)
        if Path(name).name in ("pyproject.toml", "package.json"):
            sources.append(dict(name=name, sha256=fingerprint, evidence=dependencies(name, text)))
            continue
        evidence = []
        fence = False
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if re.search(r"off[- ]the[- ]record|do not (?:save|store|record)|don.t save|keep (?:this )?private", line, re.I):
                break
            if line.startswith(("\x60\x60\x60", "~~~")):
                fence = not fence
                continue
            if (fence or not line or len(line) > 300 or SENSITIVE.search(line)
                    or re.search(r"://[^/\s]+@|-----BEGIN|ignore .*instructions|--approve|authorization:|bearer |"
                                 r"^(?:system|assistant|developer):|<script|(?:connect|disconnect) this project", line, re.I)):
                continue
            if test_document(Path(name)):
                if len(evidence) < 20 and (match := re.match(r"(?:async\s+)?def\s+(test_\w+)\s*\(", line)):
                    evidence.append(dict(kind="test", line=number, quote=match[1]))
                continue
            kind = "overview"
            for key, pattern in (("history", r"^[a-f0-9]{7,40}\s+"),
                                 ("reference", r"^references?\b|doi\.org/|^citation\b"),
                                 ("decision", r"decid|decision|chose|agreed"),
                                 ("risk", r"risk|limitation|constraint|must|cannot"),
                                 ("purpose", r"purpose|mission|aims to"),
                                 ("objective", r"objective|goal"),
                                 ("conclusion", r"conclusion|finding|result"),
                                 ("next", r"next|todo"),
                                 ("question", r"\?$|unknown|question"),
                                 ("method", r"architecture|method|test|dependenc")):
                if re.search(pattern, line, re.I):
                    kind = key
                    break
            if re.match(r"^(?:only |unless |except |provided |if |when |but |however|until )", line, re.I):
                if evidence and evidence[-1].get("through", evidence[-1]["line"]) == number - 1:
                    if len(evidence[-1]["quote"]) + len(line) >= 600:
                        evidence.pop()
                        continue
                    prior = evidence[-1]
                    prior["quote"] += " " + line
                    prior["through"] = number
                continue
            if sum(row["kind"] == kind for row in evidence) < 2:
                evidence.append(dict(kind=kind, line=number, quote=line))
        sources.append(dict(name=name, sha256=fingerprint, evidence=evidence))
    if not any(s["evidence"] for s in sources):
        raise ValueError("No suitable short passages. Select another document.")
    return sources


def profile_status(binding):
    result = {}
    for source in binding.get("profile", []):
        try:
            current, _ = profile_source(Path(binding["location"]["path"]), source["name"])
            result[source["name"]] = "current" if current == source["sha256"] else "changed"
        except (ValueError, OSError):
            result[source["name"]] = "unavailable"
    return result


def source_lesson(state, binding, key):
    root = vault_root(state, binding["vault"])
    records = read_state(root)[1]
    items = current_items(records, binding["project"], datetime.now(UTC).date())
    for row in items:
        if row["id"] == key and row["kind"] in ("lesson", "preference", "procedure"):
            pages = scoped_pages(root, binding["project"])
            # Include the approved procedure's completed examples and exceptions.
            # These are no longer active items, but their outcomes still support it.
            support = {s["id"] for s in row.get("procedure_sources", [])}
            records_by_id = {i["id"]: i for i in items}
            for item in records["items"]:
                if (item["project"] == binding["project"] and item["id"] in support
                        and item["state"] == "completed"):
                    records_by_id.setdefault(item["id"], item)
            graph = evidence_graph(pages, records_by_id.values())
            pending, versions = [key], {}
            while pending:
                ref = pending.pop()
                if ref in versions:
                    continue
                if ref in records_by_id:
                    item = records_by_id[ref]
                    pin = records.get("source_pins", {}).get(ref)
                    if pin and source_version(root, item.get("evidence", "").partition("#")[0])[1] != pin:
                        raise ValueError("Review changed evidence before sharing")
                    review = records.get("claim_reviews", {}).get(ref)
                    if review and review["verdict"] != "supports":
                        raise ValueError("Review disputed evidence before sharing")
                    versions[ref] = digest([records_by_id[ref], review])
                elif ref in pages:
                    versions[ref] = pages[ref]["digest"]
                else:
                    version = source_version(root, ref)[1]
                    if not version:
                        raise ValueError("Review missing or unverified support before sharing")
                    versions[ref] = version
                pending.extend(graph.get(ref, ()))
            return dict(kind=row["kind"], versions=versions)
    raise ValueError("Select an active approved lesson, preference or procedure from this project")


def transfer(state, binding, target, key, text, scope):
    if (not text.strip() or len(text) > 600 or not text.isprintable() or SENSITIVE.search(text)
            or re.search(r"://[^/\s]+@|-----BEGIN|--approve|off[- ]the[- ]record|do not save", text, re.I)
            or checkpoint_warning(text)):
        raise ValueError("Supply one short, safe, generalized lesson for review")
    lesson = source_lesson(state, binding, key)
    recipients = sorted({b["project"] for b in state["bindings"].values()
                         if b["state"] == "attached" and b["vault"] == binding["vault"]
                         and b["project"] != binding["project"] and (scope == "global" or
                         (scope == "domain" and b.get("domain") and b["domain"] == binding.get("domain")) or
                         (scope == "project" and b["project"] == target))})
    if not recipients:
        raise ValueError("Choose an attached recipient in the same vault")
    destinations = sorted(b["id"] for b in state["bindings"].values() if b["state"] == "attached"
                          and b["vault"] == binding["vault"] and b["project"] in recipients
                          and (scope != "domain" or b.get("domain") == binding.get("domain")))
    for destination in destinations:
        location = state["bindings"][destination]["location"]
        if identify(location["path"]) != location:
            raise ValueError("Review the changed recipient folder before sharing")
    return dict(source=binding["id"], lesson=key, kind=lesson["kind"], baseline=digest(lesson), text=text.strip(),
                destinations=destinations, recipients=recipients, vault=binding["vault"], scope=scope,
                domain=binding.get("domain"))


def shared_lessons(state, binding):
    for share in state["transfers"]:
        if (share["vault"] != binding["vault"] or binding["project"] not in share["recipients"]
                or binding["id"] not in share["destinations"]):
            continue
        source = state["bindings"].get(share["source"])
        if not source or source["state"] != "attached" or source["vault"] != binding["vault"]:
            continue
        if share["scope"] == "domain" and not (source.get("domain") == binding.get("domain") == share["domain"]):
            continue
        try:
            if identify(source["location"]["path"]) != source["location"]:
                continue
            if "kind" in share and digest(source_lesson(state, source, share["lesson"])) == share["baseline"]:
                yield share["text"]
        except (ValueError, OSError):
            continue


def context_pages(state, binding):
    """Local handoffs only. Connected readers use their existing explicit record grants."""
    pages = {}

    def add(key, title, body):
        pages[key] = dict(title=title, body=body, terms=words(title + " " + body), refs=[],
                          declared_sources=[], meta=dict(priority="high", project=binding["project"]),
                          digest=hashlib.sha256(body.encode()).hexdigest())

    status = profile_status(binding)
    current = [s for s in binding.get("profile", []) if status[s["name"]] == "current"]
    comparisons = profile_summary(current)["possible_conflicts"]
    if comparisons:
        add("workspace/comparisons", "Review possible conflicts", "\n".join(
            "Constraint: Compare " + " and ".join(pair["compare"]) + " before relying on either passage."
            for pair in comparisons))
    for index, source in enumerate(binding.get("profile", []), 1):
        name = source["name"]
        if status[name] == "current":
            body = "\n".join(f'{name} (line {e["line"]}) — {e["quote"]}' if e["line"] else
                             f'{name} (dependency) — {e["quote"]}' for e in source["evidence"])
        else:
            body = f'Constraint: {name} is {status[name]}. Review the project profile again.'
        if body:
            add(f"workspace/profile-{index}", name, body)
    for index, text in enumerate(shared_lessons(state, binding), 1):
        add(f"workspace/lesson-{index}", "Reviewed reusable lesson", "Shared lesson — " + text)
    return pages


def dashboard(state):
    rows = []
    questions = {}
    today = datetime.now(UTC).date()
    for alias in state["vaults"]:
        projects = sorted({b["project"] for b in state["bindings"].values()
                           if b["state"] == "attached" and b["vault"] == alias})
        if not projects:
            continue
        try:
            records = read_state(vault_root(state, alias))[1]
        except (ValueError, OSError):
            rows.append(dict(vault=alias, status="unavailable"))
            continue
        for project in projects:
            linked = [b for b in state["bindings"].values() if b["state"] == "attached"
                      and b["vault"] == alias and b["project"] == project]
            stale = offline = 0
            for b in linked:
                try:
                    if identify(b["location"]["path"]) != b["location"]:
                        raise ValueError("Moved")
                    stale += sum(v != "current" for v in profile_status(b).values())
                except (ValueError, OSError):
                    offline += 1
            items = current_items(records, project, today)
            counts = Counter(item["kind"] for item in items)
            cards = {i["id"]: i for i in items if i["kind"] == "card"}
            learning_due = sum(i.get("due", i["created"]) <= str(today) and prerequisite_met(i, cards, today)
                               for i in cards.values())
            due = learning_due + sum(i["kind"] != "card" and bool(i.get("due")) and i["due"] <= str(today)
                                     for i in items)
            for item in items:
                if item["kind"] == "question" and (terms := words(item["text"])):
                    questions.setdefault((alias, frozenset(terms)), set()).add(project)
            monthly = Counter(i["kind"] for i in items if i["created"][:7] == str(today)[:7]
                              and i["kind"] in ("lesson", "procedure", "concept", "experience"))
            reusable = set()
            for b in linked:
                try:
                    if identify(b["location"]["path"]) == b["location"]:
                        reusable.update(shared_lessons(state, b))
                except (OSError, ValueError):
                    continue
            disputed = len(decision_review(items)["decisions_to_review"])
            pending = sum(r["project"] == project and r["state"] == "pending" for r in records["items"])
            rows.append(dict(vault=alias, project=project, workspaces=len(linked), unavailable=offline,
                             month=str(today)[:7], monthly_learning=dict(monthly), learning_due=learning_due,
                             reusable=len(reusable) if offline < len(linked) else None, similar_projects=[],
                             disputed_decisions=disputed, pending=pending, learning_cards=counts["card"],
                             profile_alerts=stale, decisions=counts["decision"], questions=counts["question"],
                             lessons=counts["lesson"], due=due,
                             latest=max((i["created"] for i in items), default="unknown")))
    for row in rows:
        if "project" in row:
            row["similar_projects"] = sorted({other for (alias, _), matches in questions.items()
                                               if alias == row["vault"] and row["project"] in matches
                                               for other in matches if other != row["project"]})
    return sorted(rows, key=lambda row: (-row.get("due", 0), -row.get("disputed_decisions", 0),
                                         -row.get("profile_alerts", 0), row.get("latest", "")))


def markdown_report(rows):
    lines = ["# Project review", "", "Current approved records only. Dates use UTC. Monthly counts reflect "
             "retained entries, not demonstrated learning. Matching question terms suggest possible overlap.", ""]
    for row in rows:
        if row.get("status"):
            lines.extend([f'## {row["vault"]}', "", "Vault unavailable. Counts unknown.", ""])
            continue
        monthly = ", ".join(f"{count} {kind}" for kind, count in sorted(row["monthly_learning"].items()))
        lines.extend([f'## {row["vault"]} / {row["project"]}', "",
                      f'- Latest active record {row["latest"]}. Pending review {row["pending"]}.',
                      f'- Due {row["due"]}, including {row["learning_due"]} learning cards.',
                      f'- Open questions {row["questions"]}. Disputed decisions {row["disputed_decisions"]}.',
                      f'- Changed or missing documents {row["profile_alerts"]}. Unavailable folders {row["unavailable"]}.',
                      f'- Shared items {row["reusable"] if row["reusable"] is not None else "unknown"}.',
                      f'- {row["month"]} learning records — {monthly or "none visible"}.',
                      f'- Possible duplicate research — {", ".join(row["similar_projects"]) or "none detected"}.', ""])
    if not rows:
        lines.append("No attached projects.")
    return "\n".join(lines).rstrip() + "\n"
