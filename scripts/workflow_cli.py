"""Command line interfaces for local knowledge workflows."""
from collections import Counter
from datetime import date, datetime, UTC
from pathlib import Path

from discovery import Corpus
from assistant_cli import assistant, configure_assistant
from assistant_progress import forecast_list_text
from filesystem import installation_lock
from inbox import capture
from records import conflicts, history, STATES
from vault_insights import Inventory

COMMANDS = ("assist", "freshness", "review", "contradictions", "graph", "dashboard", "duplicates",
            "search", "capture", "ingest", "history")


def configure(name, cmd):
    if name == "assist":
        return configure_assistant(cmd)
    if name in ("freshness", "review", "dashboard"):
        cmd.add_argument("--as-of", type=date.fromisoformat)
        cmd.add_argument("--days", type=int, default=90)
        cmd.add_argument("--evergreen-days", type=int, default=365)
    if name == "review":
        cmd.add_argument("--period", choices=["week"], default="week")
    if name in ("graph", "dashboard", "review"):
        cmd.add_argument("--output", type=Path)
    if name == "contradictions":
        cmd.add_argument("action", choices=["list", "status", "review", "sync"])
        cmd.add_argument("--id")
        cmd.add_argument("--state", choices=STATES[1:])
        cmd.add_argument("--reason", default="")
        cmd.add_argument("--decision", default="")
    if name == "duplicates":
        cmd.add_argument("--threshold", type=float, default=0.65)
    if name in ("history", "search"):
        cmd.add_argument("--limit", type=int, default=20)
    if name == "history":
        cmd.add_argument("--page")
    if name == "search":
        cmd.add_argument("--query", required=True)
    if name in ("capture", "ingest"):
        cmd.add_argument("--title")
        inputs = cmd.add_mutually_exclusive_group(required=True)
        inputs.add_argument("--file")
        if name == "capture":
            inputs.add_argument("--url")
            inputs.add_argument("--text")
            inputs.add_argument("--stdin", action="store_true")


def collect(root, args, report):
    name = args.command
    if name in ("capture", "ingest"):
        return capture(root, args)
    if name == "history":
        return history(root, args.page, args.limit)
    vault = Inventory(root, report)
    if report.findings:
        report.finish()
    if name == "graph":
        return vault.graph()
    if name == "duplicates":
        return dict(matches=Corpus(vault).duplicates(args.threshold))
    if name == "search":
        return dict(results=Corpus(vault).search(args.query, args.limit))
    today = getattr(args, "as_of", None) or datetime.now(UTC).date()
    if name == "contradictions":
        items = conflicts(root, vault, today, args)
        counts = Counter(c["state"] for c in items)
        if args.action == "review" and not args.id:
            items = [c for c in items if c["state"] in STATES[:2]]
        return dict(conflicts=items, counts=counts)
    if min(args.days, args.evergreen_days) < 1:
        raise ValueError("Review intervals must be positive")
    queue = vault.freshness(today, args.days, args.evergreen_days)
    if name == "freshness":
        return dict(queue=queue)
    review = vault.review(today, conflicts(root, vault, today, args), queue)
    if name == "review":
        return review
    return dict(**vault.graph(), **review, matches=Corpus(vault).duplicates(0.65),
                timeline=history(root, None, 10)["events"])


def summary(name, data):
    if name == "client_config":
        lines = [data["prompt"]]
        if instructions := data.get("client_instructions"):
            client = "OpenCode with execute enabled" if data["client"] == "opencode" else "Codex"
            lines.extend([f"Optional agent instructions for {client}", instructions,
                          "Server configuration"])
        return "\n\n".join([*lines, data.get("configuration", "")])
    lines = [f"# {name.title()}"]
    for key, value in data.items():
        if isinstance(value, list):
            lines.extend(["", f"## {key.title()} ({len(value)})", ""])
            for row in value:
                if isinstance(row, dict):
                    row = " · ".join(f"{k}={v}" for k, v in row.items() if v)
                lines.append("- " + str(row).replace("\n", " "))
        else:
            lines.append(f"{key} = {value}")
    return "\n".join(lines) + "\n"


def run_workflow(root, args, report):
    if args.command == "assist":
        data = assistant(root, args, report)
        if not report.as_json:
            if args.request is not None and "quotation_summary" in data:
                report.info(data["quotation_summary"])
            elif args.request is not None and "evidence_text" in data:
                report.info(data["evidence_text"])
            elif args.request is not None and "challenge_text" in data:
                report.info(data["challenge_text"])
            elif args.request is not None and "reuse_text" in data:
                report.info(data["reuse_text"])
            elif args.request is not None and "progress_text" in data:
                report.info(data["progress_text"])
            elif args.request is not None and "review_text" in data:
                report.info(data["review_text"])
            elif args.request is not None and "conflict_summary" in data:
                report.info(data["conflict_summary"])
            elif args.request is not None and "attention_text" in data:
                report.info(data["attention_text"])
            elif args.request is not None and "open_forecasts" in data:
                report.info(forecast_list_text(data))
            elif args.request is not None and "bands" in data and args.action == "progress":
                report.info(data["summary"])
                for band in data["bands"]:
                    report.info(f"{band['range']} ({band['scored']} rated) — predicted "
                                f"{band['mean_probability']:.1%}, reported {band['success_rate']:.1%}")
                for row in data["review"]:
                    report.info(f"{row['decision']} — {row['confidence'] * 100:g}% chance of "
                                f"{row['expected'] or 'success'}. Reported {row['result']} — {row['observed']}")
                report.info(data["basis"])
                report.info(data["prompt"])
            else:
                report.info(data["package"] if "package" in data else summary(args.action, data))
        return report.finish(**data)
    if args.command == "contradictions" and (args.action == "sync" or args.state):
        with installation_lock(root):
            data = collect(root, args, report)
    else:
        data = collect(root, args, report)
    output = getattr(args, "output", None)
    if output:
        dest = output.parent.resolve() / output.name
        if dest.is_relative_to(root) or dest.is_symlink():
            raise ValueError("Write reports outside the vault to a new file")
        if args.command == "review":
            content = summary(args.command, data)
        else:
            from vault_view import render
            content = render(args.command, data)
        with dest.open("x", encoding="utf-8") as stream:
            stream.write(content)
        report.info(f"Created {dest}")
        data["output"] = str(dest)
    elif not report.as_json:
        report.info(summary(args.command, data))
    report.finish(**data)
