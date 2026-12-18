#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""Preview or apply one installation plan for the private vault."""
from cli import install_args
from contextlib import nullcontext
from pathlib import Path
import subprocess
import sys

from bootstrap_vault import build_templates, harden_permissions, init_git_repo
from configuration import check_clients
from filesystem import installation_lock, pending
from install_git_hooks import GUARD, HOOK, RECEIPT, make_executable, plan_hooks
from lifecycle import Action, plan_install
from file_state import MANIFEST, eligible, managed, vault_names
from reporting import Report
from baseline import approved, commit, git, preflight


def baseline_files(plan, recover):
    root = plan.root
    if (root / ".git").exists():
        if git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode == 0:
            return {}
        if git(root, "diff", "--cached", "--quiet", check=False).returncode:
            raise ValueError("Preserved staged changes. Review the index before baseline creation.")
    if not recover and ((root / MANIFEST).exists() or (root / "AGENTS.md").exists()
                        or (root / ".gemini/settings.json").exists()):
        raise ValueError("Existing vault without a baseline. Use --recover-baseline or --no-commit.")
    files = {}
    stock = build_templates(None, "", "") if recover else {}
    for name in vault_names():
        path = root / name
        if name.endswith(".local.md") or path.resolve() != path:
            continue
        record = plan.state["files"].get(name, {})
        if name in plan.changes:
            data = plan.changes[name].encode()
        elif recover and path.is_file():
            data = path.read_bytes()
        else:
            continue
        text = data.decode("utf-8").replace("\r\n", "\n")
        if eligible(record, text) or (recover and managed(name) and stock.get(name) == text):
            files[name] = approved(data)
    if not files:
        raise ValueError("No eligible baseline files. Review untracked files manually.")
    manifest = plan.changes.get(MANIFEST)
    files[MANIFEST] = approved(manifest.encode() if manifest is not None else (root / MANIFEST).read_bytes())
    plan.validate()
    return files


def run(args, report):
    root = Path(args.target).resolve()
    if args.plan and pending(root).exists():
        raise ValueError("Interrupted file transaction. Rerun setup to recover before planning.")
    with nullcontext() if args.plan else installation_lock(root) as transaction:
        templates = build_templates(args.model, args.gcp_project, args.gcp_location)
        plan = plan_install(root, templates, force=args.force, enable_mcp=args.enable_mcp)
        files = {}
        try:
            check_clients(root, plan.changes)
            if not args.no_git:
                plan.watch((HOOK, GUARD, RECEIPT))
                for name, text in plan_hooks(root).items():
                    path = root / name
                    if path.exists() and path.read_text(encoding="utf-8") == text:
                        plan.actions[name] = Action.KEEP
                    else:
                        plan.actions[name] = Action.UPDATE if path.exists() else Action.CREATE
                        plan.changes[name] = text
                if not args.no_commit:
                    files = baseline_files(plan, args.recover_baseline)
        except ValueError:
            if args.plan and not args.json:
                plan.show()
            raise

        if args.plan:
            if args.json:
                report.finish(actions=dict(sorted(plan.actions.items())), baseline=sorted(files), target=str(root))
                return
            plan.show()
            if files:
                print("BASELINE   " + ", ".join(sorted(files)))
            return

        transaction.checkpoint("PLANNED", installation_id=plan.state["installation_id"])
        root.mkdir(parents=True, exist_ok=True)
        if not args.no_git:
            init_git_repo(root)
            # Git initialization may have populated a custom hook template.
            if not (root / ".git/hooks").is_dir():
                raise ValueError("Git hooks directory unavailable")
            plan_hooks(root)
            if files:
                preflight(root)
        count = plan.apply(transaction)
        harden_permissions(root)
        if not args.no_git:
            make_executable(root)
        print(f"[OK] Applied {count} file updates")
        verify = Path(__file__).with_name("verify_guardrails.py")
        subprocess.run([sys.executable, str(verify), "--target", str(root)], check=True)
        transaction.checkpoint("VERIFIED")
        if files:
            commit(root, files)
            transaction.checkpoint("COMMITTED", revision=git(root, "rev-parse", "HEAD").stdout.decode().strip())
            print("[OK] Recorded baseline commit")


def main():
    args = install_args(__doc__, setup=True)
    report = Report("plan", args.json)
    try:
        run(args, report)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        if args.json:
            report.fail(error, "Plan conflict")
        sys.exit(f"CONFLICT   {error}")


if __name__ == "__main__":
    main()
