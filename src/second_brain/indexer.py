"""Rebuildable SQLite FTS5 (BM25) + 1-hop [[wikilink]] graph indexer backed by `db.open_vault_db`."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Literal

from second_brain.db import decode_json_str_tuple, open_vault_db, vault_db_path
from second_brain.frontmatter import AdrAnchor, ParsedNote, extract_adr_anchors, extract_adr_headings, parse_markdown
from second_brain.git_context import match_repo_paths
from second_brain.paths import (
    PathContainmentError,
    assert_vault_dir_safe,
    is_symlink_or_junction,
    resolve_contained_vault_file,
)

__all__ = [
    "IndexSummary",
    "NeighborDirection",
    "NeighborLink",
    "PathAnchoredDoc",
    "PathContextMatch",
    "SearchHit",
    "SyncStats",
    "VaultIndex",
]

NeighborDirection = Literal["outgoing", "incoming"]

_TOKEN_RE = re.compile(r"\w+")


@dataclass(frozen=True, slots=True)
class SyncStats:
    scanned: int
    added: int
    updated: int
    removed: int


@dataclass(frozen=True, slots=True)
class NeighborLink:
    rel_path: str
    title: str
    direction: NeighborDirection

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.rel_path,
            "title": self.title,
            "direction": self.direction,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchHit:
    rel_path: str
    title: str
    kind: str
    score: float
    snippet: str
    tags: tuple[str, ...]
    paths: tuple[str, ...]
    sources: tuple[str, ...]
    neighbors: tuple[NeighborLink, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.rel_path,
            "title": self.title,
            "kind": self.kind,
            "score": self.score,
            "snippet": self.snippet,
            "tags": list(self.tags),
            "paths": list(self.paths),
            "sources": list(self.sources),
            "neighbors": [n.to_dict() for n in self.neighbors],
        }


@dataclass(frozen=True, slots=True)
class PathContextMatch:
    rel_path: str
    title: str
    kind: str
    matched_paths: tuple[str, ...]
    frontmatter_paths: tuple[str, ...]
    commit_sha: str | None
    repo: str | None
    sources: tuple[str, ...]
    excerpt: str


@dataclass(frozen=True, slots=True)
class PathAnchoredDoc:
    rel_path: str
    title: str
    repo: str | None
    commit_sha: str
    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IndexSummary:
    rel_path: str
    title: str
    kind: str
    tags: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.rel_path,
            "title": self.title,
            "kind": self.kind,
            "tags": list(self.tags),
        }


@dataclass(frozen=True, slots=True)
class _PreparedDoc:
    mtime_ns: int
    digest: str
    parsed: ParsedNote
    adr_anchors: tuple[AdrAnchor, ...]


def _build_fts_query(raw_query: str, *, operator: str = "AND") -> str:
    tokens = _TOKEN_RE.findall(raw_query)
    if not tokens:
        return ""
    quoted = [f'"{tok}"' for tok in tokens[:24]]
    return f" {operator} ".join(quoted)


def _iter_indexable_markdown(
    vault_root: Path,
    *,
    planes: tuple[str, ...] = ("now", "wiki", "inbox"),
) -> Iterator[tuple[str, Path]]:
    """Yield `(rel_posix_path, abs_path)` while pruning hidden and symlinked directories."""
    if "now" in planes:
        root_now = vault_root / "now.md"
        if root_now.is_file() and not is_symlink_or_junction(root_now):
            yield ("now.md", root_now)

    for top in ("wiki", "inbox"):
        if top not in planes:
            continue
        base = vault_root / top
        if not base.is_dir() or is_symlink_or_junction(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            current = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname.startswith("."):
                    continue
                sub = current / dname
                if not is_symlink_or_junction(sub):
                    kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if not fname.lower().endswith(".md"):
                    continue
                fpath = current / fname
                if is_symlink_or_junction(fpath) or not fpath.is_file():
                    continue
                rel = fpath.relative_to(vault_root).as_posix()
                yield (rel, fpath)


class VaultIndex:
    """SQLite FTS5 + 1-hop wikilink index stored at `<vault>/.second-brain/index.sqlite`."""

    def __init__(self, vault_root: Path) -> None:
        self.vault_root = assert_vault_dir_safe(vault_root)
        self.db_path = vault_db_path(self.vault_root)

    @staticmethod
    def _prepare_disk_doc(
        rel: str,
        fpath: Path,
        mtime_ns: int,
        *,
        prev_sha256: str | None = None,
    ) -> _PreparedDoc | str | None:
        """Read/hash/parse one Markdown file outside SQLite.

        Returns ``digest`` (str) when content hash matches *prev_sha256* (mtime-only update),
        ``_PreparedDoc`` when re-indexing is needed, or ``None`` if the file vanished.
        """
        try:
            raw_bytes = fpath.read_bytes()
        except OSError:
            return None
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if prev_sha256 is not None and prev_sha256 == digest:
            return digest
        text = raw_bytes.decode("utf-8", errors="replace")
        parsed = parse_markdown(text, rel_path=rel)
        anchors = (
            tuple(extract_adr_anchors(parsed.body))
            if rel.lower() == "wiki/decisions.md"
            else ()
        )
        return _PreparedDoc(mtime_ns=mtime_ns, digest=digest, parsed=parsed, adr_anchors=anchors)

    def sync(self) -> SyncStats:
        """Incrementally synchronize the FTS5 + link graph index from Markdown files on disk."""
        disk_files: dict[str, tuple[Path, int]] = {}
        for rel, fpath in _iter_indexable_markdown(self.vault_root):
            try:
                mtime_ns = fpath.stat().st_mtime_ns
            except OSError:
                continue
            disk_files[rel] = (fpath, mtime_ns)

        # 1. Read-only snapshot + disk reads/hashing/parsing strictly OUTSIDE SQLite write locks
        existing_ro: dict[str, tuple[int, str]] = {}
        if self.db_path.is_file():
            with open_vault_db(self.vault_root, readonly=True) as ro_conn:
                existing_ro = {
                    str(r["rel_path"]): (int(r["mtime_ns"]), str(r["sha256"]))
                    for r in ro_conn.execute("SELECT rel_path, mtime_ns, sha256 FROM documents")
                }
            if set(existing_ro) == set(disk_files) and all(
                existing_ro[rel][0] == info[1] for rel, info in disk_files.items()
            ):
                return SyncStats(scanned=len(disk_files), added=0, updated=0, removed=0)

        mtime_only: dict[str, tuple[int, str]] = {}
        prepared: dict[str, _PreparedDoc] = {}
        for rel, (fpath, mtime_ns) in disk_files.items():
            prev_ro = existing_ro.get(rel)
            if prev_ro is not None and prev_ro[0] == mtime_ns:
                continue
            outcome = self._prepare_disk_doc(
                rel,
                fpath,
                mtime_ns,
                prev_sha256=prev_ro[1] if prev_ro is not None else None,
            )
            if isinstance(outcome, str):
                mtime_only[rel] = (mtime_ns, outcome)
            elif outcome is not None:
                prepared[rel] = outcome

        added = 0
        updated = 0
        removed = 0

        # 2. Apply prepared mutations atomically under BEGIN IMMEDIATE
        with open_vault_db(self.vault_root, readonly=False) as conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            existing: dict[str, tuple[int, str]] = {
                str(r["rel_path"]): (int(r["mtime_ns"]), str(r["sha256"]))
                for r in conn.execute("SELECT rel_path, mtime_ns, sha256 FROM documents")
            }

            for old_rel in set(existing) - set(disk_files):
                conn.execute("DELETE FROM adr_anchors WHERE rel_path = ?", (old_rel,))
                conn.execute("DELETE FROM documents WHERE rel_path = ?", (old_rel,))
                conn.execute("DELETE FROM documents_fts WHERE rel_path = ?", (old_rel,))
                conn.execute("DELETE FROM links WHERE src_path = ?", (old_rel,))
                removed += 1

            for rel, (fpath, mtime_ns) in disk_files.items():
                prev = existing.get(rel)
                if prev is not None and prev[0] == mtime_ns:
                    continue
                if rel in mtime_only and prev is not None and prev[1] == mtime_only[rel][1]:
                    conn.execute(
                        "UPDATE documents SET mtime_ns = ? WHERE rel_path = ?",
                        (mtime_only[rel][0], rel),
                    )
                    continue

                doc = prepared.get(rel)
                if doc is None:
                    fallback = self._prepare_disk_doc(rel, fpath, mtime_ns)
                    if not isinstance(fallback, _PreparedDoc):
                        continue
                    doc = fallback
                if prev is not None and prev[1] == doc.digest:
                    conn.execute(
                        "UPDATE documents SET mtime_ns = ? WHERE rel_path = ?",
                        (doc.mtime_ns, rel),
                    )
                    continue

                parsed = doc.parsed
                paths_json = json.dumps(list(parsed.paths))
                sources_json = json.dumps(list(parsed.sources))
                tags_json = json.dumps(list(parsed.tags))

                conn.execute(
                    """
                    INSERT OR REPLACE INTO documents(
                        rel_path, title, kind, mtime_ns, sha256,
                        repo, commit_sha, paths_json, sources_json, tags_json, body
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel,
                        parsed.title,
                        parsed.kind,
                        doc.mtime_ns,
                        doc.digest,
                        parsed.repo,
                        parsed.commit,
                        paths_json,
                        sources_json,
                        tags_json,
                        parsed.body,
                    ),
                )
                conn.execute("DELETE FROM documents_fts WHERE rel_path = ?", (rel,))
                conn.execute(
                    """
                    INSERT INTO documents_fts(rel_path, title, tags, paths, body)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        rel,
                        parsed.title,
                        " ".join(parsed.tags),
                        " ".join(parsed.paths),
                        parsed.body,
                    ),
                )
                conn.execute("DELETE FROM links WHERE src_path = ?", (rel,))
                for target in parsed.wikilinks:
                    conn.execute(
                        "INSERT OR IGNORE INTO links(src_path, raw_target, resolved_path) VALUES (?, ?, NULL)",
                        (rel, target),
                    )
                conn.execute("DELETE FROM adr_anchors WHERE rel_path = ?", (rel,))
                for anchor in doc.adr_anchors:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO adr_anchors(
                            anchor_id, rel_path, adr_id, title, repo, commit_sha,
                            paths_json, sources_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"{rel}#{anchor.adr_id}",
                            rel,
                            anchor.adr_id,
                            anchor.title,
                            anchor.repo,
                            anchor.commit,
                            json.dumps(list(anchor.paths)),
                            json.dumps(list(anchor.sources)),
                        ),
                    )
                if prev is None:
                    added += 1
                else:
                    updated += 1

            if added > 0 or updated > 0 or removed > 0:
                self._resolve_all_links(conn)

        return SyncStats(
            scanned=len(disk_files),
            added=added,
            updated=updated,
            removed=removed,
        )

    def _resolve_all_links(self, conn: sqlite3.Connection) -> None:
        docs = conn.execute(
            "SELECT rel_path, title FROM documents ORDER BY rel_path"
        ).fetchall()
        by_exact: dict[str, str] = {}
        by_stem: dict[str, str] = {}
        by_title: dict[str, str] = {}
        for row in docs:
            rel = str(row["rel_path"])
            low_rel = rel.lower()
            by_exact[low_rel] = rel
            by_exact[low_rel.removesuffix(".md")] = rel
            stem = low_rel.rsplit("/", 1)[-1].removesuffix(".md")
            by_stem.setdefault(stem, rel)
            title_key = str(row["title"]).strip().lower()
            if title_key:
                by_title.setdefault(title_key, rel)

        link_rows = conn.execute(
            "SELECT src_path, raw_target, resolved_path FROM links"
        ).fetchall()
        updates: list[tuple[str | None, str, str]] = []
        for lrow in link_rows:
            src = str(lrow["src_path"])
            raw_target = str(lrow["raw_target"])
            prev_resolved = str(lrow["resolved_path"]) if lrow["resolved_path"] is not None else None
            key = raw_target.strip().lower().lstrip("/")
            resolved = (
                by_exact.get(key)
                or by_exact.get(key.removesuffix(".md"))
                or by_stem.get(key.rsplit("/", 1)[-1].removesuffix(".md"))
                or by_title.get(key)
            )
            if resolved == src:
                resolved = None
            if resolved != prev_resolved:
                updates.append((resolved, src, raw_target))
        if updates:
            conn.executemany(
                "UPDATE links SET resolved_path = ? WHERE src_path = ? AND raw_target = ?",
                updates,
            )

    def _neighbors_for(self, conn: sqlite3.Connection, rel_path: str) -> tuple[NeighborLink, ...]:
        neighbors: list[NeighborLink] = []
        seen: set[tuple[str, NeighborDirection]] = set()

        out_rows = conn.execute(
            """
            SELECT DISTINCT d.rel_path, d.title
            FROM links l
            JOIN documents d ON d.rel_path = l.resolved_path
            WHERE l.src_path = ?
            ORDER BY d.rel_path
            LIMIT 8
            """,
            (rel_path,),
        ).fetchall()
        for row in out_rows:
            key: tuple[str, NeighborDirection] = (str(row["rel_path"]), "outgoing")
            if key not in seen:
                seen.add(key)
                neighbors.append(
                    NeighborLink(
                        rel_path=str(row["rel_path"]),
                        title=str(row["title"]),
                        direction="outgoing",
                    )
                )

        in_rows = conn.execute(
            """
            SELECT DISTINCT d.rel_path, d.title
            FROM links l
            JOIN documents d ON d.rel_path = l.src_path
            WHERE l.resolved_path = ?
            ORDER BY d.rel_path
            LIMIT 8
            """,
            (rel_path,),
        ).fetchall()
        for row in in_rows:
            key_in: tuple[str, NeighborDirection] = (str(row["rel_path"]), "incoming")
            if key_in not in seen:
                seen.add(key_in)
                neighbors.append(
                    NeighborLink(
                        rel_path=str(row["rel_path"]),
                        title=str(row["title"]),
                        direction="incoming",
                    )
                )
        return tuple(neighbors)

    def search(
        self,
        query: str,
        *,
        kinds: Sequence[str] | None = None,
        limit: int = 8,
        include_neighbors: bool = True,
        sync: bool = True,
    ) -> list[SearchHit]:
        """Search indexed vault notes via SQLite FTS5 BM25 with 1-hop wikilink neighbors."""
        if sync:
            self.sync()
        capped_limit = max(1, min(limit, 50))
        fts_and = _build_fts_query(query, operator="AND")
        if not fts_and:
            return []

        kind_filter = [k.strip().lower() for k in kinds if k.strip()] if kinds else []

        def _execute(conn: sqlite3.Connection, fts_expr: str) -> list[sqlite3.Row]:
            sql = """
                SELECT
                    d.rel_path,
                    d.title,
                    d.kind,
                    d.tags_json,
                    d.paths_json,
                    d.sources_json,
                    bm25(documents_fts, 0.0, 4.0, 2.0, 2.0, 1.0) AS rank,
                    snippet(documents_fts, 4, '[', ']', '...', 24) AS snip
                FROM documents_fts
                JOIN documents d ON d.rel_path = documents_fts.rel_path
                WHERE documents_fts MATCH ?
            """
            params: list[Any] = [fts_expr]
            if kind_filter:
                placeholders = ",".join("?" for _ in kind_filter)
                sql += f" AND d.kind IN ({placeholders})"
                params.extend(kind_filter)
            sql += " ORDER BY rank ASC LIMIT ?"
            params.append(capped_limit)
            return list(conn.execute(sql, params).fetchall())

        with open_vault_db(self.vault_root, readonly=True) as conn:
            rows = _execute(conn, fts_and)
            if not rows:
                fts_or = _build_fts_query(query, operator="OR")
                if fts_or != fts_and:
                    rows = _execute(conn, fts_or)

            hits: list[SearchHit] = []
            for row in rows:
                rel = str(row["rel_path"])
                neighbors = self._neighbors_for(conn, rel) if include_neighbors else ()
                hits.append(
                    SearchHit(
                        rel_path=rel,
                        title=str(row["title"]),
                        kind=str(row["kind"]),
                        score=round(abs(float(row["rank"])), 4),
                        snippet=str(row["snip"]).replace("\n", " ").strip(),
                        tags=decode_json_str_tuple(str(row["tags_json"])),
                        paths=decode_json_str_tuple(str(row["paths_json"])),
                        sources=decode_json_str_tuple(str(row["sources_json"])),
                        neighbors=neighbors,
                    )
                )
            return hits

    def find_for_paths(
        self,
        paths: Sequence[str],
        *,
        repo_alias: str | None = None,
        sync: bool = True,
    ) -> list[PathContextMatch]:
        """Return notes/ADRs/playbooks whose frontmatter or ADR `paths` match any of *paths*."""
        if sync:
            self.sync()
        if not paths:
            return []

        with open_vault_db(self.vault_root, readonly=True) as conn:
            rows = conn.execute(
                """
                SELECT rel_path, title, kind, repo, commit_sha, paths_json, sources_json, body
                FROM documents
                WHERE paths_json != '[]'
                ORDER BY rel_path
                """
            ).fetchall()
            adr_rows = conn.execute(
                """
                SELECT
                    a.anchor_id,
                    a.rel_path,
                    a.adr_id,
                    a.title,
                    a.repo,
                    a.commit_sha,
                    a.paths_json,
                    a.sources_json,
                    d.body
                FROM adr_anchors a
                JOIN documents d ON d.rel_path = a.rel_path
                WHERE a.paths_json != '[]'
                ORDER BY a.anchor_id
                """
            ).fetchall()

        matches: list[PathContextMatch] = []
        for row in rows:
            doc_repo = str(row["repo"]) if row["repo"] is not None else None
            if repo_alias and doc_repo and doc_repo.lower() != repo_alias.lower():
                continue
            fm_paths = decode_json_str_tuple(str(row["paths_json"]))
            hit_paths = match_repo_paths(paths, fm_paths)
            if not hit_paths:
                continue
            body_text = str(row["body"]).strip()
            excerpt = body_text[:400] + ("..." if len(body_text) > 400 else "")
            matches.append(
                PathContextMatch(
                    rel_path=str(row["rel_path"]),
                    title=str(row["title"]),
                    kind=str(row["kind"]),
                    matched_paths=tuple(hit_paths),
                    frontmatter_paths=fm_paths,
                    commit_sha=str(row["commit_sha"]) if row["commit_sha"] else None,
                    repo=doc_repo,
                    sources=decode_json_str_tuple(str(row["sources_json"])),
                    excerpt=excerpt,
                )
            )

        excerpt_cache: dict[str, dict[str, str]] = {}
        for arow in adr_rows:
            adr_repo = str(arow["repo"]) if arow["repo"] is not None else None
            if repo_alias and adr_repo and adr_repo.lower() != repo_alias.lower():
                continue
            adr_paths = decode_json_str_tuple(str(arow["paths_json"]))
            hit_paths = match_repo_paths(paths, adr_paths)
            if not hit_paths:
                continue
            doc_rel = str(arow["rel_path"])
            if doc_rel not in excerpt_cache:
                excerpt_cache[doc_rel] = {
                    anc.adr_id: anc.excerpt for anc in extract_adr_anchors(str(arow["body"]))
                }
            adr_id = str(arow["adr_id"])
            matches.append(
                PathContextMatch(
                    rel_path=str(arow["anchor_id"]),
                    title=str(arow["title"]),
                    kind="decision",
                    matched_paths=tuple(hit_paths),
                    frontmatter_paths=adr_paths,
                    commit_sha=str(arow["commit_sha"]) if arow["commit_sha"] else None,
                    repo=adr_repo,
                    sources=decode_json_str_tuple(str(arow["sources_json"])),
                    excerpt=excerpt_cache[doc_rel].get(adr_id, str(arow["title"])),
                )
            )
        return matches

    def list_path_anchored(
        self,
        *,
        repo_alias: str | None = None,
        sync: bool = True,
    ) -> list[PathAnchoredDoc]:
        """Return all indexed documents and ADRs carrying both `commit` and `paths` anchors."""
        if sync:
            self.sync()
        with open_vault_db(self.vault_root, readonly=True) as conn:
            rows = conn.execute(
                """
                SELECT rel_path, title, repo, commit_sha, paths_json
                FROM documents
                WHERE commit_sha IS NOT NULL AND commit_sha != '' AND paths_json != '[]'
                ORDER BY rel_path
                """
            ).fetchall()
            adr_rows = conn.execute(
                """
                SELECT anchor_id, title, repo, commit_sha, paths_json
                FROM adr_anchors
                WHERE commit_sha IS NOT NULL AND commit_sha != '' AND paths_json != '[]'
                ORDER BY anchor_id
                """
            ).fetchall()

        results: list[PathAnchoredDoc] = []
        for row in rows:
            doc_repo = str(row["repo"]) if row["repo"] is not None else None
            if repo_alias and doc_repo and doc_repo.lower() != repo_alias.lower():
                continue
            results.append(
                PathAnchoredDoc(
                    rel_path=str(row["rel_path"]),
                    title=str(row["title"]),
                    repo=doc_repo,
                    commit_sha=str(row["commit_sha"]),
                    paths=decode_json_str_tuple(str(row["paths_json"])),
                )
            )
        for arow in adr_rows:
            adr_repo = str(arow["repo"]) if arow["repo"] is not None else None
            if repo_alias and adr_repo and adr_repo.lower() != repo_alias.lower():
                continue
            results.append(
                PathAnchoredDoc(
                    rel_path=str(arow["anchor_id"]),
                    title=str(arow["title"]),
                    repo=adr_repo,
                    commit_sha=str(arow["commit_sha"]),
                    paths=decode_json_str_tuple(str(arow["paths_json"])),
                )
            )
        return results

    def list_inbox(self) -> tuple[str, ...]:
        """Return all Markdown files under `inbox/` while pruning hidden and symlinked dirs."""
        return tuple(rel for rel, _ in _iter_indexable_markdown(self.vault_root, planes=("inbox",)))

    def compact_index(self, *, limit: int = 30, sync: bool = True) -> list[IndexSummary]:
        """Return a compact list of curated vault pages for Briefs."""
        if sync:
            self.sync()
        with open_vault_db(self.vault_root, readonly=True) as conn:
            rows = conn.execute(
                """
                SELECT rel_path, title, kind, tags_json
                FROM documents
                WHERE rel_path NOT IN ('now.md', 'wiki/index.md', 'wiki/log.md')
                ORDER BY mtime_ns DESC
                LIMIT ?
                """,
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [
            IndexSummary(
                rel_path=str(r["rel_path"]),
                title=str(r["title"]),
                kind=str(r["kind"]),
                tags=decode_json_str_tuple(str(r["tags_json"])),
            )
            for r in rows
        ]

    def recent_decisions(self, *, limit: int = 5) -> list[str]:
        """Return the most recent `ADR-XXX` headings from `wiki/decisions.md`."""
        try:
            decisions_file = resolve_contained_vault_file(self.vault_root, "wiki/decisions.md")
        except PathContainmentError:
            return []
        if not decisions_file.is_file():
            return []
        text = decisions_file.read_text(encoding="utf-8", errors="replace")
        headings = [title for _, title in extract_adr_headings(text)]
        return headings[-limit:] if limit > 0 else []

    def neighbors_for_paths(
        self,
        rel_paths: Sequence[str],
    ) -> dict[str, tuple[NeighborLink, ...]]:
        """Batch-fetch 1-hop wikilink neighbors for *rel_paths* in a single read-only open."""
        unique = list(dict.fromkeys(rel_paths))
        if not unique:
            return {}
        with open_vault_db(self.vault_root, readonly=True) as conn:
            return {rel: self._neighbors_for(conn, rel) for rel in unique}
