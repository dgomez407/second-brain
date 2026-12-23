"""Append-only episodic capture buffer backed by `db.open_vault_db` with clock injection & scrubbing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import os
from pathlib import Path
import re
from typing import Any

from second_brain.db import decode_json_str_tuple, open_vault_db
from second_brain.errors import SecondBrainError, UsageError
from second_brain.paths import is_symlink_or_junction
from second_brain.security import SecurityValidationError, loads_json_safe, scrub_secrets
from second_brain.tool_schema import (
    FILE_MUTATION_TOOLS,
    SHELL_TOOLS,
    extract_shell_command_arg,
    extract_target_path_arg,
)
from second_brain.vault import load_vault_config

__all__ = [
    "CaptureStats",
    "EpisodicEntry",
    "EpisodicKind",
    "capture_from_transcript",
    "list_recent_episodic",
    "prune_expired_episodic",
]

class EpisodicKind(StrEnum):
    FILE_EDIT = "file_edit"
    COMMAND = "command"
    NOTE_CUE = "note_cue"

_MAX_READ_CHUNK_BYTES = 2 * 1024 * 1024
_MAX_LINE_BYTES = 256 * 1024
_MAX_SUMMARY_CHARS = 240

_CUE_LINE_RE = re.compile(
    r"(?i)^\s*(?:[-*]\s*)?(decision|adr-\d+|todo|fixme|next\s+step|blocker|takeaway)\s*[:\-]\s*(.+)$"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class EpisodicEntry:
    entry_id: int
    conversation_id: str
    workspace: str
    created_at: str
    kind: EpisodicKind
    summary: str
    files: tuple[str, ...]
    expires_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.entry_id,
            "conversation_id": self.conversation_id,
            "workspace": self.workspace,
            "created_at": self.created_at,
            "kind": self.kind,
            "summary": self.summary,
            "files": list(self.files),
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True, slots=True)
class CaptureStats:
    lines_read: int
    entries_added: int
    secrets_redacted: int
    pruned_expired: int
    new_byte_offset: int


def _iter_nested_content_blocks(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect structured content blocks from Claude Code / Anthropic-style nested transcripts."""
    blocks: list[dict[str, Any]] = []
    sources: list[Any] = [record.get("content")]
    msg = record.get("message")
    if isinstance(msg, dict):
        sources.append(msg.get("content"))
    for src in sources:
        if isinstance(src, list):
            for item in src:
                if isinstance(item, dict):
                    blocks.append(item)
    return blocks


