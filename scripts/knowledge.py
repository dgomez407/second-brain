"""Read-only graph checks and a source registry derived from the operations ledger."""
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import re
import unicodedata

from wiki_references import KEBAB_MD_RE, page_targets, prose

INGEST = re.compile(r"\|\s*INGEST\s*\|\s*\[\[(raw/[^\]]+)\]\]\s*\(sha256:\s*([0-9a-f]{64}|[0-9a-f]{12})\)", re.I)


def files(root, area):
    """Walk a data directory without following symlinks or Windows junctions."""
    directory = root / area
    if directory.is_symlink() or directory.is_junction():
        raise ValueError(f"Linked directory: {area}")
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Linked path: {path}")
        if path.is_dir():
            yield from files(root, path.relative_to(root))
        elif path.is_file():
            yield path
        else:
            raise ValueError(f"Unsupported path: {path}")


def registry(root, report, cache=None, *, only=None):
    """When checking specific citations, avoid opening unrelated originals."""
    recorded = {}
    for line in prose((root / "wiki/log.md").read_text(encoding="utf-8")):
        if re.search(r"\|\s*INGEST\s*\|", line, re.I):
            match = INGEST.search(line)
            if match:
                if only is None or match[1] in only:
                    recorded[match[1]] = match[2].lower()
            else:
                report.check("Invalid INGEST entry", False, "Expected raw path and SHA-256", "wiki/log.md")
    current = {}
    groups = defaultdict(list)
    for path in files(root, "raw"):
        if path.name == ".gitkeep":
            continue
        name = path.relative_to(root).as_posix()
        if only is not None and name not in only:
            continue
        if cache is None:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            digest = cache.digest(name, path)
        current[name] = digest
        groups[digest].append(name)

    rows = []
    for name in sorted(recorded.keys() | current.keys()):
        digest, old = current.get(name), recorded.get(name)
        if digest is None:
            status = "missing"
        elif old is None:
            status = "pending"
        elif digest.startswith(old):
            status = "ingested"
        else:
            status = "changed"
        rows.append(dict(path=name, status=status, sha256=digest, recorded=old))
    completed = {r["sha256"]: r["path"] for r in rows if r["status"] == "ingested"}
    for row in rows:
        group = groups.get(row["sha256"], [])
        if len(group) > 1:
            primary = completed.get(row["sha256"], group[0])
            if primary != row["path"]:
                row["duplicate_of"] = primary
    return rows


def source_counts(rows):
    counts = Counter(ingested=0, missing=0, pending=0, changed=0)
    counts.update(row["status"] for row in rows)
    counts["duplicates"] = sum("duplicate_of" in row for row in rows)
    counts["discovered"] = len(rows) - counts["missing"]
    return counts


def sources(root, report, action, cached=False):
    cache = None
    if cached:
        from filesystem import workspace
        from source_cache import SourceCache

        if action not in ("status", "pending"):
            raise ValueError("Cached scans support only status and pending")
        cache = SourceCache(workspace(root))
    rows = registry(root, report, cache)
    if cache:
        scan = cache.finish()
        report.data["scan"] = scan
        report.info(f"Metadata cache: {scan}")
    counts = source_counts(rows)
    selected = rows
    if action == "pending":
        selected = [r for r in rows if r["status"] == "changed"
                    or (r["status"] == "pending" and "duplicate_of" not in r)]
    elif action == "impact":
        selected = source_impact(root, rows, report)
        counts["affected_pages"] = len({page for row in selected for page in row["affected_pages"]})
    for row in selected:
        path = row["path"]
        suffix = f" (duplicate of {row['duplicate_of']})" if "duplicate_of" in row else ""
        report.info(f"{row['status']:10} {path}{suffix}")
        if action == "impact":
            for page in row["affected_pages"]:
                report.info(f"  - {page}")
            if not row["affected_pages"]:
                report.info("  Citation scan incomplete" if report.findings else "  No direct wiki citations")
        if action == "verify" and row["status"] in {"missing", "changed"}:
            report.check("Recorded source", False, f"{row['status']}: {path}", path,
                         "Review the original and re-ingest only after checking the change.")
    report.info("  ".join(f"{key}={value}" for key, value in counts.items()))
    if not report.findings:
        report.check("Source ledger" if action != "verify" else "Source integrity", True)
    report.finish(action=action, sources=selected, counts=counts)


def source_spellings(known):
    spellings = defaultdict(set)
    for path in known:
        if path.startswith(("raw/", "inbox/")):
            spellings[unicodedata.normalize("NFC", path)].add(path)
    return spellings


