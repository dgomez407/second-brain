#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""Inspect knowledge and manage portable content snapshots."""
import argparse
from pathlib import Path
import sys
import zipfile

from cli import value
from workflow_cli import COMMANDS, configure, run_workflow
from filesystem import pending
from knowledge import inspect_graph, inspect_sources, lint, source_counts, sources
from reporting import Report
from vault_archive import backup, restore, check_archive


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("health", "lint", "sources", "backup", "restore", "projects", *COMMANDS):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("--target", type=value, default="./brain", required=name == "restore")
        cmd.add_argument("--json", action="store_true")
        cmd.add_argument("--no-color", action="store_true", help=argparse.SUPPRESS)
        if name in COMMANDS:
            configure(name, cmd)
        if name == "projects":
            from project_commands import configure as configure_projects
            configure_projects(cmd)
        if name == "sources":
            cmd.add_argument("--cached", action="store_true")
            cmd.add_argument("action", nargs="?", default="status", choices=("status", "pending", "verify", "impact"))
        if name == "backup":
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--output", type=value, help="New ZIP filename or backup directory")
            mode.add_argument("--verify", type=value, metavar="ARCHIVE")
            cmd.add_argument("--include-local", action="store_true")
        if name == "restore":
            cmd.add_argument("--from", dest="archive", type=value, required=True)
            cmd.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    if args.command == "backup" and args.verify and args.include_local:
        parser.error("--include-local requires --output")
    return args


def check_readable(root):
    if not root.is_dir():
        raise ValueError("Vault directory is missing")
    if pending(root).exists():
        raise ValueError("Interrupted installation. Recover the vault before continuing.")
    if (root / "wiki").is_symlink() or (root / "wiki").is_junction() or (root / "wiki/log.md").is_symlink():
        raise ValueError("Linked wiki or ledger")


def health(root, report):
    """Combine diagnostic results without running setup or the active guardrail probes."""
    from doctor import inspect_installation

    installation = Report("installation", True)
    integrity = Report("sources", True)
    provenance = Report("provenance", True)
    graph = Report("graph", True)
    rows = pages = counts = None
    try:
        check_readable(root)
    except (OSError, ValueError) as error:
        installation.check("Vault preflight", False, str(error), str(root))
    else:
        inspect_installation(root, installation, include_metadata=False)
        try:
            rows = inspect_sources(root, integrity)
            counts = source_counts(rows)
        except (OSError, ValueError) as error:
            integrity.check("Source inventory", False, str(error))
    if rows is not None:
        try:
            pages = inspect_graph(root, rows, graph, provenance)
        except (OSError, ValueError) as error:
            graph.check("Page scan", False, str(error))

    report.info(f"Vault health: {root}")
    report.add_section(installation, "Run doctor to inspect installation settings and history.")
    report.add_section(integrity, "Run sources impact before changing the ingestion ledger.", rows is not None)
    if counts is not None:
        report.info("  " + "  ".join(f"{key}={value}" for key, value in counts.items()))
    # Invalid metadata can hide citations even when all page files were readable.
    citations_complete = pages is not None and not any(f["check"] == "Frontmatter" for f in graph.findings)
    report.add_section(provenance, "Check the cited raw files and inbox captures.", citations_complete)
    report.add_section(graph, "Run lint to review page metadata, links and index coverage.", pages is not None)
    if pages is not None:
        report.info(f"  {pages} wiki and inbox pages scanned")
    report.info(f"Findings: {len(report.findings)}")
    report.finish(pages=pages, source_counts=counts)


def main():
    args = arguments()
    report = Report(args.command, args.json)
    try:
        if args.command == "projects":
            from project_commands import manage
            import json
            result = manage(args)
            if not args.json:
                report.info(result["message"])
                report.info(json.dumps(result, ensure_ascii=False, indent=2))
            return report.finish(**result)
        if args.command == "assist" and args.workspace:
            from project_registry import read_registry, resolve
            registry = read_registry()
            target, binding = resolve(args.workspace, registry)
            if args.project and args.project != binding["project"]:
                raise ValueError("Workspace belongs to a different project")
            args.target, args.project = target, binding["project"]
            args.attachment = registry, binding
            report.data.update(project=args.project, attachment=binding["id"])
        if args.command == "assist" and args.action == "guide" and args.request is None:
            from assistant_cli import GUIDE
            report.info(GUIDE)
            return report.finish(guide=GUIDE)
        if args.command == "assist" and args.action == "evaluate" and not args.file:
            return run_workflow(None, args, report)
        if args.command == "restore":
            archive = Path(args.archive)
            destination = Path(args.target).absolute()
            manifest = restore(archive, destination, args.plan)
            report.info(f"{'Would restore' if args.plan else 'Restored'} to {destination}")
            if args.plan:
                for name in manifest["sha256"]:
                    report.info(f"CREATE {name}")
            report.data.update(target=str(destination), plan=args.plan)
        elif args.command == "backup" and args.verify:
            archive = Path(args.verify)
            with zipfile.ZipFile(archive) as source:
                manifest = check_archive(source)
        else:
            root = Path(args.target).resolve()
            report.data.update(target=str(root))
            if args.command == "health":
                return health(root, report)
            check_readable(root)
            if args.command in COMMANDS:
                return run_workflow(root, args, report)
            if args.command == "lint":
                return lint(root, report)
            if args.command == "sources":
                return sources(root, report, args.action, args.cached)
            archive, manifest = backup(root, Path(args.output), args.include_local)
        report.check("Verified snapshot", True, f"{archive} ({len(manifest['sha256'])} files)")
        report.finish(archive=str(archive), files=list(manifest["sha256"]), include_local=manifest["include_local"])
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError, EOFError, zipfile.BadZipFile) as error:
        report.fail(error, args.command)


if __name__ == "__main__":
    # Windows pipes otherwise encode review text with the system code page.
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
