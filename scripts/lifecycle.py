"""Track installed templates separately from user-authored vault content."""
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from datetime import UTC, datetime

from configuration import (
    SERVER, SERVICE, SETTINGS, before_legacy_search, configure_search, encode, load_object, merge_settings,
)
from filesystem import installation_lock, replace_group, fingerprint, validate_snapshot
from file_state import MANIFEST, Ownership, digest, managed, ownership, vault_names, missing_history, eligible
from migrations.registry import VERSION, migrate
from runtime import standalone_source

RELEASE = "1.0.0"
LEGACY = {
    SERVER: {"06c01d486f507bc4d930dc9ea8f07f7229e036ec7dd6cb12842e0cd1780fc4a0"},
    ".agents/skills/ingest/SKILL.md": {
        "921ef39c7efc2896249acbabf8228b4e0e724adaeb76dbfda3837a5df29f32fd",
        "e8f460fd2b4173f1f20c8cd438e793fe5c33d2e77b793f81fd5954ff6f8501cc",
    },
    ".gemini/hooks/post_tool_audit.py": {
        "39474d5348f160b48a47be98e06294cf2a99459a8ba511d748fdc73fb1c9375b",
        "f48d1cd44087aa4373946c5607328984b33c40a5125f1afee43a2cf837dda40a",
        "9cb9684d5b48844e2e967b8ce8829ad9e49858643320e60225ba2418111d8d44",
    },
    ".gemini/hooks/pre_tool_guard.py": {
        "44bc63011ccf6dcc467221df11a39edc7307f83fd0b1619ea85c4ae8d74d1291",
        "c59d5e0aa625c37bb43551cc9f6c7020e2614eb1004fb035035ae073aaf235a0",
        "99b4a1647d190c6e565cd8ec2f6ace89f1a10d377d771cd796aa05d80619d03f",
    },
    ".gemini/hooks/sanitize_source.py": {
        "71f6b2db053b0a57d9df5336887efca4af6cf3049abd8fea162b38532e3170bf",
        "94cd7c7abb33aa3c029468b2519bd5bb4095692cf8dbc192a6f4e05dcc6b88b5",
        "03106b363ec8ec283c14130c0b5fd6e2816b5cb6262d28d2ecb9c6f8c92a7e6a",
    },
}


