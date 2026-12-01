#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# ///
"""Install local NIST SP 800-53 Git pre-commit guardrails inside a vault.

Writes a portable POSIX ``#!/bin/sh`` dispatcher to
``<vault>/.git/hooks/pre-commit`` and its Python 3.14+ guardrail module to
``<vault>/.git/hooks/pre_commit_guard.py``. The dispatcher resolves
``python3.14``, ``python3``, ``python``, ``py -3.14``, ``py -3``, or Astral
``uv`` (failing closed if none is available) and enforces commit-time security
and hygiene controls:

    - ``IA-5(7)`` / ``SC-28``: Blocks accidental commits containing API keys,
      AWS/GCP tokens, private PEM keys, or GitHub/Slack tokens.
    - ``SI-7``: Prevents modification or deletion of already-committed
      immutable ``raw/`` source artifacts.
    - ``CM-3``: Enforces the ``<= 200`` line budget on ``AGENTS.md`` and
      ``GEMINI.md``, ``lowercase-hyphens.md`` filenames, and YAML frontmatter
      in ``wiki/`` and ``inbox/``.

Example:
    ::

        uv run scripts/install_git_hooks.py --target ./brain
"""

import argparse
import os
import stat
import sys
from pathlib import Path

PRE_COMMIT_SH_LINES = [
    "#!/bin/sh",
    "# NIST SP 800-53 Git pre-commit dispatcher for the Second Brain vault.",
    "# Resolves Python 3.14+ across python3.14, python3, python, py, and Astral uv.",
    "set -eu",
    "",
    'HOOK_DIR="$(CDPATH=\'\' cd -- "$(dirname -- "$0")" && pwd)"',
    'GUARD_PY="${HOOK_DIR}/pre_commit_guard.py"',
    "",
    "# Ensure Git Bash/MSYS2 translates POSIX paths for native Windows runtimes.",
    "unset MSYS_NO_PATHCONV",
    "",
    "py_check='import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)'",
    "",
    "for cand in python3.14 python3 python; do",
    '  if command -v "${cand}" >/dev/null 2>&1 && "${cand}" -c "${py_check}" >/dev/null 2>&1; then',
    '    exec "${cand}" "${GUARD_PY}" "$@"',
    "  fi",
    "done",
    "",
    "if command -v py >/dev/null 2>&1; then",
    '  if py -3.14 -c "${py_check}" >/dev/null 2>&1; then',
    '    exec py -3.14 "${GUARD_PY}" "$@"',
    "  fi",
    '  if py -3 -c "${py_check}" >/dev/null 2>&1; then',
    '    exec py -3 "${GUARD_PY}" "$@"',
    "  fi",
    "fi",
    "",
    "if command -v uv >/dev/null 2>&1; then",
    '  if uv run --no-project python -c "${py_check}" >/dev/null 2>&1; then',
    '    exec uv run --no-project python "${GUARD_PY}" "$@"',
    "  fi",
    '  if uv run --no-project --python 3.14 python -c "${py_check}" >/dev/null 2>&1; then',
    '    exec uv run --no-project --python 3.14 python "${GUARD_PY}" "$@"',
    "  fi",
    '  if uv run --no-project --no-config python -c "${py_check}" >/dev/null 2>&1; then',
    '    exec uv run --no-project --no-config python "${GUARD_PY}" "$@"',
    "  fi",
    '  if uv run --no-project --no-config --python 3.14 python -c "${py_check}" >/dev/null 2>&1; then',
    '    exec uv run --no-project --no-config --python 3.14 python "${GUARD_PY}" "$@"',
    "  fi",
    "fi",
    "",
    "printf '%s\\n' '[GIT PRE-COMMIT BLOCKED] Python 3.14+ (or Astral uv) is required on PATH to run pre-commit guardrails.' >&2",
    "exit 1",
    "",
]

