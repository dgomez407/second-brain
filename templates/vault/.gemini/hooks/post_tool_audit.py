#!/usr/bin/env python3.14
"""NIST SP 800-53 AU-2 & SI-7 PostToolUse Provenance Logger."""

import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

if sys.version_info[:2] != (3, 14):
    raise SystemExit("Python 3.14.x is required.")



def sha256_file(path: Path) -> str:
    if not path.is_file():
        return "N/A"
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        sys.exit(0)
    try:
        payload = json.loads(raw_stdin)
    except (ValueError, RecursionError):
        sys.exit(0)

    # Audit is best-effort. Ignore malformed events without writing a record.
    if not isinstance(payload, dict):
        return
    tool_name = payload.get("tool_name", payload.get("toolName"))
    tool_input = payload.get("tool_input", payload.get("toolInput", {}))
    if not isinstance(tool_name, str) or not tool_name.strip() or not isinstance(tool_input, dict):
        return
    for key in ("file_path", "path", "target_file", "command"):
        value = tool_input.get(key, "")
        if not isinstance(value, str) or "\x00" in value:
            return

    vault_root = Path(os.environ.get("VAULT_ROOT", os.getcwd())).resolve()
    audit_file = vault_root / ".gemini" / "audit.jsonl"
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    target_str = (
        tool_input.get("file_path")
        or tool_input.get("path")
        or tool_input.get("target_file")
        or ""
    )

    post_hash = "N/A"
    if target_str:
        resolved = (vault_root / target_str).resolve()
        try:
            resolved.relative_to(vault_root)
            post_hash = sha256_file(resolved)
        except ValueError:
            post_hash = "OUTSIDE_VAULT"

    entry = {
        "event_id": str(uuid.uuid7()),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "target": target_str or tool_input.get("command", ""),
        "sha256_post": post_hash,
    }
    with audit_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


if __name__ == "__main__":
    main()
