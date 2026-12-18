#!/usr/bin/env python3.14
# /// script
# requires-python = "==3.14.*"
# ///
"""
bootstrap_vault.py — Idempotent Second Brain Vault Materializer
Compatible with Python 3.14.x and `uv run bootstrap_vault.py` on Windows, macOS, and Linux.

Aligns with NIST SP 800-53 Rev. 5:
- AC-6: Least Privilege directory/tool boundaries across Gemini & Claude settings + PreToolUse hook
- SI-10: Input validation & invisible Unicode stripping for `raw/`
- AU-2 / SI-7: Append-only SHA-256 provenance logging
- PT-2: PII minimization governance for `wiki/people/`
"""

from __future__ import annotations

from cli import install_args
import os
import shutil
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from runtime import TEMPLATES, python_command
from lifecycle import install
from configuration import build_claude_settings, build_gemini_settings

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
NOW_UTC = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def build_templates(model_name: str | None, gcp_project: str | None, gcp_location: str) -> dict[str, str]:
    runtime_label = model_name if model_name else "YOUR_MODEL"
    endpoint = ""
    if gcp_project:
        endpoint = f"- Optional Cloud Endpoint: `projects/{gcp_project}/locations/{gcp_location}`\n"
    fields = dict(runtime_label=runtime_label, endpoint=endpoint, TODAY=TODAY, NOW_UTC=NOW_UTC)
    files = {
        ".gemini/settings.json": build_gemini_settings(model_name),
        ".claude/settings.json": build_claude_settings(),
    }
    for name in (TEMPLATES / "manifest.txt").read_text(encoding="utf-8").splitlines():
        if name.endswith(".gitkeep"):
            files[name] = ""
            continue
        source = name if name.endswith(".py") or name in {"USER_GUIDE.md", "CHEAT_SHEET.md"} else name + ".tmpl"
        text = (TEMPLATES / "vault" / source).read_text(encoding="utf-8")
        if name in {"now.md", "AGENTS.local.md"} or name.startswith("wiki/"):
            text = text.format_map(fields)
        if name == ".agents/skills/ingest/SKILL.md":
            text = text.replace("{python_command}", python_command())
        files[name] = text
    return files


def harden_permissions(vault_path: Path) -> None:
    if os.name == "nt":
        return
    for cfg_dir in (".gemini", ".claude"):
        d = vault_path / cfg_dir
        if d.exists():
            d.chmod(0o700)
    for local_name in ("GEMINI.local.md", "CLAUDE.local.md", "AGENTS.local.md"):
        local_md = vault_path / local_name
        if local_md.exists():
            local_md.chmod(0o600)
    for hook in (vault_path / ".gemini" / "hooks").glob("*.py"):
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)


def init_git_repo(vault_path: Path) -> None:
    if not shutil.which("git"):
        print("[WARN] `git` not found on PATH; skipping repository initialization.")
        return
    if not (vault_path / ".git").exists():
        subprocess.run(["git", "init"], cwd=vault_path, check=True)
        print("[OK] Initialized local Git repository.")


def main() -> None:
    args = install_args(__doc__)
    vault_path = Path(args.target).resolve()
    vault_path.mkdir(parents=True, exist_ok=True)

    templates = build_templates(args.model, args.gcp_project, args.gcp_location)
    try:
        count = install(vault_path, templates, force=args.force, enable_mcp=args.enable_mcp)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise SystemExit(str(error)) from error

    harden_permissions(vault_path)
    if not args.no_git:
        init_git_repo(vault_path)

    print(f"[DONE] Vault ready at: {vault_path} (written={count})")


if __name__ == "__main__":
    main()
