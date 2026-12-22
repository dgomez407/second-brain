"""Thin, byte-accurate JSON-RPC 2.0 stdio MCP adapter delegating all domain ops to `workspace.py`."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from types import MappingProxyType
from typing import Any, BinaryIO
from urllib.parse import unquote, urlparse

from second_brain import __version__
from second_brain.errors import SecondBrainError
from second_brain.paths import PathContainmentError, normalize_user_path
from second_brain.registry import Registry
from second_brain.security import SecurityValidationError, loads_json_safe
from second_brain.workspace import (
    CaptureMode,
    CaptureTarget,
    ResolvedTarget,
    ToolError,
    op_capture,
    op_checkpoint,
    op_context_for_paths,
    op_decide,
    op_read,
    op_resume,
    op_search,
    resolve_target,
)

__all__ = [
    "MCPServer",
    "TOOL_SPECS",
    "file_uri_to_path",
    "serve_stdio",
]

_SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
_MAX_FRAMED_BYTES = 2 * 1024 * 1024
_MAX_FRAMED_HEADER_LINES = 32


def _freeze_schema(value: Any) -> Any:
    """Recursively freeze dicts/lists into MappingProxyType/tuple so TOOL_SPECS cannot be mutated."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze_schema(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_schema(v) for v in value)
    return value


