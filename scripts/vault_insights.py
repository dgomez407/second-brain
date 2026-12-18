"""Read one vault snapshot for deterministic review and local exploration."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import re

from knowledge import INGEST, files, registry, resolve_path, source_spellings
from wiki_references import page_targets, prose, read_frontmatter

ADMIN = {"wiki/index.md", "wiki/log.md", "wiki/decisions.md"}


class Inventory:
    def __init__(self, root, report):
        self.sources = registry(root, report)
        self.states = {s["path"]: s["status"] for s in self.sources}
        self.text, self.notes, self.meta = {}, {}, {}
        known = set(self.states)
        stems = defaultdict(list)
        for area in ("wiki", "inbox"):
            for file in files(root, area):
                if file.name == ".gitkeep":
                    continue
                name = file.relative_to(root).as_posix()
                known.add(name)
                if file.suffix.lower() != ".md":
                    continue
                stems[file.stem].append(name)
                text = self.text[name] = file.read_text(encoding="utf-8")
                try:
                    values, _, _ = read_frontmatter(text)
                except ValueError:
                    values = {}
                if "tags" in values and values["tags"] is None:
                    header = text.split("\n---", 1)[0]
                    tags = re.search(r"(?m)^tags:[^\n]*((?:\n[ \t]*-[ \t]+[^\n]*)+)", header)
                    if tags:
                        values["tags"] = ", ".join(t.strip()[2:] for t in tags[1].splitlines() if t.strip())
                self.meta[name] = {k: (v or "").strip("'\"") for k, v in values.items()}
                if name.startswith("wiki/") and name not in ADMIN:
                    self.notes[name] = text.partition("\n---\n")[2] or ("" if values else text)

        spellings = source_spellings(known)
        self.links = defaultdict(set)
        self.incoming = Counter()
        self.nodes = known - {"wiki/log.md"}
        for name, text in self.text.items():
            if name == "wiki/log.md":
                continue

            def issue(label, detail):
                report.check(label, False, detail, name)

            for ref, key in page_targets(name, text, issue):
                target = resolve_path(key, known, spellings)
                if not target and "/" not in key:
                    hits = stems[key.removesuffix(".md")]
                    if len(hits) == 1:
                        target = hits[0]
                if not target and key.startswith(("raw/", "inbox/")):
                    target = key
                    self.states[target] = "missing"
                    self.nodes.add(target)
                if target in self.nodes and name != target:
                    self.links[name].add(target)
            if name.startswith("wiki/") and name != "wiki/index.md":
                self.incoming.update(self.links[name])

    def problems(self, name):
        return sorted({self.states[t] for t in self.links[name]
                       if self.states.get(t) in ("changed", "missing")})

    def graph(self):
        edges = sorted([a, b] for a, targets in self.links.items() for b in targets)
        connected = {n for pair in edges for n in pair}
        nodes = []
        for name in sorted(self.nodes):
            meta = self.meta.get(name, {})
            tags = [t.strip(" '\"") for t in meta.get("tags", "").strip("[]").split(",")]
            group = "projects" if name.startswith("wiki/projects/") else tags[0] or name.split("/")[0]
            nodes.append(dict(path=name, title=meta.get("title", Path(name).stem), group=group,
                              tags=list(filter(None, tags)), incoming=self.incoming[name],
                              orphan=name in self.notes and not self.incoming[name],
                              isolated=name not in connected, state=self.states.get(name, ""),
                              affected=self.problems(name)))
        return dict(nodes=nodes, edges=edges)

    def freshness(self, today, days=90, evergreen_days=365):
        queue = []
        for name in self.notes:
            meta = self.meta[name]
            default = evergreen_days if meta.get("evergreen", "").lower() == "true" else days
            interval = int(meta.get("review_days", default))
            if interval < 1:
                raise ValueError(f"Invalid review_days in {name}")
            last = meta.get("last_reviewed")
            due = date.fromisoformat(last) + timedelta(days=interval) if last else None
            reasons = self.problems(name)
            priority = 1 if reasons else 2 if due else 3
            if due is None:
                reasons.append("never-reviewed")
            elif due <= today:
                reasons.append("overdue")
            if reasons:
                queue.append(dict(path=name, priority=priority, reasons=reasons,
                                  last_reviewed=last, due=str(due) if due else None, interval=interval))
        return sorted(queue, key=lambda row: (row["priority"], row["due"] or "", row["path"]))

    def review(self, today, conflicts, queue):
        start = str(today - timedelta(days=6))

        def recent(day):
            return start <= day <= str(today)

        def pages(field):
            return sorted(n for n in self.notes if recent(self.meta[n].get(field, "")))

        ingested, captures, first_seen = set(), set(), {}
        for line in prose(self.text["wiki/log.md"]):
            stamp = re.match(r"^- (\d{4}-\d\d-\d\d)", line)
            if stamp and (entry := INGEST.search(line)):
                first_seen[entry[1]] = min(first_seen.get(entry[1], stamp[1]), stamp[1])
            if stamp and recent(stamp[1]):
                if match := INGEST.search(line):
                    ingested.add(match[1])
                if match := re.search(r"\| CAPTURE \| \[\[(inbox/[^\]]+)\]\]", line):
                    captures.add(match[1])
        decisions = []
        ledger = "\n".join(prose(self.text.get("wiki/decisions.md", "")))
        for block in re.split(r"(?m)^## ", ledger)[1:]:
            stamp = re.search(r"(?im)^[- *]*Date[:* ]+(\d{4}-\d\d-\d\d)", block)
            if stamp and recent(stamp[1]):
                decisions.append(block.splitlines()[0])
        unprocessed = sorted(n for n in self.text if n.startswith("inbox/") and not self.incoming[n])
        pending = sorted(s["path"] for s in self.sources if s["status"] == "pending")
        unresolved = [c for c in conflicts if c["state"] in ("detected", "under-review")]
        source_changes = sorted(s["path"] for s in self.sources if s["status"] in {"missing", "changed"})
        actions = [f"{verb} ({len(items)})" for verb, items in (
            ("Verify source changes", source_changes),
            ("Review conflicting claims", unresolved), ("Process inbox captures", unprocessed),
            ("Inspect pending sources", pending), ("Review notes", queue)) if items]
        new_sources = sorted(path for path, day in first_seen.items() if recent(day))
        return dict(new_sources=new_sources, start=start, end=str(today), ingested=sorted(ingested), captures=sorted(captures),
                    created=pages("created"), updated=pages("updated"), decisions=decisions,
                    source_changes=source_changes, pending=pending, unprocessed=unprocessed, unresolved=unresolved, queue=queue,
                    actions=actions)
