"""Optional local-only semantic embeddings, strict loopback Embedder seam, and RRF hybrid search."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from http.client import HTTPException
import json
import math
from pathlib import Path
import struct
from typing import Any, Protocol, assert_never
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from second_brain.db import decode_json_str_tuple, open_vault_db
from second_brain.errors import SecondBrainError
from second_brain.indexer import NeighborLink, SearchHit, VaultIndex
from second_brain.paths import assert_vault_dir_safe
from second_brain.security import SecurityValidationError, loads_json_safe
from second_brain.vault import SemanticBackend, VaultConfig

__all__ = [
    "Embedder",
    "HybridSearchHit",
    "LocalHttpEmbedder",
    "SemanticConfig",
    "SemanticError",
    "VectorHit",
    "cosine_similarity",
    "ensure_loopback_endpoint",
    "hybrid_search",
    "rrf_fuse",
    "semantic_config_from_vault",
    "sync_embeddings",
]

_ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_HTTP_RESPONSE_BYTES = 4 * 1024 * 1024


class SemanticError(SecondBrainError):
    """Raised when semantic search is unconfigured, points off-loopback, or backend fails."""


@dataclass(frozen=True, slots=True)
class SemanticConfig:
    """Explicit opt-in configuration for local embeddings (e.g. Ollama or LM Studio on loopback)."""

    endpoint: str
    model: str  # e.g. "google/gemma-4-e2b", "gemma4:e2b", or "YOUR_MODEL"
    backend: SemanticBackend = SemanticBackend.OLLAMA
    timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class VectorHit:
    rel_path: str
    title: str
    kind: str
    similarity: float
    tags: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class HybridSearchHit:
    rel_path: str
    title: str
    kind: str
    rrf_score: float
    snippet: str
    tags: tuple[str, ...]
    paths: tuple[str, ...]
    sources: tuple[str, ...]
    neighbors: tuple[NeighborLink, ...]
    cosine_similarity: float | None = None

    @property
    def score_label(self) -> str:
        return f" (rrf={self.rrf_score})"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "path": self.rel_path,
            "title": self.title,
            "kind": self.kind,
            "rrf_score": self.rrf_score,
            "snippet": self.snippet,
            "tags": list(self.tags),
            "paths": list(self.paths),
            "sources": list(self.sources),
            "neighbors": [n.to_dict() for n in self.neighbors],
        }
        if self.cosine_similarity is not None:
            out["cosine_similarity"] = self.cosine_similarity
        return out


class Embedder(Protocol):
    """Port seam for embedding text into dense float vectors (production loopback + in-memory test)."""

    def embed(self, text: str, config: SemanticConfig) -> list[float]: ...


class _NoRedirectHandler(HTTPRedirectHandler):
    """Block HTTP 3xx redirects so a local endpoint cannot redirect note contents off-loopback."""

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        raise SemanticError(
            f"Blocked HTTP {code} redirect from local embedding endpoint (zero cloud egress policy)."
        )


def ensure_loopback_endpoint(endpoint: str) -> str:
    """Enforce zero cloud egress: allow strictly http:// on loopback (`127.0.0.1`, `localhost`, `::1`)."""
    cleaned = endpoint.strip()
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise SemanticError("Semantic endpoint URL must not be empty or contain control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "http":
        raise SemanticError(
            f"Semantic endpoint must use local http:// loopback URL (got scheme {parsed.scheme!r})."
        )
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise SemanticError("Semantic endpoint URL must not include embedded credentials.")
    if parsed.params or parsed.query or parsed.fragment:
        raise SemanticError("Semantic endpoint URL must not include query, params, or fragment.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise SemanticError(f"Semantic endpoint URL has an invalid port: {exc}") from exc
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_LOOPBACK_HOSTS:
        raise SemanticError(
            f"Refusing non-loopback semantic endpoint host {host!r} (zero cloud egress policy)."
        )
    return cleaned.rstrip("/")


def semantic_config_from_vault(cfg: VaultConfig) -> SemanticConfig:
    """Build a validated ``SemanticConfig`` from ``VaultConfig`` or fail closed with setup guidance."""
    if not cfg.semantic_enabled or not cfg.semantic_endpoint or not cfg.semantic_model:
        raise SemanticError(
            "Hybrid semantic search is disabled or unconfigured for this vault. "
            "Enable `semantic_enabled: true`, `semantic_endpoint` (e.g. `http://127.0.0.1:11434`), "
            "and `semantic_model` (e.g. `gemma4:e2b` or `YOUR_MODEL`) in `.second-brain/config.json`."
        )
    ensure_loopback_endpoint(cfg.semantic_endpoint)
    return SemanticConfig(
        endpoint=cfg.semantic_endpoint,
        model=cfg.semantic_model,
        backend=cfg.semantic_backend,
    )


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _pack_vector(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> tuple[float, ...]:
    if not blob or len(blob) % 4 != 0:
        return ()
    return struct.unpack(f"<{len(blob) // 4}f", blob)


class LocalHttpEmbedder:
    """Production loopback-only HTTP embedder blocking proxies and 3xx redirects."""

    def __init__(self) -> None:
        self._opener = build_opener(ProxyHandler({}), _NoRedirectHandler())

    def embed(self, text: str, config: SemanticConfig) -> list[float]:
        base = ensure_loopback_endpoint(config.endpoint)
        if not config.model.strip():
            raise SemanticError(
                "Semantic model is unconfigured. Set `semantic_model` (e.g., `gemma4:e2b` or `YOUR_MODEL`) "
                "and `semantic_endpoint` (e.g., `http://127.0.0.1:11434`) in `.second-brain/config.json`."
            )

        match config.backend:
            case SemanticBackend.OLLAMA:
                url = f"{base}/api/embeddings"
                payload: dict[str, Any] = {"model": config.model, "prompt": text[:8000]}
            case SemanticBackend.OPENAI:
                url = f"{base}/v1/embeddings"
                payload = {"model": config.model, "input": text[:8000]}
            case _:
                assert_never(config.backend)

        req = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=config.timeout_seconds) as resp:
                raw = resp.read(_MAX_HTTP_RESPONSE_BYTES + 1)
        except SemanticError:
            raise
        except (URLError, HTTPException, OSError, TimeoutError) as exc:
            raise SemanticError(f"Local embedding service unreachable at {url}: {exc}") from exc

        if len(raw) > _MAX_HTTP_RESPONSE_BYTES:
            raise SemanticError("Local embedding response exceeded 4 MiB safety cap.")

        try:
            parsed = loads_json_safe(raw, max_bytes=_MAX_HTTP_RESPONSE_BYTES)
        except SecurityValidationError as exc:
            raise SemanticError(f"Malformed embedding response: {exc}") from exc

        vec: Any = None
        if isinstance(parsed, dict):
            match config.backend:
                case SemanticBackend.OLLAMA:
                    vec = parsed.get("embedding")
                case SemanticBackend.OPENAI:
                    data_items = parsed.get("data")
                    if isinstance(data_items, list) and data_items:
                        first = data_items[0]
                        if isinstance(first, dict):
                            vec = first.get("embedding")
                case _:
                    assert_never(config.backend)

        if (
            not isinstance(vec, list)
            or not vec
            or any(
                isinstance(v, bool)
                or not isinstance(v, (int, float))
                or not math.isfinite(float(v))
                for v in vec
            )
        ):
            raise SemanticError("Local embedding service returned an invalid vector payload.")
        return [float(v) for v in vec]


def sync_embeddings(
    vault_root: Path,
    config: SemanticConfig,
    *,
    embedder: Embedder | None = None,
    sync_index: bool = True,
) -> int:
    """Incrementally compute and store local embeddings without holding SQLite locks across HTTP."""
    safe_vault = assert_vault_dir_safe(vault_root)
    ensure_loopback_endpoint(config.endpoint)
    if not config.model.strip():
        raise SemanticError("Semantic model must be configured before syncing embeddings.")

    if sync_index:
        VaultIndex(safe_vault).sync()
    active_embedder: Embedder = embedder or LocalHttpEmbedder()

    with open_vault_db(safe_vault, readonly=True) as conn:
        docs = conn.execute(
            "SELECT rel_path, title, sha256, body FROM documents ORDER BY rel_path"
        ).fetchall()
        existing = {
            str(r["rel_path"]): (str(r["sha256"]), str(r["model"]))
            for r in conn.execute("SELECT rel_path, sha256, model FROM doc_embeddings")
        }

    to_embed: list[tuple[str, str, str]] = []
    for doc in docs:
        rel = str(doc["rel_path"])
        sha = str(doc["sha256"])
        if existing.get(rel) == (sha, config.model):
            continue
        to_embed.append((rel, sha, f"{doc['title']}\n\n{doc['body']}"))

    if not to_embed:
        return 0

    # Never hold SQLite locks across HTTP calls
    computed: list[tuple[str, str, list[float]]] = [
        (rel, sha, active_embedder.embed(text, config)) for rel, sha, text in to_embed
    ]

    with open_vault_db(vault_root, readonly=False) as conn:
        for rel, sha, vec in computed:
            conn.execute(
                """
                INSERT OR REPLACE INTO doc_embeddings(rel_path, sha256, model, dims, vector_blob)
                SELECT ?, ?, ?, ?, ?
                WHERE EXISTS (SELECT 1 FROM documents WHERE rel_path = ?)
                """,
                (rel, sha, config.model, len(vec), _pack_vector(vec), rel),
            )

    return len(computed)


def rrf_fuse(
    bm25_hits: Sequence[SearchHit],
    vec_hits: Sequence[VectorHit],
    *,
    index: VaultIndex | None = None,
    include_neighbors: bool = True,
    k: int = 60,
    limit: int = 8,
) -> list[HybridSearchHit]:
    """Combine BM25 and vector hits using Reciprocal Rank Fusion (`1 / (k + rank)`)."""
    scores: dict[str, float] = {}
    bm25_by_path: dict[str, SearchHit] = {}
    vec_by_path: dict[str, VectorHit] = {}

    for rank, hit in enumerate(bm25_hits, start=1):
        scores[hit.rel_path] = scores.get(hit.rel_path, 0.0) + 1.0 / (k + rank)
        bm25_by_path[hit.rel_path] = hit

    for rank, vhit in enumerate(vec_hits, start=1):
        scores[vhit.rel_path] = scores.get(vhit.rel_path, 0.0) + 1.0 / (k + rank)
        vec_by_path[vhit.rel_path] = vhit

    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[: max(1, limit)]
    vec_only_paths = [rel for rel, _ in ordered if rel not in bm25_by_path and rel in vec_by_path]
    neighbors_map: dict[str, tuple[NeighborLink, ...]] = (
        index.neighbors_for_paths(vec_only_paths)
        if (include_neighbors and index is not None and vec_only_paths)
        else {}
    )

    out: list[HybridSearchHit] = []
    for rel_path, rrf_score in ordered:
        b = bm25_by_path.get(rel_path)
        v = vec_by_path.get(rel_path)
        cos = round(v.similarity, 4) if v is not None else None
        if b is not None:
            out.append(
                HybridSearchHit(
                    rel_path=rel_path,
                    title=b.title,
                    kind=b.kind,
                    rrf_score=round(rrf_score, 6),
                    snippet=b.snippet,
                    tags=b.tags,
                    paths=b.paths,
                    sources=b.sources,
                    neighbors=b.neighbors,
                    cosine_similarity=cos,
                )
            )
        elif v is not None:
            out.append(
                HybridSearchHit(
                    rel_path=rel_path,
                    title=v.title,
                    kind=v.kind,
                    rrf_score=round(rrf_score, 6),
                    snippet="",
                    tags=v.tags,
                    paths=v.paths,
                    sources=v.sources,
                    neighbors=neighbors_map.get(rel_path, ()),
                    cosine_similarity=cos,
                )
            )
    return out


def hybrid_search(
    vault_root: Path,
    query: str,
    config: SemanticConfig,
    *,
    kinds: Sequence[str] | None = None,
    limit: int = 8,
    include_neighbors: bool = True,
    embedder: Embedder | None = None,
) -> list[HybridSearchHit]:
    """Execute single-sync hybrid BM25 + local cosine vector search combined via RRF."""
    safe_vault = assert_vault_dir_safe(vault_root)
    index = VaultIndex(safe_vault)
    index.sync()

    active_embedder: Embedder = embedder or LocalHttpEmbedder()
    sync_embeddings(safe_vault, config, embedder=active_embedder, sync_index=False)

    bm25_hits = index.search(
        query,
        kinds=kinds,
        limit=max(limit * 2, 16),
        include_neighbors=include_neighbors,
        sync=False,
    )
    query_vec = active_embedder.embed(query, config)

    kind_set = {k.strip().lower() for k in kinds if k.strip()} if kinds else set()
    with open_vault_db(safe_vault, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT
                e.rel_path,
                e.vector_blob,
                d.title,
                d.kind,
                d.tags_json,
                d.paths_json,
                d.sources_json
            FROM doc_embeddings e
            JOIN documents d ON d.rel_path = e.rel_path
            WHERE e.model = ?
            """,
            (config.model,),
        ).fetchall()

    vec_hits: list[VectorHit] = []
    for row in rows:
        doc_kind = str(row["kind"]).lower()
        if kind_set and doc_kind not in kind_set:
            continue
        vec = _unpack_vector(bytes(row["vector_blob"]))
        sim = cosine_similarity(query_vec, vec)
        if sim > 0.0:
            vec_hits.append(
                VectorHit(
                    rel_path=str(row["rel_path"]),
                    title=str(row["title"]),
                    kind=doc_kind,
                    similarity=sim,
                    tags=decode_json_str_tuple(str(row["tags_json"])),
                    paths=decode_json_str_tuple(str(row["paths_json"])),
                    sources=decode_json_str_tuple(str(row["sources_json"])),
                )
            )
    vec_hits.sort(key=lambda item: (-item.similarity, item.rel_path))
    return rrf_fuse(
        bm25_hits,
        vec_hits[: max(limit * 2, 16)],
        index=index,
        include_neighbors=include_neighbors,
        limit=limit,
    )
