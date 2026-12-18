#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""
install_git_hooks.py — Installs local Git pre-commit guardrails inside the vault.

Enforces NIST SP 800-53 controls at commit time:
- IA-5(7) / SC-28: Blocks accidental commit of API keys, AWS/GCP tokens, private keys, or .env files.
- SI-7: Blocks modification/deletion of already-committed immutable `raw/` files.
- CM-3: Enforces `AGENTS.md` / `GEMINI.md` <= 200-line ceiling and `lowercase-hyphens.md` naming in `wiki/` & `inbox/`.
"""

from __future__ import annotations

from cli import vault_parser
import hashlib
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

from configuration import encode, load_object
from filesystem import installation_lock, replace_group, fingerprint
from runtime import standalone_source, LAUNCHERS, available, python_argv

HOOK = ".git/hooks/pre-commit"
GUARD = ".git/hooks/pre_commit_guard.py"
RECEIPT = ".git/hooks/second-brain-checksums.json"
MARKER = "# Managed by Second Brain"
LEGACY_GUARD = {
    "cc7bfe6fac372decf5df66ed22473f6d79228d9ceca8b6d97d4a64a9830a12bd",
    "56ea20a2ed531596db1909d126452b1da28fc2f572f4929d0dd3cbc2ebdb85dc",
}
LEGACY_HASH = {
    "3500536d5efe4c7a76e18d2e33ad00a1b52b379f236a3cd4bc7fe9900d909778",
    "4af5e56ad9218c42165277af14eabd098a5802cefaf341b70c49010afc3fc3ae",
}


def dispatcher(argv):
    return (f"#!/bin/sh\n{MARKER}\nunset MSYS_NO_PATHCONV\n"
            f'exec {shlex.join(argv)} "$(dirname "$0")/pre_commit_guard.py" "$@"\n')


def guard_source():
    return MARKER + "\n" + standalone_source("pre_commit_guard.py")


def checksum(text):
    return hashlib.sha256(text.encode()).hexdigest()


def check_location(root):
    args = ["git", "config"]
    if not (root / ".git").exists():
        args.append("--global")
    result = subprocess.run([*args, "--get", "core.hooksPath"],
                            cwd=root if root.exists() else None, capture_output=True)
    if result.returncode != 1:
        raise ValueError("Check Git configuration. Custom core.hooksPath requires manual integration.")


def plan_hooks(root):
    check_location(root)
    receipt = root / RECEIPT
    hashes = {}
    if receipt.exists():
        hashes = load_object(receipt.read_text(encoding="utf-8"), RECEIPT)
    desired = {HOOK: dispatcher(python_argv()), GUARD: guard_source()}
    for name in (*desired, RECEIPT):
        path = root / name
        if path.resolve() != path or path.is_symlink():
            raise ValueError(f"Refusing to replace linked hook {name}")
        if name == RECEIPT or not path.exists():
            continue
        current = path.read_text(encoding="utf-8")
        if current == desired[name] or checksum(current) == hashes.get(name):
            continue
        if name == GUARD and checksum(current) in LEGACY_GUARD:
            continue
        if name == HOOK and (checksum(current) in LEGACY_HASH or
                             any(current == dispatcher(a) for a in LAUNCHERS.values())):
            continue
        raise ValueError(f"Preserved customized hook {name}. Review before reinstalling.")
    desired[RECEIPT] = encode({name: checksum(text) for name, text in desired.items()})
    return desired


def check_dispatcher(root):
    check_location(root)
    hook = root / HOOK
    if not os.access(hook, os.X_OK):
        raise ValueError("Missing or non-executable Git pre-commit hook")
    text = hook.read_text(encoding="utf-8")
    if not any(text == dispatcher(argv) and available(argv) for argv in LAUNCHERS.values()):
        raise ValueError("Check Git hook runtime or customized dispatcher")
    if (root / GUARD).read_text(encoding="utf-8") != guard_source():
        raise ValueError("Git guard differs from the installed release")


def make_executable(root):
    hook = root / HOOK
    if os.name != "nt":
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)


def main():
    parser = vault_parser(__doc__)
    root = Path(parser.parse_args().target).resolve()
    if not (root / ".git/hooks").is_dir():
        raise SystemExit("Run bootstrap_vault.py first")
    try:
        with installation_lock(root):
            expected = {n: fingerprint(root / n) for n in (HOOK, GUARD, RECEIPT)}
            replace_group(root, plan_hooks(root), journal=True, expected=expected)
            make_executable(root)
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"[OK] Installed Git hook in {root}")


if __name__ == "__main__":
    main()
