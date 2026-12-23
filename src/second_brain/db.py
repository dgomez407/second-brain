"""Single SQLite Unit-of-Work seam owning `<vault>/.second-brain/index.sqlite` connections & DDL."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time

from second_brain.errors import SecondBrainError
from second_brain.paths import assert_vault_dir_safe, resolve_contained
from second_brain.security import SecurityValidationError, loads_json_safe

__all__ = [
    "INDEX_SCHEMA_VERSION",
    "VaultDatabaseError",
    "decode_json_str_tuple",
    "open_vault_db",
    "vault_db_path",
]

INDEX_SCHEMA_VERSION = "3"


class VaultDatabaseError(SecondBrainError):
    """Raised when `<vault>/.second-brain/index.sqlite` cannot be opened, migrated, or queried."""


def decode_json_str_tuple(raw: str) -> tuple[str, ...]:
    """Safely decode a JSON string-array SQLite column into a tuple of strings."""
    try:
        parsed = loads_json_safe(raw)
    except SecurityValidationError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(item for item in parsed if isinstance(item, str))


def vault_db_path(vault_root: Path) -> Path:
    """Return the symlink-verified path to `<vault>/.second-brain/index.sqlite`."""
    assert_vault_dir_safe(vault_root)
    return resolve_contained(vault_root, ".second-brain/index.sqlite", reject_symlinks=True)


def _schema_is_current(conn: sqlite3.Connection) -> bool:
    """Return True if *conn* has the `meta` table at `INDEX_SCHEMA_VERSION`."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone()
    if has_meta is None:
        return False
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    return row is not None and str(row["value"]) == INDEX_SCHEMA_VERSION


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Create or migrate all 8 vault index tables under `BEGIN IMMEDIATE` only when needed."""
    if _schema_is_current(conn):
        # Fast path: already on current schema — avoid taking a write lock on every open!
        return

    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    # Re-check after acquiring the IMMEDIATE write lock to prevent concurrent DDL races
    if _schema_is_current(conn):
        conn.commit()
        return

    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone()
    if has_meta is not None:
        # Schema version mismatch: rebuild disposable index tables cleanly (preserve episodic logs)
        for tbl in ("adr_anchors", "doc_embeddings", "documents_fts", "links", "documents"):
            conn.execute(f"DROP TABLE IF EXISTS {tbl}")
        conn.execute("DELETE FROM meta WHERE key = 'schema_version'")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            rel_path TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            kind TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            repo TEXT,
            commit_sha TEXT,
            paths_json TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            tags_json TEXT NOT NULL,
            body TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
            rel_path UNINDEXED,
            title,
            tags,
            paths,
            body,
            tokenize='porter unicode61'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS links (
            src_path TEXT NOT NULL,
            raw_target TEXT NOT NULL,
            resolved_path TEXT,
            PRIMARY KEY (src_path, raw_target),
            FOREIGN KEY (src_path) REFERENCES documents(rel_path) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_links_resolved
        ON links(resolved_path)
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS episodic (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            workspace TEXT NOT NULL,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            files_json TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS episodic_cursors (
            conversation_id TEXT PRIMARY KEY,
            transcript_path TEXT NOT NULL,
            byte_offset INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doc_embeddings (
            rel_path TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL,
            model TEXT NOT NULL,
            dims INTEGER NOT NULL,
            vector_blob BLOB NOT NULL,
            FOREIGN KEY (rel_path) REFERENCES documents(rel_path) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS adr_anchors (
            anchor_id TEXT PRIMARY KEY,
            rel_path TEXT NOT NULL,
            adr_id TEXT NOT NULL,
            title TEXT NOT NULL,
            repo TEXT,
            commit_sha TEXT,
            paths_json TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            FOREIGN KEY (rel_path) REFERENCES documents(rel_path) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (INDEX_SCHEMA_VERSION,),
    )
    conn.commit()


def _enable_wal_if_needed(conn: sqlite3.Connection) -> None:
    deadline = time.monotonic() + 2.0
    while True:
        row = conn.execute("PRAGMA journal_mode").fetchone()
        if row is not None and str(row[0]).lower() == "wal":
            return
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _connect_db(db_path: Path, *, readonly: bool) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        if readonly:
            conn.execute("PRAGMA query_only=ON")
        else:
            _enable_wal_if_needed(conn)
            conn.execute("PRAGMA synchronous=NORMAL")
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def open_vault_db(
    vault_root: Path,
    *,
    readonly: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Open `<vault>/.second-brain/index.sqlite` with uniform PRAGMAs and transaction semantics.

    When ``readonly=True``, enables ``PRAGMA query_only = ON`` and skips DDL/commits once the
    schema is verified current. If the DB is absent, empty, or behind ``INDEX_SCHEMA_VERSION``,
    it transparently bootstraps/migrates via a read-write open first so readers never race on
    partial initialization or skip migrations.
    """
    db_path = vault_db_path(vault_root)
    if not readonly:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    elif not db_path.is_file() or db_path.stat().st_size == 0:
        with open_vault_db(vault_root, readonly=False):
            pass

    try:
        conn = _connect_db(db_path, readonly=readonly)
    except sqlite3.Error as exc:
        raise VaultDatabaseError(f"Vault database error ({db_path}): {exc}") from exc

    try:
        if readonly:
            if not _schema_is_current(conn):
                conn.close()
                with open_vault_db(vault_root, readonly=False):
                    pass
                conn = _connect_db(db_path, readonly=True)
            yield conn
        else:
            _ensure_schema(conn)
            yield conn
            conn.commit()
    except sqlite3.Error as exc:
        if not readonly:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        raise VaultDatabaseError(f"Vault database error ({db_path}): {exc}") from exc
    except BaseException:
        if not readonly:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        raise
    finally:
        conn.close()