class Action(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPGRADE"
    MERGE = "MERGE"
    KEEP = "PRESERVE"
    CONFLICT = "CONFLICT"


def load_manifest(root, *, with_version=False):
    path = root / MANIFEST
    if not path.exists():
        empty = {"schema": 0, "files": {}, "history": [], "mcp": False}
        return (empty, 0) if with_version else empty
    state = load_object(path.read_text(encoding="utf-8"), MANIFEST)
    old_schema = state.get("schema")
    state = migrate(state)
    for key, kind in (("files", dict), ("history", list), ("mcp", bool)):
        if not isinstance(state.get(key), kind):
            raise ValueError(f"Invalid manifest field: {key}")
    for name, record in state["files"].items():
        if (not isinstance(record, dict) or record.get("ownership") not in Ownership
                or type(record.get("baseline_eligible")) is not bool
                or "installed_sha256" not in record):
            raise ValueError(f"Invalid ownership record for {name}")
    return (state, old_schema) if with_version else state


@dataclass(slots=True)
class Plan:
    root: Path
    state: dict
    changes: dict = field(default_factory=dict)
    actions: dict = field(default_factory=dict)
    expected: dict = field(default_factory=dict)

    def watch(self, names):
        for name in names:
            if name not in self.expected:
                self.expected[name] = fingerprint(self.root / name)

    def validate(self):
        validate_snapshot(self.root, self.expected)

    def show(self):
        for name, action in sorted(self.actions.items()):
            print(f"{action:10} {name}")

    def apply(self, transaction=None):
        for name in self.state.get("customized", []):
            print(f"[WARN] Preserved customized file: {name}")
        self.validate()
        if transaction:
            transaction.checkpoint("VALIDATED")
        count = replace_group(self.root, self.changes, journal=True, expected=self.expected,
                              on_staged=(lambda: transaction.checkpoint("STAGED")) if transaction else None)
        if transaction:
            transaction.checkpoint("APPLIED", written=count)
        return count


def plan_install(root, templates, *, force=False, enable_mcp=False):
    plan = Plan(root, {})
    plan.watch(vault_names() | {MANIFEST, "GEMINI.local.md"})
    state, old_schema = load_manifest(root, with_version=True)
    plan.state = state
    missing = list(missing_history(root, state))
    if missing:
        raise ValueError("Missing recorded files: " + ", ".join(missing) + ". Restore from history before setup.")
    changes = plan.changes
    records = state["files"]
    templates = dict(templates)
    active = enable_mcp or state["mcp"]
    if not active and (root / SERVER).is_file() and (root / ".mcp.json").is_file():
        cfg = load_object((root / ".mcp.json").read_text(encoding="utf-8"), ".mcp.json")
        active = SERVICE in cfg.get("mcpServers", {})
    if active:
        templates[SERVER] = standalone_source("local_wiki_mcp.py")
    for name, desired in templates.items():
        path = root / name
        plan.actions[name] = Action.KEEP
        if records.get(name, {}).get("retired") and not path.exists() and ownership(name) == Ownership.USER:
            continue
        if path.exists():
            if not managed(name):
                if ownership(name) == Ownership.USER and not name.endswith(".local.md"):
                    records.setdefault(name, dict(ownership=Ownership.USER, baseline_eligible=False,
                                                  original_sha256=None, installed_sha256=None))
                continue
            existing = path.read_text(encoding="utf-8")
            if name in SETTINGS:
                changes[name] = merge_settings(name, existing, desired, force)
                continue
            old = digest(existing)
            known = old == records.get(name, {}).get("installed_sha256") or old in LEGACY.get(name, ())
            if not force and not known and existing != desired:
                if name == SERVER:
                    raise ValueError(f"Preserved customized {SERVER}. Review it before enabling search.")
                entry = records.setdefault(name, {"installed_sha256": None, "original_sha256": None})
                entry.update(ownership=Ownership.CUSTOM, baseline_eligible=False)
                continue
        changes[name] = desired
    if active:
        configure_search(root, changes)

    updated = []
    for name, text in list(changes.items()):
        path = root / name
        previous = path.read_text(encoding="utf-8") if path.exists() else None
        kind = ownership(name)
        if previous == text:
            plan.actions[name] = Action.KEEP
            del changes[name]
        elif previous is None:
            plan.actions[name] = Action.CREATE
        else:
            updated.append(name)
            plan.actions[name] = Action.MERGE if kind == Ownership.SHARED else Action.UPDATE
        if name.endswith(".local.md"):
            continue
        record = records.get(name, {})
        # Advance ownership only from an unchanged generated revision.
        trusted = previous is None or eligible(record, previous)
        if (not trusted and old_schema == 1 and state["mcp"] and name in SETTINGS
                and record.get("baseline_eligible")):
            before = before_legacy_search(name, previous)
            trusted = before is not None and digest(before) == record["original_sha256"]
        records[name] = dict(ownership=kind, original_sha256=record.get("original_sha256", digest(text)),
                             installed_sha256=digest(text), baseline_eligible=trusted)
    if state.get("installer") != RELEASE or updated or active != state["mcp"]:
        state["history"].append({
            "id": str(uuid.uuid7()), "time": datetime.now(UTC).isoformat(),
            "from": state.get("installer", "unversioned"), "to": RELEASE,
            "updated": sorted(updated), "mcp": active,
        })
    if "installation_id" not in state:
        state["installation_id"] = str(uuid.uuid7())
    state.update(schema=VERSION, installer=RELEASE, python_requires="==3.14.*", mcp=active)
    state["customized"] = sorted(k for k, v in records.items() if v["ownership"] == Ownership.CUSTOM)
    path = root / MANIFEST
    if not path.exists() or path.read_text(encoding="utf-8") != encode(state):
        changes[MANIFEST] = encode(state)
        plan.actions[MANIFEST] = Action.UPDATE if path.exists() else Action.CREATE
    else:
        plan.actions[MANIFEST] = Action.KEEP
    plan.validate()
    return plan


def install(root, templates, **options):
    with installation_lock(root) as transaction:
        plan = plan_install(root, templates, **options)
        transaction.checkpoint("PLANNED", installation_id=plan.state["installation_id"])
        return plan.apply(transaction)