PRE_COMMIT_GUARD_LINES = [
    "#!/usr/bin/env python3",
    "# /// script",
    '# requires-python = ">=3.14"',
    "# ///",
    '"""NIST SP 800-53 Git pre-commit hook for the Second Brain vault.',
    "",
    "Enforces raw/ immutability (SI-7), control-plane line budgets and Markdown",
    "naming/frontmatter rules (CM-3), and secret signature detection (IA-5(7)/SC-28).",
    '"""',
    "",
    "import re",
    "import subprocess",
    "import sys",
    "from pathlib import Path, PurePosixPath",
    "from typing import Never",
    "",
    "SECRET_PATTERNS = [",
    '    ("Google API Key", re.compile(r"AIza[0-9A-Za-z\\-_]{35}")),',
    '    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),',
    '    ("Private Key PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?KEY-----")),',
    '    ("GitHub/Slack Token", re.compile(r"(?:ghp_[0-9A-Za-z]{36}|xox[baprs]-[0-9A-Za-z-]+)")),',
    "]",
    'KEBAB_MD_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\\.md$")',
    "",
    "def git_staged_lines(args: list[str]) -> list[str]:",
    '    """Run a ``git`` subcommand and return non-empty stripped stdout lines.',
    "",
    "    Args:",
    "        args: Command arguments passed after ``git``.",
    "",
    "    Returns:",
    "        List of stripped non-empty output lines.",
    '    """',
    '    res = subprocess.run(["git", *args], capture_output=True, text=True, check=False)',
    "    return [line.strip() for line in res.stdout.splitlines() if line.strip()]",
    "",
    "def fail(msg: str) -> Never:",
    '    """Print a pre-commit block reason to stderr and exit with status 1.',
    "",
    "    Args:",
    "        msg: Human-readable policy violation description.",
    '    """',
    '    print(f"[GIT PRE-COMMIT BLOCKED] {msg}", file=sys.stderr)',
    "    sys.exit(1)",
    "",
    "def main() -> None:",
    '    """Inspect all staged Git changes and enforce vault pre-commit policies."""',
    '    status_lines = git_staged_lines(["diff", "--cached", "--name-status"])',
    "    for entry in status_lines:",
    '        parts = entry.split("\\t")',
    "        status = parts[0]",
    '        rel_path = parts[-1].replace("\\\\", "/")',
    "        rel_posix = PurePosixPath(rel_path)",
    '        if rel_posix.full_match("raw/**", case_sensitive=False) and rel_posix.name != ".gitkeep":',
    '            if not status.startswith("A"):',
    '                fail(f"Immutable source \'{rel_path}\' cannot be modified or deleted (status={status}).")',
    '        if rel_path in {"AGENTS.md", "GEMINI.md"} and Path(rel_path).is_file():',
    '            line_count = len(Path(rel_path).read_text(encoding="utf-8").splitlines())',
    "            if line_count > 200:",
    '                fail(f"{rel_path} is {line_count} lines (exceeds 200-line budget).")',
    '        if rel_posix.full_match("wiki/**/*.md", case_sensitive=False) or rel_posix.full_match("inbox/**/*.md", case_sensitive=False):',
    "            fname = rel_posix.name",
    "            if not KEBAB_MD_RE.match(fname):",
    '                fail(f"Markdown file \'{rel_path}\' violates lowercase-hyphens.md naming rule.")',
    "            p = Path(rel_path)",
    '            if p.is_file() and not p.read_text(encoding="utf-8", errors="replace").startswith("---"):',
    '                fail(f"Markdown file \'{rel_path}\' is missing YAML frontmatter (---).")',
    '        if status != "D" and Path(rel_path).is_file():',
    "            try:",
    "                data = Path(rel_path).read_bytes()",
    '                if b"\\x00" not in data[:4096]:',
    '                    text = data.decode("utf-8", errors="ignore")',
    "                    for label, pattern in SECRET_PATTERNS:",
    "                        if pattern.search(text):",
    '                            fail(f"Detected {label} signature in staged file \'{rel_path}\'.")',
    "            except OSError:",
    "                pass",
    "    sys.exit(0)",
    "",
    'if __name__ == "__main__":',
    "    main()",
    "",
]


def main() -> None:
    """Parse CLI arguments and write ``.git/hooks/pre-commit`` into the vault.

    Exits with status code ``1`` if ``<target>/.git/hooks`` does not exist
    (for example, when ``bootstrap_vault.py`` has not been run or ``--no-git``
    was used).
    """
    parser = argparse.ArgumentParser(
        description="Install Git pre-commit guardrails into vault.",
        suggest_on_error=True,
    )
    parser.add_argument("--target", default="./brain", help="Path to vault root")
    args = parser.parse_args()

    vault_root = Path(args.target).resolve()
    git_hooks_dir = vault_root / ".git" / "hooks"
    if not git_hooks_dir.exists():
        print(f"[ERROR] `{git_hooks_dir}` not found. Run `bootstrap_vault.py` first.", file=sys.stderr)
        sys.exit(1)

    hook_path = git_hooks_dir / "pre-commit"
    guard_path = git_hooks_dir / "pre_commit_guard.py"
    hook_path.write_text("\n".join(PRE_COMMIT_SH_LINES), encoding="utf-8", newline="\n")
    guard_path.write_text("\n".join(PRE_COMMIT_GUARD_LINES), encoding="utf-8", newline="\n")
    if os.name != "nt":
        for path in (hook_path, guard_path):
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[OK] Installed NIST pre-commit hook -> {hook_path} (guard: {guard_path.name})")


if __name__ == "__main__":
    main()