def resolve_path(key, known, spellings):
    for path in (key, key + ".md"):
        if path in known:
            return path
    if key.startswith(("raw/", "inbox/")):
        matches = spellings.get(unicodedata.normalize("NFC", key), set())
        if len(matches) > 1:
            raise ValueError("Ambiguous source")
        return next(iter(matches), None)
    return None


def source_impact(root, rows, report):
    selected = [row for row in rows if row["status"] in {"changed", "missing"}]
    if not selected:
        if not report.findings:
            report.info("No changed or missing recorded sources.")
        return []
    # Keep missing paths addressable and resolve against the entire inventory.
    known = {row["path"] for row in rows}
    spellings = source_spellings(known)
    citations = defaultdict(set)
    for page in files(root, "wiki"):
        name = page.relative_to(root).as_posix()
        if page.suffix.lower() != ".md":
            continue
        if name.casefold() == "wiki/log.md" and page.samefile(root / "wiki/log.md"):
            continue

        def issue(label, detail):
            report.check(label, False, f"{name}: {detail}", name)

        for ref, key in page_targets(name, page.read_text(encoding="utf-8"), issue):
            if key.startswith("raw/"):
                try:
                    target = resolve_path(key, known, spellings)
                except ValueError as error:
                    issue(str(error), ref)
                    continue
                if target:
                    citations[target].add(name)
    return [dict(row, affected_pages=sorted(citations[row["path"]])) for row in selected]


def inspect_sources(root, report):
    rows = registry(root, report)
    for row in rows:
        if row["status"] in {"missing", "changed"}:
            report.check("Source integrity", False, f"{row['status']}: {row['path']}", row["path"])
    return rows


def inspect_graph(root, rows, report, provenance):
    pages = {}
    lookup = defaultdict(set)
    ids = defaultdict(list)
    edges = defaultdict(set)
    known = {row["path"] for row in rows if row["status"] != "missing"}
    for area in ("wiki", "inbox"):
        for path in files(root, area):
            if path.name == ".gitkeep":
                continue
            name = path.relative_to(root).as_posix()
            known.add(name)
            if path.suffix.lower() == ".md":
                pages[name] = path.read_text(encoding="utf-8")
                lookup[path.stem].add(name)
    for path in root.glob("*.md"):
        if path.is_file() and not path.is_symlink():
            known.add(path.name)
    spellings = source_spellings(known)
    index = "wiki/index.md"
    if index not in pages:
        report.check("Master index", False, "Missing wiki/index.md", index)

    for name, text in pages.items():
        def issue(label, detail):
            destination = provenance if label in {"Missing provenance", "Source reference", "Ambiguous source"} else report
            destination.check(label, False, f"{name}: {detail}", name)

        if not KEBAB_MD_RE.fullmatch(Path(name).name):
            issue("Filename", "expected lowercase-hyphens.md")
        header = text.split("\n---", 1)[0] if text.startswith("---\n") else ""
        identifier = re.search(r"^id:[ \t]*(.+)$", header, re.M)
        if identifier:
            ids[identifier[1].strip().strip("'\"")].append(name)
        for ref, key in page_targets(name, text, issue):
            if not key and ref.startswith("#"):
                continue
            try:
                target = resolve_path(key, known, spellings)
            except ValueError as error:
                issue(str(error), ref)
                continue
            if not target and "/" not in key:
                matches = lookup[key.removesuffix(".md")]
                if len(matches) == 1:
                    target = next(iter(matches))
                elif matches:
                    issue("Ambiguous wikilink", ref)
                    continue
            if not target:
                if key.startswith(("raw/", "inbox/")):
                    provenance.check("Broken reference", False, f"{name}: {ref}", name)
                else:
                    issue("Broken reference", ref)
            elif target != name:
                edges[name].add(target)
        if name.startswith(("wiki/notes/", "wiki/people/", "wiki/projects/")):
            if not re.search(r"""^type:\s*['"]?decision['"]?\s*$""", header, re.M):
                if not any(p.startswith(("raw/", "inbox/")) for p in edges[name]):
                    issue("Missing provenance", "cite a raw source or inbox capture")

    for identifier, names in ids.items():
        if len(names) > 1:
            report.check("Duplicate ID", False, f"{identifier}: {', '.join(names)}", names[0])
    incoming = {p for targets in edges.values() for p in targets}
    for name in pages:
        if name.startswith("wiki/") and name != index:
            if name not in edges[index]:
                report.check("Missing index entry", False, name, name)
            if name not in incoming:
                report.check("Orphan page", False, name, name)
    return len(pages)


def lint(root, report):
    rows = inspect_sources(root, report)
    pages = inspect_graph(root, rows, report, report)
    report.info(f"Scanned {pages} pages and {len(rows)} source paths. Findings: {len(report.findings)}")
    if not report.findings:
        report.check("Knowledge graph", True)
    report.finish(pages=pages, sources=len(rows))