def _thaw_schema(value: Any) -> Any:
    """Convert frozen MappingProxyType/tuple schema trees back into fresh JSON-ready dicts/lists."""
    if isinstance(value, Mapping):
        return {k: _thaw_schema(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_schema(v) for v in value]
    return value


def file_uri_to_path(uri: str) -> Path | None:
    """Convert a `file://` MCP root URI to a local Path (rejecting remote/UNC hosts pre-syscall)."""
    parsed = urlparse(uri)
    if parsed.scheme.lower() != "file":
        return None
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        return None
    raw_path = unquote(parsed.path)
    if os.name == "nt" and len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
        raw_path = raw_path[1:]
    try:
        return normalize_user_path(raw_path)
    except PathContainmentError:
        return None


def _require_str_arg(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if val is None:
        raise ToolError(f"Missing required string argument: {key!r}")
    if not isinstance(val, str) or not val.strip():
        raise ToolError(f"Argument {key!r} must be a non-empty string.")
    return val.strip()


def _optional_str_arg(args: dict[str, Any], key: str) -> str | None:
    val = args.get(key)
    if val is None:
        return None
    if not isinstance(val, str):
        raise ToolError(f"Argument {key!r} must be a non-empty string.")
    return val.strip() or None


def _read_str_list_arg(args: dict[str, Any], key: str, *, required: bool = False) -> list[str]:
    val = args.get(key)
    if val is None:
        if required:
            raise ToolError(f"Missing required list argument: {key!r}")
        return []
    if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
        raise ToolError(f"Argument {key!r} must be a list of strings.")
    cleaned = [item.strip() for item in val if item.strip()]
    if required and not cleaned:
        raise ToolError(f"Argument {key!r} must contain at least one non-empty string.")
    return cleaned


@dataclass(frozen=True, slots=True)
class _ToolSpec:
    name: str
    description: str
    readonly: bool
    input_schema: Mapping[str, Any]
    handler: Callable[[ResolvedTarget, dict[str, Any]], Mapping[str, Any]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_schema", _freeze_schema(self.input_schema))

    @property
    def allowed_keys(self) -> frozenset[str]:
        props = self.input_schema.get("properties")
        if isinstance(props, Mapping):
            return frozenset(str(k) for k in props)
        return frozenset()

    def to_mcp_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": _thaw_schema(self.input_schema),
            "annotations": {"readOnlyHint": self.readonly, "destructiveHint": False},
        }


def _h_resume(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    return op_resume(target, focus=_optional_str_arg(args, "focus"))


def _h_search(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    query = _require_str_arg(args, "query")
    kinds = _read_str_list_arg(args, "kinds")
    raw_limit = args.get("limit", 8)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        raise ToolError("Argument 'limit' must be an integer between 1 and 50.")
    include_neighbors = args.get("include_neighbors", True)
    if not isinstance(include_neighbors, bool):
        raise ToolError("Argument 'include_neighbors' must be a boolean.")
    hybrid = args.get("hybrid", False)
    if not isinstance(hybrid, bool):
        raise ToolError("Argument 'hybrid' must be a boolean.")
    return op_search(
        target,
        query=query,
        kinds=kinds or None,
        limit=raw_limit,
        include_neighbors=include_neighbors,
        hybrid=hybrid,
    ).to_dict()


def _h_context_for_paths(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    paths = _read_str_list_arg(args, "paths", required=True)
    return op_context_for_paths(target, paths=paths)


def _h_read(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    rel_arg = _require_str_arg(args, "path")
    raw_range = args.get("line_range")
    parsed_range: tuple[int, int] | None = None
    if raw_range is not None:
        if (
            not isinstance(raw_range, list)
            or len(raw_range) != 2
            or any(isinstance(x, bool) or not isinstance(x, int) for x in raw_range)
        ):
            raise ToolError("Argument 'line_range' must be [start, end] with 1 <= start <= end.")
        parsed_range = (raw_range[0], raw_range[1])
    return op_read(target, path=rel_arg, line_range=parsed_range)


def _h_checkpoint(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    return op_checkpoint(
        target,
        goal=_require_str_arg(args, "goal"),
        progress=_require_str_arg(args, "progress"),
        next_step=_require_str_arg(args, "next_step"),
        blockers=_optional_str_arg(args, "blockers"),
    )


def _h_capture(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    return op_capture(
        target,
        title=_require_str_arg(args, "title"),
        body=_require_str_arg(args, "body"),
        kind_target=_optional_str_arg(args, "target") or "inbox",
        mode=_optional_str_arg(args, "mode") or "create",
        paths=_read_str_list_arg(args, "paths"),
        sources=_read_str_list_arg(args, "sources"),
        tags=_read_str_list_arg(args, "tags"),
    )


def _h_decide(target: ResolvedTarget, args: dict[str, Any]) -> Mapping[str, Any]:
    return op_decide(
        target,
        title=_require_str_arg(args, "title"),
        decision=_require_str_arg(args, "decision"),
        rationale=_require_str_arg(args, "rationale"),
        revisit_if=_optional_str_arg(args, "revisit_if"),
        paths=_read_str_list_arg(args, "paths"),
        sources=_read_str_list_arg(args, "sources"),
    )


# Single declarative table binding MCP schema, readonly policy, and handler 1:1
TOOL_SPECS: tuple[_ToolSpec, ...] = (
    _ToolSpec(
        name="sb_resume",
        description=(
            "Return working context: active now.md, git branch/status, recent ADRs, "
            "and a compact index of curated notes."
        ),
        readonly=True,
        handler=_h_resume,
        input_schema={
            "type": "object",
            "properties": {
                "workspace": {"type": "string", "description": "Optional repo or vault directory path."},
                "focus": {"type": "string", "description": "Optional topic query to include targeted hits."},
            },
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_search",
        description=(
            "Search curated vault notes, playbooks, decisions, and inbox items using SQLite FTS5 BM25 "
            "(or opt-in local hybrid RRF when hybrid=true) with optional 1-hop [[wikilink]] neighbors."
        ),
        readonly=True,
        handler=_h_search,
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
                "workspace": {"type": "string", "description": "Optional repo or vault directory path."},
                "kinds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional filter (note, project, person, decision, playbook, inbox).",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "include_neighbors": {"type": "boolean"},
                "hybrid": {
                    "type": "boolean",
                    "description": "Enable opt-in local loopback BM25 + vector hybrid search.",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_context_for_paths",
        description=(
            "Return ADRs, playbooks, and notes whose frontmatter or ADR `paths` match the given repo files, "
            "enriched with git-driven staleness checks."
        ),
        readonly=True,
        handler=_h_context_for_paths,
        input_schema={
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Repo-relative file paths (e.g. ['src/auth/token.py']).",
                },
                "workspace": {"type": "string", "description": "Optional repo or vault directory path."},
            },
            "required": ["paths"],
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_read",
        description=(
            "Read a specific wiki/, inbox/, now.md, memory.md, or raw/ passage with SHA-256 "
            "provenance metadata and untrusted-data isolation."
        ),
        readonly=True,
        handler=_h_read,
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Vault-relative file path."},
                "line_range": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                    "minItems": 2,
                    "maxItems": 2,
                    "description": "Optional 1-indexed inclusive [start_line, end_line].",
                },
                "workspace": {"type": "string", "description": "Optional repo or vault directory path."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_checkpoint",
        description=(
            "Update active now.md (or wiki/projects/<slug>/now.md) with goal, progress, next step, "
            "and current git branch/HEAD, performing a file-scoped vault git commit."
        ),
        readonly=False,
        handler=_h_checkpoint,
        input_schema={
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "progress": {"type": "string"},
                "next_step": {"type": "string"},
                "blockers": {"type": "string"},
                "workspace": {"type": "string"},
            },
            "required": ["goal", "progress", "next_step"],
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_capture",
        description=(
            "Create or append a schema-validated Markdown note in inbox/, wiki/notes/, or "
            "wiki/playbooks/, refresh FTS5, and perform a file-scoped vault git commit."
        ),
        readonly=False,
        handler=_h_capture,
        input_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {"type": "string"},
                "target": {"type": "string", "enum": [t.value for t in CaptureTarget]},
                "mode": {"type": "string", "enum": [m.value for m in CaptureMode]},
                "paths": {"type": "array", "items": {"type": "string"}},
                "sources": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "workspace": {"type": "string"},
            },
            "required": ["title", "body"],
            "additionalProperties": False,
        },
    ),
    _ToolSpec(
        name="sb_decide",
        description=(
            "Append a sequentially numbered ADR-XXX to wiki/decisions.md, log it in wiki/log.md, "
            "link affected repo paths, and perform a file-scoped vault git commit."
        ),
        readonly=False,
        handler=_h_decide,
        input_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "decision": {"type": "string"},
                "rationale": {"type": "string"},
                "revisit_if": {"type": "string"},
                "paths": {"type": "array", "items": {"type": "string"}},
                "sources": {"type": "array", "items": {"type": "string"}},
                "workspace": {"type": "string"},
            },
            "required": ["title", "decision", "rationale"],
            "additionalProperties": False,
        },
    ),
)

_TOOL_BY_NAME: Mapping[str, _ToolSpec] = MappingProxyType({spec.name: spec for spec in TOOL_SPECS})


class MCPServer:
    """Protocol-pure MCP JSON-RPC 2.0 adapter backed by `workspace.py`."""

    def __init__(
        self,
        *,
        registry: Registry | None = None,
        readonly: bool = False,
        default_cwd: Path | None = None,
    ) -> None:
        self.registry = registry or Registry()
        self.readonly = readonly
        self._default_cwd = default_cwd
        self._client_supports_roots = False
        self._roots: list[Path] = []
        self._next_request_id = 1
        self._pending_roots_ids: set[int] = set()
        self._outgoing_requests: list[dict[str, Any]] = []

    def available_tools(self) -> list[dict[str, Any]]:
        return [spec.to_mcp_schema() for spec in TOOL_SPECS if (spec.readonly or not self.readonly)]

    def set_roots(self, roots: Sequence[Path]) -> None:
        resolved: list[Path] = []
        for root in roots:
            try:
                resolved.append(root.resolve())
            except OSError:
                continue
        self._roots = resolved

    def _resolve(self, args: dict[str, Any]) -> ResolvedTarget:
        return resolve_target(
            self.registry,
            _optional_str_arg(args, "workspace"),
            roots=self._roots,
            default_cwd=self._default_cwd,
        )

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = _TOOL_BY_NAME.get(name)
        if spec is None:
            raise ToolError(f"Unknown tool: {name!r}")
        if self.readonly and not spec.readonly:
            raise ToolError(f"Tool {name!r} is disabled in --readonly mode.")
        unknown = sorted(set(arguments) - spec.allowed_keys)
        if unknown:
            raise ToolError(f"Unknown argument(s) for {name!r}: {', '.join(unknown)}")
        target = self._resolve(arguments)
        return dict(spec.handler(target, arguments))

    def _queue_roots_request(self) -> None:
        req_id = self._next_request_id
        self._next_request_id += 1
        self._pending_roots_ids.add(req_id)
        self._outgoing_requests.append(
            {"jsonrpc": "2.0", "id": req_id, "method": "roots/list", "params": {}}
        )

    def drain_outgoing(self) -> list[dict[str, Any]]:
        queued = list(self._outgoing_requests)
        self._outgoing_requests.clear()
        return queued

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        """Process one decoded JSON-RPC message and return a response dict (or None)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request."},
            }

        if "method" not in msg and "id" in msg:
            resp_id = msg.get("id")
            if isinstance(resp_id, int) and not isinstance(resp_id, bool) and resp_id in self._pending_roots_ids:
                self._pending_roots_ids.discard(resp_id)
                result = msg.get("result")
                if isinstance(result, dict) and isinstance(result.get("roots"), list):
                    parsed_roots: list[Path] = []
                    for item in result["roots"]:
                        if isinstance(item, dict) and isinstance(item.get("uri"), str):
                            path = file_uri_to_path(item["uri"])
                            if path is not None:
                                parsed_roots.append(path)
                    self.set_roots(parsed_roots)
            return None

        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}

        if not isinstance(method, str):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32600, "message": "Missing JSON-RPC method."},
            }

        if not has_id:
            if (
                method in ("notifications/initialized", "notifications/roots/list_changed")
                and self._client_supports_roots
            ):
                self._queue_roots_request()
            return None

        match method:
            case "initialize":
                client_proto = params.get("protocolVersion")
                negotiated = (
                    client_proto
                    if isinstance(client_proto, str) and client_proto in _SUPPORTED_PROTOCOL_VERSIONS
                    else _SUPPORTED_PROTOCOL_VERSIONS[0]
                )
                caps = params.get("capabilities")
                if isinstance(caps, dict) and "roots" in caps:
                    self._client_supports_roots = True
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": negotiated,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "second-brain", "version": __version__},
                    },
                }

            case "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            case "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": self.available_tools()},
                }

            case "tools/call":
                tool_name = params.get("name")
                raw_tool_args = params.get("arguments")
                tool_args = {} if raw_tool_args is None else raw_tool_args
                if not isinstance(tool_name, str) or not isinstance(tool_args, dict):
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": "Invalid tools/call parameters."},
                    }
                try:
                    output = self.call_tool(tool_name, tool_args)
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(output, indent=2, ensure_ascii=False),
                                }
                            ],
                            "structuredContent": output,
                            "isError": False,
                        },
                    }
                except (SecondBrainError, OSError) as exc:
                    err_payload = {"error": str(exc)}
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(err_payload, indent=2, ensure_ascii=False),
                                }
                            ],
                            "structuredContent": err_payload,
                            "isError": True,
                        },
                    }

            case _:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }


def _read_exact_bytes(stream: BinaryIO, count: int) -> bytes:
    chunks: list[bytes] = []
    remaining = count
    while remaining > 0:
        piece = stream.read(remaining)
        if not piece:
            break
        chunks.append(piece)
        remaining -= len(piece)
    return b"".join(chunks)


def _write_message_bytes(out: BinaryIO, payload: dict[str, Any], *, framed: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if framed:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        out.write(header + encoded)
    else:
        out.write(encoded + b"\n")
    out.flush()


@dataclass(frozen=True, slots=True)
class _FramedHeader:
    content_length: int | None
    error: str | None = None
    fatal: bool = False


def _read_framed_content_length(first_stripped: bytes, stream: BinaryIO) -> _FramedHeader:
    """Read HTTP-style headers in any order and return a typed ``_FramedHeader``."""
    content_length: int | None = None
    error_msg: str | None = None
    fatal = False

    def _parse_header(line_bytes: bytes) -> None:
        nonlocal content_length, error_msg, fatal
        if b":" not in line_bytes:
            return
        name, val = line_bytes.split(b":", 1)
        if name.strip().lower() == b"content-length":
            if content_length is not None:
                error_msg = "Duplicate Content-Length header."
                fatal = True
                return
            try:
                content_length = int(val.strip())
            except ValueError:
                error_msg = "Invalid Content-Length header."

    _parse_header(first_stripped)
    header_lines = 1
    while True:
        hdr = stream.readline(_MAX_FRAMED_BYTES + 1)
        if not hdr or hdr in (b"\r\n", b"\n"):
            break
        header_lines += 1
        if header_lines > _MAX_FRAMED_HEADER_LINES:
            error_msg = f"Framed header exceeded maximum {_MAX_FRAMED_HEADER_LINES} lines."
            fatal = True
            break
        if len(hdr) > _MAX_FRAMED_BYTES and not hdr.endswith(b"\n"):
            _drain_line(stream)
            error_msg = "Header line exceeded maximum size."
            continue
        _parse_header(hdr.strip())

    if error_msg is not None:
        return _FramedHeader(content_length=None, error=error_msg, fatal=fatal)
    if content_length is None:
        return _FramedHeader(content_length=None, error="Missing Content-Length header.")
    if content_length <= 0 or content_length > _MAX_FRAMED_BYTES:
        return _FramedHeader(content_length=None, error="Invalid message length.", fatal=True)
    return _FramedHeader(content_length=content_length)


def _drain_line(stream: BinaryIO) -> None:
    while True:
        chunk = stream.readline(_MAX_FRAMED_BYTES + 1)
        if not chunk or chunk.endswith(b"\n"):
            break


def serve_stdio(
    *,
    readonly: bool = False,
    registry: Registry | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Run the byte-accurate, protocol-pure stdio MCP server loop until EOF."""
    inp = stdin if stdin is not None else sys.stdin.buffer
    out = stdout if stdout is not None else sys.stdout.buffer
    server = MCPServer(registry=registry, readonly=readonly)

    while True:
        first_line = inp.readline(_MAX_FRAMED_BYTES + 1)
        if not first_line:
            break
        if len(first_line) > _MAX_FRAMED_BYTES and not first_line.endswith(b"\n"):
            _drain_line(inp)
            _write_message_bytes(
                out,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Input line exceeded maximum size."},
                },
                framed=False,
            )
            continue

        stripped = first_line.strip()
        if not stripped:
            continue

        framed = False
        raw_bytes: bytes
        if not stripped.startswith((b"{", b"[")) and b":" in stripped:
            framed = True
            header = _read_framed_content_length(stripped, inp)
            if header.error is not None or header.content_length is None:
                _write_message_bytes(
                    out,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": header.error or "Invalid framed header."},
                    },
                    framed=True,
                )
                if header.fatal:
                    # Fail closed: unread oversized body cannot be safely resynchronized
                    break
                continue
            raw_bytes = _read_exact_bytes(inp, header.content_length)
            if len(raw_bytes) < header.content_length:
                # Truncated EOF mid-frame: exit cleanly without emitting a spurious error
                break
        else:
            raw_bytes = stripped

        try:
            decoded = loads_json_safe(raw_bytes)
        except SecurityValidationError as exc:
            _write_message_bytes(
                out,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": str(exc)},
                },
                framed=framed,
            )
            continue

        response = server.handle_message(decoded)
        if response is not None:
            _write_message_bytes(out, response, framed=framed)
        for outbound in server.drain_outgoing():
            _write_message_bytes(out, outbound, framed=framed)

    return 0
