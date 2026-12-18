"""Shared vault ownership, content identity, and recovery policy."""
import hashlib
from enum import StrEnum
from configuration import SERVER, SETTINGS
from runtime import TEMPLATES

MANIFEST = ".second-brain/manifest.json"


def digest(text):
    return hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()


def managed(name):
    return name.startswith((".agents/", ".gemini/", ".claude/", ".github/", ".cursor/", ".windsurf/")) or name in {
        "AGENTS.md", "GEMINI.md", "CLAUDE.md", "USER_GUIDE.md", "CHEAT_SHEET.md"
    }


class Ownership(StrEnum):
    MANAGED = "managed"
    SHARED = "shared"
    USER = "user"
    GENERATED = "generated"
    CUSTOM = "customized"


def ownership(name):
    if name in (*SETTINGS, ".mcp.json", ".vscode/mcp.json"):
        return Ownership.SHARED
    if name == MANIFEST or name.endswith(".gitkeep"):
        return Ownership.GENERATED
    return Ownership.MANAGED if managed(name) else Ownership.USER


def vault_names():
    names = (TEMPLATES / "manifest.txt").read_text(encoding="utf-8").splitlines()
    return set(names).union(SETTINGS, {SERVER, ".mcp.json", ".vscode/mcp.json"})


class Status(StrEnum):
    NEW = "new"
    MISSING = "missing"
    RETIRED = "retired"
    CUSTOM = "customized"
    UNCHANGED = "unchanged"
    MODIFIED = "modified"


def classify(record, text):
    if record.get("retired") and text is None:
        return Status.RETIRED
    if text is None:
        return Status.MISSING if record else Status.NEW
    if record.get("ownership") == Ownership.CUSTOM:
        return Status.CUSTOM
    return Status.UNCHANGED if digest(text) == record.get("installed_sha256") else Status.MODIFIED


def eligible(record, text):
    return record.get("baseline_eligible", False) and classify(record, text) == Status.UNCHANGED


def missing_history(root, state):
    for name in sorted(vault_names()):
        record = state["files"].get(name, {})
        if ownership(name) == Ownership.USER and record and not (root / name).is_file():
            if classify(record, None) == Status.MISSING:
                yield name
