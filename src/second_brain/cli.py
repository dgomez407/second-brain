"""Thin Second Brain v2 CLI adapter (`sb`): lazy imports, Command-as-Data dispatch, exit code 2."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from second_brain import __version__
from second_brain.errors import SecondBrainError, UsageError

if TYPE_CHECKING:
    from second_brain.output import Console

__all__ = ["build_parser", "main"]

_MAX_HOOK_STDIN_BYTES = 2 * 1024 * 1024


class _FailClosedParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _add_common_flags(p: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    default_val: Any = argparse.SUPPRESS if suppress_defaults else False
    p.add_argument("--no-color", action="store_true", default=default_val, help="Disable ANSI color badges.")
    p.add_argument("--ascii", action="store_true", default=default_val, help="Use pure 7-bit ASCII symbols.")
    p.add_argument("--json", dest="as_json", action="store_true", default=default_val, help="Emit JSON output.")


def build_parser() -> argparse.ArgumentParser:
    parser = _FailClosedParser(prog="sb", description="Second Brain v2 — local Markdown knowledge vault CLI.")
    parser.add_argument("--version", action="version", version=f"second-brain {__version__}")
    _add_common_flags(parser, suppress_defaults=False)

    sub_common = _FailClosedParser(add_help=False)
    _add_common_flags(sub_common, suppress_defaults=True)
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_init = sub.add_parser("init", parents=[sub_common], help="Initialize a new v2 vault and register it.")
    p_init.add_argument("vault_path", help="Target directory for the new vault.")
    p_init.add_argument("--alias", default=None, help="Optional vault alias (lowercase-hyphens).")
    p_init.add_argument("--no-auto-commit", action="store_true", help="Disable file-scoped git auto-commits.")
    p_init.add_argument("--no-git", action="store_true", help="Skip git init and pre-commit hook.")
    p_init.add_argument("--default", dest="set_default", action="store_true", help="Set as default vault.")

    p_attach = sub.add_parser("attach", parents=[sub_common], help="Attach a workspace to a vault.")
    p_attach.add_argument("repo_path", help="Path to the repository or workspace directory.")
    p_attach.add_argument("--vault", required=True, help="Registered vault alias or vault path.")
    p_attach.add_argument("--project", default=None, help="Optional project slug (wiki/projects/<slug>/now.md).")
    p_attach.add_argument("--auto-capture", action="store_true", help="Opt in to detached Stop episodic capture.")

    p_detach = sub.add_parser("detach", parents=[sub_common], help="Remove a workspace mapping.")
    p_detach.add_argument("repo_path", help="Path to the previously attached workspace.")

    sub.add_parser("list", parents=[sub_common], help="List registered vaults and attached workspaces.")

    p_doc = sub.add_parser("doctor", parents=[sub_common], help="Verify environment, ACLs, vaults, and clients.")
    p_doc.add_argument("--workspace", default=None, help="Optional workspace path to test resolution against.")

    p_mcp = sub.add_parser("mcp", help="Run the workspace-aware stdio MCP server (protocol-pure stdout).")
    p_mcp.add_argument("--readonly", action="store_true", help="Expose only the 4 read tools.")

    p_search = sub.add_parser("search", parents=[sub_common], help="Search indexed vault notes.")
    p_search.add_argument("query", help="Search query text.")
    p_search.add_argument("--workspace", default=None, help="Optional workspace or vault path.")
    p_search.add_argument("--kind", action="append", dest="kinds", default=None, help="Filter by note kind.")
    p_search.add_argument("--limit", type=int, default=8, help="Maximum hits to return (1-50).")
    p_search.add_argument("--no-neighbors", action="store_true", help="Omit 1-hop [[wikilink]] neighbors.")
    p_search.add_argument("--hybrid", action="store_true", help="Enable opt-in local BM25 + vector search.")

    p_install = sub.add_parser("install", parents=[sub_common], help="Install native client adapters.")
    p_install.add_argument(
        "--clients",
        required=True,
        help="Comma-separated client adapters (agy, claude, codex, gemini, miniagent).",
    )
    p_install.add_argument("--readonly", action="store_true", help="Configure MCP server in --readonly mode.")
    p_install.add_argument("--command", dest="mcp_command", default="sb", help="MCP executable (default: sb).")
    p_install.add_argument("--target-dir", default=None, help="Optional custom destination (single client only).")

    p_hook = sub.add_parser("hook", help="Lifecycle hook handler invoked by client hooks.json.")
    p_hook.add_argument("event", choices=("pre-invocation", "pre-tool", "stop"), help="Hook lifecycle event.")
    p_hook.add_argument(
        "--client",
        choices=("agy", "claude"),
        default=None,
        help="Optional client wire dialect hint (auto-detected from payload when omitted).",
    )

    p_cons = sub.add_parser("consolidate", parents=[sub_common], help="Produce a read-only consolidation digest.")
    p_cons.add_argument("--workspace", default=None, help="Optional workspace or vault path.")
    p_cons.add_argument("--days", type=int, default=7, help="Lookback window in days (1-365).")
    p_cons.add_argument("--format", dest="out_format", choices=("md", "json"), default=None, help="Output format.")

    p_build = sub.add_parser(
        "build",
        parents=[sub_common],
        help="Build or verify a reproducible portable sb.pyz zipapp bundle.",
    )
    p_build.add_argument(
        "output_path",
        nargs="?",
        default=None,
        help="Output .pyz file or directory (default: dist/sb.pyz).",
    )
    p_build.add_argument(
        "--verify",
        action="store_true",
        help="Verify an existing .pyz bundle and its SHA256SUMS/SHA384SUMS manifests.",
    )
    p_build.add_argument(
        "--shims",
        action="store_true",
        help="Also write cross-platform launcher shims (sb, sb.cmd, sb.ps1) alongside sb.pyz.",
    )
    p_build.add_argument(
        "--source-date-epoch",
        type=int,
        default=None,
        help="Optional UTC Unix timestamp for reproducible ZIP metadata (defaults to SOURCE_DATE_EPOCH or 1980-01-01).",
    )

    p_worker = sub.add_parser("_capture-worker", help=argparse.SUPPRESS)
    p_worker.add_argument("--vault", required=True)
    p_worker.add_argument("--workspace", required=True)
    p_worker.add_argument("--conversation-id", required=True)
    p_worker.add_argument("--transcript", required=True)
    return parser


def _parse_user_path(raw: str) -> Path:
    from second_brain.paths import PathContainmentError, normalize_user_path

    try:
        return normalize_user_path(raw)
    except PathContainmentError as exc:
        raise UsageError(str(exc)) from exc


def _parse_opt_slug(raw: str | None) -> str | None:
    if raw is None:
        return None
    from second_brain.paths import PathContainmentError, validate_slug

    try:
        return validate_slug(raw)
    except PathContainmentError as exc:
        raise UsageError(str(exc)) from exc


def _emit_json(payload: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0


def _cmd_init(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.vault import MANIFEST_SCHEMA_VERSION
    from second_brain.workspace import init_and_register_vault

    alias = _parse_opt_slug(args.alias)
    target = _parse_user_path(args.vault_path)
    res = init_and_register_vault(
        target,
        alias=alias,
        auto_commit=not args.no_auto_commit,
        init_git=not args.no_git,
        set_default=bool(args.set_default),
    )

    if as_json:
        return _emit_json(res.to_dict())

    console.ok(f"Initialized Second Brain v2 vault '{res.vault.alias}' at {res.vault.path}")
    console.info(f"Created {len(res.init.created_files)} files (manifest schema v{MANIFEST_SCHEMA_VERSION}).")
    if res.init.initial_commit_created:
        console.ok("Created initial git commit and installed pre-commit guard.")
    for warn in res.init.warnings:
        console.warn(warn)
    return 0


def _cmd_attach(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.registry import Registry

    repo_path = _parse_user_path(args.repo_path)
    project = _parse_opt_slug(args.project)
    att, vault_rec = Registry().attach(
        repo_path,
        vault_selector=args.vault,
        project=project,
        auto_capture=bool(args.auto_capture),
    )

    if as_json:
        return _emit_json({"status": "ok", "attachment": att.to_dict(), "vault": vault_rec.to_dict()})

    proj_note = f" (project: {att.project})" if att.project else ""
    console.ok(f"Attached {att.repo_path} -> vault '{vault_rec.alias}' ({vault_rec.path}){proj_note}")
    if att.auto_capture:
        console.info("Detached Stop-hook episodic capture: enabled.")
    else:
        console.note("Episodic auto-capture is off by default; pass --auto-capture to opt in.")
    return 0


def _cmd_detach(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.registry import Registry

    removed = Registry().detach(_parse_user_path(args.repo_path))
    if as_json:
        return _emit_json({"status": "ok", "detached": removed.to_dict()})
    console.ok(f"Detached {removed.repo_path} from vault '{removed.vault}' (vault notes untouched).")
    return 0


def _cmd_list(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    del args
    from second_brain.workspace import collect_registry_snapshot

    snapshot = collect_registry_snapshot()
    if as_json:
        return _emit_json(snapshot.to_dict())

    if not snapshot.vaults:
        console.info("No vaults registered yet. Run `sb init <path>` to create one.")
        return 0
    console.info(f"Registered vaults ({len(snapshot.vaults)}):")
    for idx, item in enumerate(snapshot.vaults):
        marker = " [default]" if item.is_default else ""
        status = "missing" if not item.exists else ("v2" if item.is_v2 else "uninitialized")
        glyph = console.last_branch if idx == len(snapshot.vaults) - 1 else console.branch
        console.write_line(f"  {glyph} {item.record.alias}{marker}: {item.record.path} ({status})")
    if not snapshot.attachments:
        console.note("No workspaces attached yet. Run `sb attach <repo> --vault <alias>`.")
        return 0
    console.info(f"Attached workspaces ({len(snapshot.attachments)}):")
    for idx, att_item in enumerate(snapshot.attachments):
        att = att_item.record
        proj = f", project={att.project}" if att.project else ""
        cap = ", auto-capture=on" if att.auto_capture else ""
        missing = " [missing]" if not att_item.exists else ""
        glyph = console.last_branch if idx == len(snapshot.attachments) - 1 else console.branch
        console.write_line(f"  {glyph} {att.repo_path}{missing} -> {att.vault}{proj}{cap}")
    return 0


def _cmd_doctor(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.doctor import run_doctor

    ws_path = _parse_user_path(args.workspace) if args.workspace else None
    report = run_doctor(workspace=ws_path)
    if as_json:
        _emit_json(report.to_dict())
        return 0 if report.ok else 1

    for item in report.checks:
        console.emit(item.tag, f"{item.check}: {item.detail}")
    return 0 if report.ok else 1


def _cmd_mcp(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    del as_json, console
    from second_brain.mcp_server import serve_stdio

    return serve_stdio(readonly=bool(args.readonly))


def _cmd_search(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.indexer import SearchHit
    from second_brain.registry import Registry
    from second_brain.vectors import HybridSearchHit
    from second_brain.workspace import op_search, resolve_target, validate_search_args

    validate_search_args(args.query, args.limit)
    target = resolve_target(Registry(), args.workspace)
    result = op_search(
        target,
        query=args.query,
        kinds=args.kinds,
        limit=args.limit,
        include_neighbors=not bool(args.no_neighbors),
        hybrid=bool(args.hybrid),
    )
    if as_json:
        return _emit_json({"status": "ok", **result.to_dict()})

    if not result.hits:
        console.info(f"No matches in vault '{result.vault}' for {result.query!r}.")
        return 0
    console.info(f"Found {len(result.hits)} match(es) in vault '{result.vault}' ({result.mode}):")
    for idx, hit in enumerate(result.hits):
        glyph = console.last_branch if idx == len(result.hits) - 1 else console.branch
        match hit:
            case HybridSearchHit(rrf_score=score):
                score_suffix = f" (rrf={score})"
            case SearchHit():
                score_suffix = ""
        console.write_line(f"  {glyph} [{hit.kind}] {hit.rel_path} — {hit.title}{score_suffix}")
        if hit.snippet:
            console.write_line(f"      {hit.snippet}")
        if hit.neighbors:
            links = ", ".join(f"{n.title} ({n.rel_path})" for n in hit.neighbors[:4])
            console.write_line(f"      links: {links}")
    return 0


def _cmd_install(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.clients import install_clients

    target_override = _parse_user_path(args.target_dir) if args.target_dir is not None else None
    results = install_clients(
        args.clients.split(","),
        target=target_override,
        command=args.mcp_command,
        readonly=bool(args.readonly),
    )
    records = [r.to_dict() for r in results]
    if as_json:
        payload: dict[str, Any] = {"status": "ok", "installed": records}
        if len(records) == 1:
            payload.update(records[0])
        return _emit_json(payload)

    for r in results:
        console.ok(f"Installed {r.client} adapter at {r.destination} (MCP command: {r.command} {' '.join(r.args)})")
    if any(not r.command_on_path for r in results):
        console.warn(
            f"Command {args.mcp_command!r} was not found on PATH; install globally via "
            "`uv tool install .` or pass --command <path-to-sb>."
        )
    return 0


def _cmd_hook(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    del as_json, console
    from second_brain.hooks import run_hook_stdin

    stdin_buf = getattr(sys.stdin, "buffer", None)
    raw_stdin: bytes | str = (
        stdin_buf.read(_MAX_HOOK_STDIN_BYTES + 1)
        if stdin_buf is not None
        else sys.stdin.read(_MAX_HOOK_STDIN_BYTES + 1)
    )
    response = run_hook_stdin(str(args.event), raw_stdin=raw_stdin, client=args.client)
    sys.stdout.write(json.dumps(response, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _cmd_capture_worker(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    del as_json, console
    from second_brain.episodic import capture_from_transcript
    from second_brain.paths import normalize_user_path

    # Keep both vault_root and transcript_path unresolved so capture_from_transcript rejects symlinks/junctions
    vault_root = normalize_user_path(args.vault)
    transcript_path = normalize_user_path(args.transcript)
    capture_from_transcript(
        vault_root,
        workspace=str(args.workspace),
        conversation_id=str(args.conversation_id),
        transcript_path=transcript_path,
    )
    return 0


def _cmd_consolidate(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    del console
    from second_brain.consolidate import (
        build_consolidation_digest_for_target,
        validate_consolidation_days,
    )
    from second_brain.registry import Registry
    from second_brain.workspace import resolve_target

    validate_consolidation_days(args.days)
    if as_json and args.out_format == "md":
        raise UsageError("Incompatible flags: --json cannot be combined with --format md.")

    emit_json = as_json or args.out_format == "json"
    target = resolve_target(Registry(), args.workspace)
    digest = build_consolidation_digest_for_target(target, days=args.days)
    if emit_json:
        return _emit_json(digest.to_dict())
    sys.stdout.write(digest.to_markdown())
    return 0


def _cmd_build(args: argparse.Namespace, *, as_json: bool, console: Console) -> int:
    from second_brain.packaging import build_pyz, verify_pyz

    target = _parse_user_path(args.output_path) if args.output_path else None
    if args.verify:
        if args.shims or args.source_date_epoch is not None:
            raise UsageError("Incompatible flags: --verify cannot be combined with --shims or --source-date-epoch.")
        result = verify_pyz(target)
        if as_json:
            return _emit_json(result.to_dict())
        console.pass_(
            f"Verified {result.bundle} ({result.size_bytes} bytes, {result.module_count} modules, "
            f"sha256={result.sha256[:12]}...)"
        )
        return 0

    report = build_pyz(
        target,
        source_date_epoch=args.source_date_epoch,
        write_shims=bool(args.shims),
    )
    if as_json:
        return _emit_json(report.to_dict())
    console.ok(f"Built portable bundle {report.bundle} ({report.size_bytes} bytes, {report.module_count} modules)")
    console.info(f"SHA-256: {report.sha256} ({report.checksums_sha256})")
    console.info(f"SHA-384: {report.sha384} ({report.checksums_sha384})")
    if report.shims:
        console.info("Launcher shims: " + ", ".join(report.shims))
    return 0


class _CommandHandler(Protocol):
    def __call__(
        self,
        args: argparse.Namespace,
        *,
        as_json: bool,
        console: Console,
    ) -> int: ...


@dataclass(frozen=True, slots=True)
class _CliCommand:
    handler: _CommandHandler
    allow_json: bool = True
    json_rejection: str = ""
    quiet_errors: bool = False


_COMMANDS: Mapping[str, _CliCommand] = MappingProxyType(
    {
        "init": _CliCommand(handler=_cmd_init),
        "attach": _CliCommand(handler=_cmd_attach),
        "detach": _CliCommand(handler=_cmd_detach),
        "list": _CliCommand(handler=_cmd_list),
        "doctor": _CliCommand(handler=_cmd_doctor),
        "mcp": _CliCommand(
            handler=_cmd_mcp,
            allow_json=False,
            json_rejection="--json cannot be combined with `sb mcp` (stdio JSON-RPC mode).",
        ),
        "search": _CliCommand(handler=_cmd_search),
        "install": _CliCommand(handler=_cmd_install),
        "hook": _CliCommand(
            handler=_cmd_hook,
            allow_json=False,
            json_rejection="--json cannot be combined with `sb hook` (always emits hook JSON).",
        ),
        "_capture-worker": _CliCommand(handler=_cmd_capture_worker, quiet_errors=True),
        "consolidate": _CliCommand(handler=_cmd_consolidate),
        "build": _CliCommand(handler=_cmd_build),
    }
)


def _format_import_error_safe(exc: ImportError) -> str:
    try:
        from second_brain.doctor import format_import_error

        return format_import_error(exc)
    except Exception:
        return (
            f"Broken or stale second-brain installation: {exc}. "
            "Reinstall via `uv tool install --force --reinstall --no-cache .`."
        )


def main(argv: Sequence[str] | None = None) -> int:
    from second_brain.output import Console

    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except UsageError as exc:
        Console().error(str(exc))
        return 2
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1

    console = Console(no_color=bool(args.no_color), ascii_only=bool(args.ascii))
    if not args.command:
        parser.print_help(sys.stderr)
        return 2

    cmd = _COMMANDS.get(args.command)
    if cmd is None:
        console.error(f"Unknown command: {args.command}")
        return 2

    try:
        as_json = bool(args.as_json)
        if as_json and not cmd.allow_json:
            raise UsageError(cmd.json_rejection or f"--json cannot be combined with `sb {args.command}`.")
        return cmd.handler(args, as_json=as_json, console=console)
    except UsageError as exc:
        console.error(str(exc))
        return 2
    except ImportError as exc:
        if not cmd.quiet_errors:
            console.error(_format_import_error_safe(exc))
        return 1
    except (SecondBrainError, OSError) as exc:
        if not cmd.quiet_errors:
            console.error(str(exc))
        return 1
