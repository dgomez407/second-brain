"""Private machine-local registry (~/.second-brain/registry.json) with atomic locking."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import time
from types import MappingProxyType
from typing import Any

from second_brain.errors import SecondBrainError
from second_brain.fs import write_text_atomic
from second_brain.paths import (
    PathContainmentError,
    find_git_root,
    is_symlink_or_junction,
    normalize_user_path,
    path_match_key,
    slugify,
    validate_slug,
)
from second_brain.security import (
    check_private_storage,
    ensure_private_dir,
    is_regular_non_hardlinked_file,
    loads_json_safe,
)

__all__ = [
    "AttachmentRecord",
    "Registry",
    "RegistryError",
    "RegistryState",
    "ResolvedWorkspace",
    "VaultRecord",
    "default_home_dir",
]

REGISTRY_SCHEMA_VERSION = 2
_LOCK_TIMEOUT_SECONDS = 3.0
_LOCK_STALE_SECONDS = 30.0


class RegistryError(SecondBrainError):
    """Raised when registry state, lookups, or mutations fail validation."""


@dataclass(frozen=True, slots=True)
class VaultRecord:
    alias: str
    path: Path
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "path": str(self.path),
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class AttachmentRecord:
    repo_path: Path
    vault: str
    project: str | None
    auto_capture: bool
    attached_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_path": str(self.repo_path),
            "vault": self.vault,
            "project": self.project,
            "auto_capture": self.auto_capture,
            "attached_at": self.attached_at,
        }


@dataclass(frozen=True, slots=True)
class RegistryState:
    version: int
    default_vault: str | None
    vaults: Mapping[str, VaultRecord]
    attachments: Mapping[str, AttachmentRecord]

    def __post_init__(self) -> None:
        if not isinstance(self.vaults, MappingProxyType):
            object.__setattr__(self, "vaults", MappingProxyType(dict(self.vaults)))
        if not isinstance(self.attachments, MappingProxyType):
            object.__setattr__(self, "attachments", MappingProxyType(dict(self.attachments)))

    def match_workspace(self, start_path: Path) -> ResolvedWorkspace | None:
        """Resolve *start_path* against this in-memory snapshot, respecting git checkout boundaries."""
        if not self.attachments:
            return None
        resolved = start_path.resolve()
        current = resolved if resolved.is_dir() else resolved.parent
        git_info = find_git_root(current)
        boundary = git_info[0] if git_info is not None else None
        is_worktree = git_info[1] if git_info is not None else False

        for directory in (current, *current.parents):
            key = path_match_key(directory)
            if key in self.attachments:
                att = self.attachments[key]
                vault = self.vaults[att.vault]
                return ResolvedWorkspace(
                    attachment=att,
                    vault=vault,
                    matched_root=directory,
                    is_worktree=is_worktree and directory == boundary,
                )
            if boundary is not None and directory == boundary:
                break
        return None

    def match_vault(self, candidate: Path) -> VaultRecord | None:
        """Return the deepest registered vault containing *candidate* (case-folded on Windows)."""
        cand_key = path_match_key(candidate)
        best: tuple[int, VaultRecord] | None = None
        for vault in self.vaults.values():
            v_key = path_match_key(vault.path)
            prefix = v_key if v_key.endswith(os.sep) else (v_key + os.sep)
            if (cand_key == v_key or cand_key.startswith(prefix)) and (
                best is None or len(v_key) > best[0]
            ):
                best = (len(v_key), vault)
        return best[1] if best is not None else None

    def match_workspace_or_vault(
        self,
        candidate: Path,
    ) -> tuple[ResolvedWorkspace | None, VaultRecord | None]:
        """Check workspace attachment first, then direct vault containment, in one snapshot."""
        ws = self.match_workspace(candidate)
        if ws is not None:
            return (ws, ws.vault)
        return (None, self.match_vault(candidate))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "default_vault": self.default_vault,
            "vaults": {alias: rec.to_dict() for alias, rec in sorted(self.vaults.items())},
            "attachments": {key: rec.to_dict() for key, rec in sorted(self.attachments.items())},
        }


@dataclass(frozen=True, slots=True)
class ResolvedWorkspace:
    attachment: AttachmentRecord
    vault: VaultRecord
    matched_root: Path
    is_worktree: bool


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def default_home_dir() -> Path:
    """Return the private Second Brain state directory (`~/.second-brain` or `SECOND_BRAIN_HOME`)."""
    override = os.environ.get("SECOND_BRAIN_HOME", "").strip()
    if override:
        return normalize_user_path(override)
    return Path.home().resolve() / ".second-brain"


class Registry:
    """Atomic, ACL-verified manager for `~/.second-brain/registry.json`."""

    def __init__(self, home_dir: Path | None = None) -> None:
        raw_home = home_dir if home_dir is not None else default_home_dir()
        # Keep the leaf directory unresolved so ACL/symlink checks detect a symlinked home_dir
        self.home_dir = raw_home.parent.resolve() / raw_home.name if raw_home.name else raw_home
        self.registry_path = self.home_dir / "registry.json"
        self._lock_path = self.home_dir / ".registry.lock"

    @contextmanager
    def _locked(self) -> Iterator[None]:
        ensure_private_dir(self.home_dir)
        deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
        fd: int | None = None
        while fd is None:
            try:
                fd = os.open(
                    self._lock_path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
                try:
                    os.write(fd, f"{os.getpid()}\n".encode("ascii"))
                except BaseException:
                    os.close(fd)
                    self._lock_path.unlink(missing_ok=True)
                    raise
                else:
                    os.close(fd)
            except FileExistsError:
                try:
                    age = time.time() - self._lock_path.stat().st_mtime
                    if age > _LOCK_STALE_SECONDS:
                        self._lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise RegistryError(
                        f"Timed out waiting for registry lock: {self._lock_path}"
                    ) from None
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                self._lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _empty_state(self) -> RegistryState:
        return RegistryState(
            version=REGISTRY_SCHEMA_VERSION,
            default_vault=None,
            vaults={},
            attachments={},
        )

    def _parse_state(self, data: Any) -> RegistryState:
        if not isinstance(data, dict):
            raise RegistryError("Registry root must be a JSON object.")
        if data.get("version") != REGISTRY_SCHEMA_VERSION:
            raise RegistryError(
                f"Unsupported registry schema version: {data.get('version')!r} (expected {REGISTRY_SCHEMA_VERSION})."
            )

        raw_vaults = data.get("vaults")
        raw_attachments = data.get("attachments")
        default_vault = data.get("default_vault")
        if not isinstance(raw_vaults, dict) or not isinstance(raw_attachments, dict):
            raise RegistryError("Registry 'vaults' and 'attachments' must be JSON objects.")
        if default_vault is not None and not isinstance(default_vault, str):
            raise RegistryError("Registry 'default_vault' must be a string or null.")

        vaults: dict[str, VaultRecord] = {}
        for alias, entry in raw_vaults.items():
            if not isinstance(alias, str) or not isinstance(entry, dict):
                raise RegistryError(f"Invalid vault entry for {alias!r}.")
            validate_slug(alias)
            raw_path = entry.get("path")
            created_at = entry.get("created_at", "")
            if not isinstance(raw_path, str) or not isinstance(created_at, str):
                raise RegistryError(f"Invalid vault fields for {alias!r}.")
            vaults[alias] = VaultRecord(
                alias=alias,
                path=normalize_user_path(raw_path),
                created_at=created_at,
            )

        if default_vault is not None and default_vault not in vaults:
            raise RegistryError(f"Default vault {default_vault!r} is not registered.")

        attachments: dict[str, AttachmentRecord] = {}
        for key, entry in raw_attachments.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                raise RegistryError(f"Invalid attachment entry for {key!r}.")
            raw_repo = entry.get("repo_path")
            vault_alias = entry.get("vault")
            project = entry.get("project")
            auto_capture = entry.get("auto_capture", False)
            attached_at = entry.get("attached_at", "")
            if (
                not isinstance(raw_repo, str)
                or not isinstance(vault_alias, str)
                or (project is not None and not isinstance(project, str))
                or not isinstance(auto_capture, bool)
                or not isinstance(attached_at, str)
            ):
                raise RegistryError(f"Malformed attachment entry for {key!r}.")
            if vault_alias not in vaults:
                raise RegistryError(
                    f"Attachment {raw_repo!r} references unknown vault alias {vault_alias!r}."
                )
            if project is not None:
                validate_slug(project)
            attachments[key] = AttachmentRecord(
                repo_path=normalize_user_path(raw_repo),
                vault=vault_alias,
                project=project,
                auto_capture=auto_capture,
                attached_at=attached_at,
            )

        return RegistryState(
            version=REGISTRY_SCHEMA_VERSION,
            default_vault=default_vault,
            vaults=vaults,
            attachments=attachments,
        )

    def load(self) -> RegistryState:
        """Load registry state read-only without mutating disk."""
        if not os.path.lexists(self.home_dir):
            return self._empty_state()
        check_private_storage(self.home_dir)
        if not os.path.lexists(self.registry_path):
            return self._empty_state()
        if not is_regular_non_hardlinked_file(self.registry_path):
            raise RegistryError(f"Invalid registry file path: {self.registry_path}")
        check_private_storage(self.registry_path)
        data = loads_json_safe(self.registry_path.read_bytes())
        return self._parse_state(data)

    def _save_state(self, state: RegistryState) -> None:
        ensure_private_dir(self.home_dir)
        payload = json.dumps(state.to_dict(), indent=2, sort_keys=True) + "\n"
        write_text_atomic(self.registry_path, payload, prefix=".registry.", private=True)

    def check_vault_alias_available(
        self,
        vault_path: Path,
        *,
        alias: str | None = None,
    ) -> None:
        """Read-only pre-check ensuring *alias* (explicit or derived) will not collide on register."""
        resolved = vault_path.resolve()
        target_key = path_match_key(resolved)
        state = self.load()

        if alias is None:
            # If path is already registered under any alias, register_vault will reuse it cleanly
            for existing in state.vaults.values():
                if path_match_key(existing.path) == target_key:
                    return
            chosen = slugify(resolved.name, fallback="vault")
        else:
            chosen = validate_slug(alias)

        existing_by_alias = state.vaults.get(chosen)
        if existing_by_alias is not None and path_match_key(existing_by_alias.path) != target_key:
            raise RegistryError(
                f"Vault alias {chosen!r} is already registered to {existing_by_alias.path}."
            )

    def register_vault(
        self,
        vault_path: Path,
        *,
        alias: str | None = None,
        set_default: bool = False,
    ) -> VaultRecord:
        """Register or update a vault directory by alias."""
        resolved = vault_path.resolve()
        if is_symlink_or_junction(vault_path) or not resolved.is_dir():
            raise RegistryError(f"Vault path must be an existing directory (not symlink): {vault_path}")

        chosen_alias = validate_slug(alias) if alias is not None else slugify(resolved.name, fallback="vault")

        with self._locked():
            state = self.load()
            if alias is None:
                target_key = path_match_key(resolved)
                for existing_rec in state.vaults.values():
                    if path_match_key(existing_rec.path) == target_key:
                        if set_default and state.default_vault != existing_rec.alias:
                            new_state = RegistryState(
                                version=REGISTRY_SCHEMA_VERSION,
                                default_vault=existing_rec.alias,
                                vaults=state.vaults,
                                attachments=state.attachments,
                            )
                            self._save_state(new_state)
                        return existing_rec

            vaults = dict(state.vaults)
            existing = vaults.get(chosen_alias)
            if existing is not None and path_match_key(existing.path) != path_match_key(resolved):
                raise RegistryError(
                    f"Vault alias {chosen_alias!r} is already registered to {existing.path}."
                )
            record = VaultRecord(
                alias=chosen_alias,
                path=resolved,
                created_at=existing.created_at if existing else _utc_now(),
            )
            vaults[chosen_alias] = record
            default_vault = state.default_vault
            if set_default or default_vault is None:
                default_vault = chosen_alias
            new_state = RegistryState(
                version=REGISTRY_SCHEMA_VERSION,
                default_vault=default_vault,
                vaults=vaults,
                attachments=state.attachments,
            )
            self._save_state(new_state)
            return record

    def _resolve_vault_selector(self, state: RegistryState, selector: str) -> tuple[VaultRecord, bool]:
        """Resolve a `--vault` argument as either a registered alias or an existing vault path."""
        if selector in state.vaults:
            return (state.vaults[selector], False)

        try:
            cand = normalize_user_path(selector)
        except PathContainmentError as exc:
            raise RegistryError(f"Unknown vault alias and invalid path: {selector!r}") from exc

        if cand.exists() and cand.is_dir():
            if is_symlink_or_junction(cand):
                raise RegistryError(f"Vault path must not be a symlink or junction: {cand}")
            resolved = cand.resolve()
            target_key = path_match_key(resolved)
            for existing in state.vaults.values():
                if path_match_key(existing.path) == target_key:
                    return (existing, False)
            alias = _unique_alias(slugify(resolved.name, fallback="vault"), set(state.vaults))
            return (VaultRecord(alias=alias, path=resolved, created_at=_utc_now()), True)

        raise RegistryError(
            f"Vault {selector!r} is neither a registered alias nor an existing directory."
        )

    def attach(
        self,
        repo_path: Path,
        *,
        vault_selector: str,
        project: str | None = None,
        auto_capture: bool = False,
    ) -> tuple[AttachmentRecord, VaultRecord]:
        """Deterministically attach a code repository or worktree to a vault."""
        if is_symlink_or_junction(repo_path) or not repo_path.exists() or not repo_path.is_dir():
            raise RegistryError(
                f"Workspace path must be an existing directory (not symlink): {repo_path}"
            )
        resolved_repo = repo_path.resolve()
        if project is not None:
            validate_slug(project)

        with self._locked():
            state = self.load()
            vault_rec, needs_reg = self._resolve_vault_selector(state, vault_selector)

            if path_match_key(resolved_repo) == path_match_key(vault_rec.path):
                raise RegistryError("Cannot attach a vault directory to itself as a workspace.")

            vaults = dict(state.vaults)
            default_vault = state.default_vault
            if needs_reg:
                vaults[vault_rec.alias] = vault_rec
                if default_vault is None:
                    default_vault = vault_rec.alias

            key = path_match_key(resolved_repo)
            attachments = dict(state.attachments)
            record = AttachmentRecord(
                repo_path=resolved_repo,
                vault=vault_rec.alias,
                project=project,
                auto_capture=auto_capture,
                attached_at=_utc_now(),
            )
            attachments[key] = record
            new_state = RegistryState(
                version=REGISTRY_SCHEMA_VERSION,
                default_vault=default_vault,
                vaults=vaults,
                attachments=attachments,
            )
            self._save_state(new_state)
            return (record, vault_rec)

    def detach(self, repo_path: Path) -> AttachmentRecord:
        """Remove a workspace mapping from the registry without touching vault notes."""
        key = path_match_key(repo_path)
        with self._locked():
            state = self.load()
            if key not in state.attachments:
                raise RegistryError(f"Workspace is not attached: {repo_path.resolve()}")
            attachments = dict(state.attachments)
            removed = attachments.pop(key)
            new_state = RegistryState(
                version=REGISTRY_SCHEMA_VERSION,
                default_vault=state.default_vault,
                vaults=state.vaults,
                attachments=attachments,
            )
            self._save_state(new_state)
            return removed

    def resolve_workspace(self, start_path: Path) -> ResolvedWorkspace | None:
        """Resolve *start_path* to an attached vault, respecting git checkout boundaries."""
        return self.load().match_workspace(start_path)


def _unique_alias(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    for idx in range(2, 1000):
        candidate = f"{base[:58]}-{idx}"
        if candidate not in taken:
            return validate_slug(candidate)
    raise RegistryError(f"Unable to allocate unique alias for {base!r}.")