def _extract_tool_calls(record: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []

    tc = record.get("toolCall") or record.get("tool_call")
    if isinstance(tc, dict):
        name = tc.get("name")
        args = tc.get("args") or tc.get("arguments") or {}
        if isinstance(name, str) and isinstance(args, dict):
            found.append((name.lower(), args))

    tcs = record.get("toolCalls") or record.get("tool_calls")
    if isinstance(tcs, list):
        for item in tcs:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            args = item.get("args") or item.get("arguments") or {}
            if isinstance(name, str) and isinstance(args, dict):
                found.append((name.lower(), args))

    if isinstance(record.get("tool_name"), str) and isinstance(record.get("tool_input"), dict):
        found.append((record["tool_name"].lower(), record["tool_input"]))

    # Claude Code JSONL transcripts nest `tool_use` blocks inside `message.content[]` or `content[]`
    for block in _iter_nested_content_blocks(record):
        if block.get("type") == "tool_use":
            name = block.get("name")
            args = block.get("input") or {}
            if isinstance(name, str) and isinstance(args, dict):
                found.append((name.lower(), args))

    return found


def _extract_text_blocks(record: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("text", "content", "message", "userMessage"):
        val = record.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val)
    msg = record.get("message")
    if isinstance(msg, dict):
        msg_content = msg.get("content")
        if isinstance(msg_content, str) and msg_content.strip():
            texts.append(msg_content)
    for block in _iter_nested_content_blocks(record):
        if block.get("type") in ("text", "input_text", "output_text", None):
            val = block.get("text")
            if isinstance(val, str) and val.strip():
                texts.append(val)
    return texts


def _extract_breadcrumbs_from_lines(
    lines: list[bytes],
) -> tuple[list[tuple[EpisodicKind, str, tuple[str, ...]]], int]:
    edited_files: list[str] = []
    edited_seen: set[str] = set()
    commands: list[str] = []
    cmd_seen: set[str] = set()
    cues: list[str] = []
    cue_seen: set[str] = set()
    total_redacted = 0

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or len(stripped) > _MAX_LINE_BYTES:
            continue
        try:
            obj = loads_json_safe(stripped, max_bytes=_MAX_LINE_BYTES)
        except SecurityValidationError:
            continue
        if not isinstance(obj, dict):
            continue

        for tool_name, args in _extract_tool_calls(obj):
            if tool_name in FILE_MUTATION_TOOLS:
                fpath = extract_target_path_arg(args)
                if fpath:
                    clean_path, red = scrub_secrets(fpath)
                    total_redacted += red
                    if clean_path not in edited_seen:
                        edited_seen.add(clean_path)
                        edited_files.append(clean_path)
            elif tool_name in SHELL_TOOLS:
                cmd = extract_shell_command_arg(args)
                if cmd:
                    clean_cmd, red = scrub_secrets(cmd)
                    total_redacted += red
                    one_line = " ".join(clean_cmd.split())[:140]
                    if one_line and one_line not in cmd_seen:
                        cmd_seen.add(one_line)
                        commands.append(one_line)

        for block in _extract_text_blocks(obj):
            for text_line in block.splitlines():
                match = _CUE_LINE_RE.match(text_line)
                if not match:
                    continue
                label = match.group(1).strip()
                detail = match.group(2).strip()
                clean_detail, red = scrub_secrets(detail)
                total_redacted += red
                entry_text = f"{label}: {clean_detail}"[:_MAX_SUMMARY_CHARS]
                if entry_text not in cue_seen:
                    cue_seen.add(entry_text)
                    cues.append(entry_text)

    entries: list[tuple[EpisodicKind, str, tuple[str, ...]]] = []
    if edited_files:
        sample = ", ".join(edited_files[:8])
        extra = f" (+{len(edited_files) - 8} more)" if len(edited_files) > 8 else ""
        entries.append(
            (
                EpisodicKind.FILE_EDIT,
                f"Edited {len(edited_files)} file(s): {sample}{extra}"[:_MAX_SUMMARY_CHARS],
                tuple(edited_files[:30]),
            )
        )
    for cmd in commands[:10]:
        entries.append((EpisodicKind.COMMAND, f"Ran: {cmd}"[:_MAX_SUMMARY_CHARS], ()))
    for cue in cues[:10]:
        entries.append((EpisodicKind.NOTE_CUE, cue, ()))

    return entries, total_redacted


def _coerce_kind(raw: str) -> EpisodicKind:
    try:
        return EpisodicKind(raw)
    except ValueError:
        return EpisodicKind.NOTE_CUE


def _normalize_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def capture_from_transcript(
    vault_root: Path,
    *,
    workspace: str,
    conversation_id: str,
    transcript_path: Path,
    decay_days: int | None = None,
    now: datetime | None = None,
    max_chunk_bytes: int = _MAX_READ_CHUNK_BYTES,
) -> CaptureStats:
    """Incrementally ingest complete ``\\n``-terminated JSONL lines into `index.sqlite`."""
    if not conversation_id.strip():
        raise SecondBrainError("conversation_id must not be empty.")
    if isinstance(max_chunk_bytes, bool) or max_chunk_bytes < 1:
        raise UsageError("max_chunk_bytes must be a positive integer.")
    if is_symlink_or_junction(transcript_path) or not transcript_path.is_file():
        return CaptureStats(
            lines_read=0,
            entries_added=0,
            secrets_redacted=0,
            pruned_expired=0,
            new_byte_offset=0,
        )

    effective_decay = (
        load_vault_config(vault_root).episodic_decay_days if decay_days is None else decay_days
    )
    current_time = _normalize_utc(now)
    now_iso = current_time.isoformat()
    expires_iso = (current_time + timedelta(days=max(1, effective_decay))).isoformat()

    t_str = str(transcript_path.resolve())
    for attempt in range(2):
        # Step 1: Read current byte offset (read-only lock, never held across file reads)
        with open_vault_db(vault_root, readonly=True) as conn:
            row = conn.execute(
                "SELECT transcript_path, byte_offset FROM episodic_cursors WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            db_raw_offset = int(row["byte_offset"]) if row is not None else 0
            db_raw_path = str(row["transcript_path"]) if row is not None else ""

        prev_offset = db_raw_offset
        if db_raw_path and db_raw_path != t_str:
            prev_offset = 0

        file_size = transcript_path.stat().st_size
        if file_size < prev_offset:
            prev_offset = 0
        if file_size == prev_offset:
            pruned = prune_expired_episodic(vault_root, now=current_time)
            return CaptureStats(
                lines_read=0,
                entries_added=0,
                secrets_redacted=0,
                pruned_expired=pruned,
                new_byte_offset=prev_offset,
            )

        # Step 2: Read bounded chunk outside SQLite lock; advance ONLY past complete `\n`-terminated lines
        skipped_oversized = False
        raw_lines: list[bytes] = []
        with transcript_path.open("rb") as handle:
            handle.seek(prev_offset)
            chunk = handle.read(max_chunk_bytes)
            last_nl = chunk.rfind(b"\n")
            if last_nl == -1:
                if len(chunk) < max_chunk_bytes:
                    # Hold cursor until the writer flushes a complete `\n`-terminated JSONL record
                    return CaptureStats(
                        lines_read=0,
                        entries_added=0,
                        secrets_redacted=0,
                        pruned_expired=0,
                        new_byte_offset=prev_offset,
                    )
                # Single line exceeded chunk cap: scan to its trailing '\n'
                skipped = len(chunk)
                found_nl = False
                while prev_offset + skipped < file_size:
                    more = handle.read(max_chunk_bytes)
                    if not more:
                        break
                    nl_pos = more.find(b"\n")
                    if nl_pos != -1:
                        skipped += nl_pos + 1
                        found_nl = True
                        break
                    skipped += len(more)
                if not found_nl:
                    return CaptureStats(
                        lines_read=0,
                        entries_added=0,
                        secrets_redacted=0,
                        pruned_expired=0,
                        new_byte_offset=prev_offset,
                    )
                prev_offset += skipped
                skipped_oversized = True
                handle.seek(prev_offset)
                chunk = handle.read(max_chunk_bytes)
                last_nl = chunk.rfind(b"\n")

        if last_nl != -1:
            complete_chunk = chunk[: last_nl + 1]
            raw_lines = complete_chunk.splitlines()
            new_offset = prev_offset + last_nl + 1
        else:
            assert skipped_oversized
            new_offset = prev_offset

        entries, redacted_count = _extract_breadcrumbs_from_lines(raw_lines)

        # Step 3: Compare-and-advance inside BEGIN IMMEDIATE so concurrent same-id workers never
        # duplicate Breadcrumbs or rewind `byte_offset`
        with open_vault_db(vault_root, readonly=False) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur_row = conn.execute(
                "SELECT transcript_path, byte_offset FROM episodic_cursors WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            cur_offset = int(cur_row["byte_offset"]) if cur_row is not None else 0
            cur_path = str(cur_row["transcript_path"]) if cur_row is not None else ""

            if cur_path != db_raw_path or cur_offset != db_raw_offset:
                if cur_path == t_str and cur_offset >= new_offset:
                    return CaptureStats(
                        lines_read=0,
                        entries_added=0,
                        secrets_redacted=0,
                        pruned_expired=0,
                        new_byte_offset=cur_offset,
                    )
                if attempt == 0:
                    continue
                return CaptureStats(
                    lines_read=0,
                    entries_added=0,
                    secrets_redacted=0,
                    pruned_expired=0,
                    new_byte_offset=cur_offset,
                )

            for kind, summary, files in entries:
                conn.execute(
                    """
                    INSERT INTO episodic(
                        conversation_id, workspace, created_at, kind, summary, files_json, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        workspace,
                        now_iso,
                        kind,
                        summary,
                        json.dumps(list(files)),
                        expires_iso,
                    ),
                )
            conn.execute(
                """
                INSERT OR REPLACE INTO episodic_cursors(
                    conversation_id, transcript_path, byte_offset, updated_at
                ) VALUES (?, ?, ?, ?)
                """,
                (conversation_id, t_str, new_offset, now_iso),
            )
            cur = conn.execute("DELETE FROM episodic WHERE expires_at < ?", (now_iso,))
            pruned_count = cur.rowcount if cur.rowcount >= 0 else 0

        return CaptureStats(
            lines_read=len(raw_lines),
            entries_added=len(entries),
            secrets_redacted=redacted_count,
            pruned_expired=pruned_count,
            new_byte_offset=new_offset,
        )

    return CaptureStats(
        lines_read=0,
        entries_added=0,
        secrets_redacted=0,
        pruned_expired=0,
        new_byte_offset=0,
    )


def prune_expired_episodic(vault_root: Path, *, now: datetime | None = None) -> int:
    """Delete expired episodic rows from `.second-brain/index.sqlite`."""
    cutoff = _normalize_utc(now).isoformat()
    with open_vault_db(vault_root, readonly=False) as conn:
        cur = conn.execute("DELETE FROM episodic WHERE expires_at < ?", (cutoff,))
        return cur.rowcount if cur.rowcount >= 0 else 0


def list_recent_episodic(
    vault_root: Path,
    *,
    days: int = 7,
    workspace: str | None = None,
    limit: int = 100,
    now: datetime | None = None,
) -> list[EpisodicEntry]:
    """Return unexpired episodic rows created within the last *days* days."""
    current_time = _normalize_utc(now)
    since_iso = (current_time - timedelta(days=max(1, days))).isoformat()
    now_iso = current_time.isoformat()
    with open_vault_db(vault_root, readonly=True) as conn:
        sql = """
            SELECT id, conversation_id, workspace, created_at, kind, summary, files_json, expires_at
            FROM episodic
            WHERE created_at >= ? AND expires_at >= ?
        """
        params: list[Any] = [since_iso, now_iso]
        if workspace:
            if os.name == "nt":
                sql += " AND LOWER(workspace) = LOWER(?)"
            else:
                sql += " AND workspace = ?"
            params.append(workspace)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        rows = conn.execute(sql, params).fetchall()

    return [
        EpisodicEntry(
            entry_id=int(r["id"]),
            conversation_id=str(r["conversation_id"]),
            workspace=str(r["workspace"]),
            created_at=str(r["created_at"]),
            kind=_coerce_kind(str(r["kind"])),
            summary=str(r["summary"]),
            files=decode_json_str_tuple(str(r["files_json"])),
            expires_at=str(r["expires_at"]),
        )
        for r in rows
    ]
