#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""Read-only health checks. Never run arbitrary commands from a vault."""
import sys
sys.dont_write_bytecode = True

from cli import vault_parser
import json
import os
from pathlib import Path
import sqlite3
import subprocess

from reporting import Report
from filesystem import pending, workspace
from configuration import check_settings, CLIENTS, SERVER, SERVICE, SETTINGS, load_object
from lifecycle import RELEASE, load_manifest
from file_state import MANIFEST, vault_names, digest, managed, missing_history, eligible
from runtime import TEMPLATES, available, python_command, standalone_source
from wiki_references import validate_frontmatter
from install_git_hooks import check_dispatcher


def check_git(root):
    if not (root / ".git").exists():
        raise ValueError("Git is not initialized (expected with --no-git)")
    result = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                            cwd=root, capture_output=True)
    if result.returncode:
        raise ValueError("No baseline commit. Review --recover-baseline or commit manually.")
    state = load_manifest(root)
    if state["schema"]:
        tracked = set(subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"],
                                              cwd=root).decode("utf-8", "replace").split("\0"))
        required = {MANIFEST}
        for name in vault_names():
            record = state["files"].get(name, {})
            if record.get("baseline_eligible") and (root / name).is_file():
                if managed(name) or eligible(record, (root / name).read_text(encoding="utf-8")):
                    required.add(name)
        if required - tracked:
            raise ValueError("Missing from HEAD: " + ", ".join(sorted(required - tracked)))


def check_fts():
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
    finally:
        db.close()


def check_search(root):
    for name, section in CLIENTS.items():
        cfg = load_object((root / name).read_text(encoding="utf-8"), name)
        server = cfg[section][SERVICE]
        args = server["args"]
        argv = (server["command"], *args[:-1])
        if args[-1:] != [SERVER] or not available(argv):
            raise ValueError(f"Unexpected server command in {name}")
    if (root / SERVER).read_text(encoding="utf-8") != standalone_source("local_wiki_mcp.py"):
        raise ValueError("Local search script differs from the installer")
    # Execute only the verified copy, with isolated imports and no bytecode writes.
    result = subprocess.run([*argv, "-I", "-B", str(root / SERVER)],
                            input=json.dumps(dict(jsonrpc="2.0", id=1, method="tools/list")) + "\n",
                            capture_output=True, text=True, check=True, timeout=30)
    if not any(tool["name"] == "wiki_bm25_search" for tool in json.loads(result.stdout)["result"]["tools"]):
        raise ValueError("Missing search tool")


def read_state(root):
    state = load_manifest(root)
    if not state["schema"]:
        raise ValueError("Unversioned vault. Run bootstrap to migrate known templates.")
    return state


def check_transaction(root):
    if pending(root).exists():
        raise ValueError("Unfinished replacements. Rerun the installer to recover.")
    path = workspace(root) / "transaction.json"
    if path.is_file():
        return load_object(path.read_text(encoding="utf-8"), "last transaction")
    return None


def check_history(root, state):
    missing = list(missing_history(root, state))
    if missing:
        raise ValueError("Restore missing files from history: " + ", ".join(missing))


def check_templates(root, state):
    if state.get("installer") != RELEASE:
        raise ValueError("Missing or outdated installer manifest. Run bootstrap.")
    names = (TEMPLATES / "manifest.txt").read_text(encoding="utf-8").splitlines()
    changed = []
    for name in names:
        if not managed(name) or name.endswith(".gitkeep"):
            continue
        path = root / name
        if not path.is_file() or digest(path.read_text(encoding="utf-8")) != state["files"].get(name, {}).get("installed_sha256"):
            changed.append(name)
    if changed:
        raise ValueError("Missing or customized files: " + ", ".join(changed))


def check_wiki(root):
    if not (root / "wiki/index.md").is_file():
        raise ValueError("Missing wiki/index.md")
    for area in ("wiki", "inbox"):
        for path in (root / area).rglob("*.md"):
            try:
                validate_frontmatter(path.read_text(encoding="utf-8"), area)
            except ValueError as error:
                raise ValueError(f"{path.relative_to(root)}: {error}") from error


def inspect_installation(root, report, *, include_metadata=True):
    """Health validates wiki metadata during its graph scan instead."""
    def check(label, test, *args):
        try:
            result = test(*args)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error,
                subprocess.SubprocessError) as error:
            report.check(label, False, str(error), label if label.endswith(".json") else None)
            return None
        report.check(label, True)
        return result

    report.info(f"Python {sys.version.split()[0]} via {python_command()}")
    transaction = check("File transaction", check_transaction, root)
    state = check("Manifest format", read_state, root) or {}
    if state:
        check("Recorded vault files", check_history, root, state)
        check("Managed templates", check_templates, root, state)
    for name in SETTINGS:
        check(name, check_settings, root, name)
    check("Git history", check_git, root)
    if (root / ".git").exists():
        check("Git hooks", check_dispatcher, root)
    check("SQLite FTS5", check_fts)
    if state.get("mcp") or (root / SERVER).is_file():
        check("Search client configuration and stdio", check_search, root)
    else:
        report.info("[SKIP] Local search disabled")
    if include_metadata:
        check("Wiki and inbox metadata", check_wiki, root)
    return transaction


def main():
    parser = vault_parser(__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = Report("doctor", args.json)
    root = Path(args.target).resolve()
    if not root.is_dir():
        report.fail("Vault directory is missing", path=str(root))

    transaction = inspect_installation(root, report)
    report.finish(last_transaction=transaction, python=sys.version.split()[0], launcher=python_command(), target=str(root))


if __name__ == "__main__":
    main()
