"""Vault scaffolding (manifest v3), configuration, pre-commit installation, and guarded git writes."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
import json
import os
from pathlib import Path
import sys
from typing import Any

from second_brain import __version__
from second_brain.errors import SecondBrainError
from second_brain.fs import write_bytes_atomic, write_text_atomic
from second_brain.git_context import run_git
from second_brain.paths import (
    PathContainmentError,
    assert_vault_dir_safe,
    assert_vault_writable,
    is_symlink_or_junction,
    resolve_contained_vault_file,
    validate_slug,
)
from second_brain.security import loads_json_safe, scan_secrets
from second_brain.templates import (
    AGENTS_MD_TEMPLATE,
    DECISIONS_MD_TEMPLATE,
    GITIGNORE_TEMPLATE,
    INDEX_MD_TEMPLATE,
    LOG_MD_TEMPLATE,
    MEMORY_MD_TEMPLATE,
    NOW_MD_TEMPLATE,
    render_pre_commit_hook,
)

__all__ = [
    "MANIFEST_SCHEMA_VERSION",
    "SemanticBackend",
    "VAULT_SUBDIRS",
    "VaultConfig",
    "VaultDirtyTargetError",
    "VaultError",
    "VaultInitResult",
    "VaultWriteResult",
    "active_now_relpath",
    "build_v2_manifest_dict",
    "default_vault_plane_files",
    "ensure_vault_dirs",
    "init_vault",
    "install_pre_commit_hook",
    "is_v2_vault",
    "load_vault_config",
    "resolve_active_now_path",
    "write_vault_files",
]

MANIFEST_SCHEMA_VERSION = 3

_GIT_IDENTITY_ERROR_MARKERS: tuple[str, ...] = (
    "author identity unknown",
    "please tell me who you are",
    "unable to auto-detect email address",
    "empty ident name",
    "user.name",
    "user.email",
)


def _unstage_files(repo_root: Path, rel_paths: list[str]) -> None:
    """Unstage *rel_paths* safely, falling back to `git rm --cached` when HEAD is unborn."""
    reset_proc = run_git(repo_root, ["reset", "-q", "--", *rel_paths])
    if reset_proc.returncode != 0:
        run_git(repo_root, ["rm", "--cached", "-f", "-q", "--", *rel_paths])


def _format_initial_commit_warning(stderr: str, stdout: str) -> str:
    """Format an initial-commit warning, hinting about git identity only when Git reports it."""
    detail = stderr.strip() or stdout.strip()
    lowered = detail.lower()
    if any(marker in lowered for marker in _GIT_IDENTITY_ERROR_MARKERS):
        return f"Skipped initial git commit (configure git user.name and user.email): {detail}"
    if detail:
        return f"Skipped initial git commit: {detail}"
    return "Skipped initial git commit (git commit returned a non-zero exit code)."


class SemanticBackend(StrEnum):
    OLLAMA = "ollama"
    OPENAI = "openai"

VAULT_SUBDIRS: tuple[str, ...] = (
    "raw",
    "inbox",
    "wiki/notes",
    "wiki/projects",
    "wiki/people",
    "wiki/playbooks",
    ".second-brain",
)


class VaultError(SecondBrainError):
    """Raised when vault initialization, config loading, or guarded writes fail."""


class VaultDirtyTargetError(VaultError):
    """Raised when a target vault file has uncommitted local edits before an auto-commit write."""


@dataclass(frozen=True, slots=True)
class VaultConfig:
    auto_commit: bool = True
    episodic_decay_days: int = 45
    semantic_enabled: bool = False
    semantic_endpoint: str | None = None
    semantic_model: str | None = None
    semantic_backend: SemanticBackend = SemanticBackend.OLLAMA

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "auto_commit": self.auto_commit,
            "episodic_decay_days": self.episodic_decay_days,
            "semantic_enabled": self.semantic_enabled,
        }
        if self.semantic_endpoint is not None:
            out["semantic_endpoint"] = self.semantic_endpoint
        if self.semantic_model is not None:
            out["semantic_model"] = self.semantic_model
        if self.semantic_enabled or self.semantic_backend != SemanticBackend.OLLAMA:
            out["semantic_backend"] = str(self.semantic_backend)
        return out


@dataclass(frozen=True, slots=True)
class VaultInitResult:
    vault_root: Path
    created_files: tuple[str, ...]
    git_initialized: bool
    initial_commit_created: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VaultWriteResult:
    written_files: tuple[str, ...]
    committed: bool
    commit_sha: str | None


def build_v2_manifest_dict(
    *,
    now_iso: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the canonical v2 Vault manifest (schema v3) dictionary."""
    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA_VERSION,
        "engine_version": __version__,
        "created_at": now_iso or datetime.now(UTC).isoformat(),
        "layout": "v2",
    }
    if extra:
        manifest.update(extra)
    return manifest


def default_vault_plane_files(today: str) -> dict[str, str]:
    """Return the canonical Markdown Plane templates for a v2 Vault."""
    return {
        "now.md": NOW_MD_TEMPLATE.format(today=today),
        "memory.md": MEMORY_MD_TEMPLATE,
        "wiki/index.md": INDEX_MD_TEMPLATE.format(today=today),
        "wiki/log.md": LOG_MD_TEMPLATE.format(today=today, schema=MANIFEST_SCHEMA_VERSION),
        "wiki/decisions.md": DECISIONS_MD_TEMPLATE.format(today=today),
    }


def is_v2_vault(vault_root: Path) -> bool:
    """Return True if *vault_root* contains a valid, symlink-safe v2 manifest (schema 3)."""
    try:
        manifest = resolve_contained_vault_file(vault_root, ".second-brain/manifest.json")
    except PathContainmentError:
        return False
    if not manifest.is_file():
        return False
    try:
        data = loads_json_safe(manifest.read_bytes())
    except (SecondBrainError, OSError):
        return False
    return isinstance(data, dict) and data.get("schema") == MANIFEST_SCHEMA_VERSION


def load_vault_config(vault_root: Path) -> VaultConfig:
    """Load `.second-brain/config.json` from *vault_root*, falling back to safe defaults."""
    cfg_path = resolve_contained_vault_file(vault_root, ".second-brain/config.json")
    if not os.path.lexists(cfg_path):
        return VaultConfig()
    if not cfg_path.is_file():
        raise VaultError(f"Invalid vault config file: {cfg_path}")
    data = loads_json_safe(cfg_path.read_bytes())
    if not isinstance(data, dict):
        raise VaultError("Vault config.json must be a JSON object.")
    auto_commit = data.get("auto_commit", True)
    decay = data.get("episodic_decay_days", 45)
    semantic = data.get("semantic_enabled", False)
    sem_endpoint = data.get("semantic_endpoint")
    sem_model = data.get("semantic_model")
    sem_backend_raw = data.get("semantic_backend", SemanticBackend.OLLAMA.value)
    if (
        not isinstance(auto_commit, bool)
        or isinstance(decay, bool)
        or not isinstance(decay, int)
        or decay < 1
    ):
        raise VaultError("Invalid fields in vault config.json.")
    if not isinstance(semantic, bool):
        raise VaultError("Invalid 'semantic_enabled' field in vault config.json.")
    if sem_endpoint is not None and not isinstance(sem_endpoint, str):
        raise VaultError("Invalid 'semantic_endpoint' field in vault config.json.")
    if sem_model is not None and not isinstance(sem_model, str):
        raise VaultError("Invalid 'semantic_model' field in vault config.json.")
    if not isinstance(sem_backend_raw, str):
        raise VaultError("Invalid 'semantic_backend' field in vault config.json.")
    try:
        sem_backend = SemanticBackend(sem_backend_raw)
    except ValueError as exc:
        raise VaultError("Invalid 'semantic_backend' field in vault config.json.") from exc
    return VaultConfig(
        auto_commit=auto_commit,
        episodic_decay_days=decay,
        semantic_enabled=semantic,
        semantic_endpoint=sem_endpoint,
        semantic_model=sem_model,
        semantic_backend=sem_backend,
    )


def active_now_relpath(project: str | None = None) -> str:
    """Return the vault-relative path for active handoffs (`now.md` or project-scoped)."""
    if project is None:
        return "now.md"
    slug = validate_slug(project)
    return f"wiki/projects/{slug}/now.md"


def resolve_active_now_path(vault_root: Path, project: str | None = None) -> tuple[str, Path]:
    """Return symlink-verified ``(rel_path, abs_path)`` for active focus."""
    rel = active_now_relpath(project)
    candidate = resolve_contained_vault_file(vault_root, rel)
    if not candidate.is_file() and project is not None:
        return ("now.md", resolve_contained_vault_file(vault_root, "now.md"))
    return (rel, candidate)


def ensure_vault_dirs(vault_root: Path) -> None:
    """Create the canonical v2 vault directory planes if absent, rejecting symlinked planes."""
    resolved_root = assert_vault_dir_safe(vault_root)
    validated_dirs = [resolve_contained_vault_file(resolved_root, rel_dir) for rel_dir in VAULT_SUBDIRS]
    for target_dir in validated_dirs:
        target_dir.mkdir(parents=True, exist_ok=True)


def install_pre_commit_hook(vault_root: Path) -> Path | None:
    """Install the generated v2 pre-commit hook into *vault_root* if it is a git repo/worktree."""
    resolved_root = assert_vault_dir_safe(vault_root)
    dot_git = resolved_root / ".git"
    if not os.path.lexists(dot_git):
        return None
    if is_symlink_or_junction(dot_git):
        raise VaultError(f"Refusing to install git hook through symlinked .git: {dot_git}")

    if dot_git.is_dir():
        hook_path = dot_git / "hooks" / "pre-commit"
    else:
        # Git worktree: resolve hook path cleanly via git rev-parse
        proc = run_git(resolved_root, ["rev-parse", "--git-path", "hooks/pre-commit"])
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        raw_hook = Path(proc.stdout.strip())
        hook_path = raw_hook if raw_hook.is_absolute() else (resolved_root / raw_hook)

    if os.path.lexists(hook_path.parent) and is_symlink_or_junction(hook_path.parent):
        raise VaultError(f"Refusing to install git hook through symlinked hooks dir: {hook_path.parent}")
    if os.path.lexists(hook_path) and is_symlink_or_junction(hook_path):
        raise VaultError(f"Refusing to overwrite symlinked git pre-commit hook: {hook_path}")

    write_text_atomic(
        hook_path,
        render_pre_commit_hook(sys.executable),
        prefix=".sb-hook.",
        executable=True,
    )
    return hook_path


def init_vault(
    vault_path: Path,
    *,
    auto_commit: bool = True,
    init_git: bool = True,
) -> VaultInitResult:
    """Scaffold a new Second Brain v2 vault with manifest v3 and optional git + pre-commit hook."""
    if os.path.lexists(vault_path):
        if is_symlink_or_junction(vault_path):
            raise VaultError(f"Vault path must not be a symlink or junction: {vault_path}")
        if not vault_path.is_dir():
            raise VaultError(f"Vault path exists and is not a directory: {vault_path}")
        if is_v2_vault(vault_path):
            raise VaultError(f"Directory is already a Second Brain v2 vault: {vault_path}")
    else:
        vault_path.mkdir(parents=True, exist_ok=True)

    root = assert_vault_dir_safe(vault_path)
    today = date.today().isoformat()
    now_iso = datetime.now(UTC).isoformat()

    manifest = build_v2_manifest_dict(now_iso=now_iso)
    config = VaultConfig(auto_commit=auto_commit)

    files: dict[str, str] = {
        "AGENTS.md": AGENTS_MD_TEMPLATE,
        ".gitignore": GITIGNORE_TEMPLATE,
        **default_vault_plane_files(today),
        "raw/.gitkeep": "",
        "inbox/.gitkeep": "",
        "wiki/notes/.gitkeep": "",
        "wiki/projects/.gitkeep": "",
        "wiki/people/.gitkeep": "",
        "wiki/playbooks/.gitkeep": "",
        ".second-brain/manifest.json": json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        ".second-brain/config.json": json.dumps(config.to_dict(), indent=2, sort_keys=True) + "\n",
    }

    # Validate every Plane directory and planned file BEFORE creating directories or writing disk
    validated_targets = {
        rel_path: resolve_contained_vault_file(root, rel_path)
        for rel_path in files
    }
    ensure_vault_dirs(root)

    created: list[str] = []
    for rel_path, content in files.items():
        target = validated_targets[rel_path]
        if not target.exists():
            write_text_atomic(target, content, prefix=".sb-write.")
            created.append(rel_path)

    warnings: list[str] = []
    git_initialized = False
    initial_commit_created = False

    if init_git:
        dot_git = root / ".git"
        if not os.path.lexists(dot_git):
            init_proc = run_git(root, ["init"])
            if init_proc.returncode != 0:
                warnings.append(f"git init failed: {init_proc.stderr.strip()}")
            else:
                git_initialized = True
        if os.path.lexists(dot_git):
            install_pre_commit_hook(root)
            head_check = run_git(root, ["rev-parse", "--verify", "HEAD"])
            if head_check.returncode != 0 and created:
                add_proc = run_git(root, ["add", "--", *created])
                if add_proc.returncode == 0:
                    commit_proc = run_git(
                        root,
                        ["commit", "-m", "sb(init): initialize Second Brain v2 vault"],
                    )
                    if commit_proc.returncode == 0:
                        initial_commit_created = True
                    else:
                        _unstage_files(root, created)
                        warnings.append(
                            _format_initial_commit_warning(commit_proc.stderr, commit_proc.stdout)
                        )

    return VaultInitResult(
        vault_root=root,
        created_files=tuple(created),
        git_initialized=git_initialized,
        initial_commit_created=initial_commit_created,
        warnings=tuple(warnings),
    )


def write_vault_files(
    vault_root: Path,
    updates: Mapping[str, str],
    *,
    commit_message: str,
    allow_now: bool = True,
) -> VaultWriteResult:
    """Write agent-authored Markdown files with secret scanning and file-scoped auto-commit guards."""
    if not updates:
        raise VaultError("No files specified for vault write.")
    if not commit_message.strip():
        raise VaultError("Commit message must not be empty.")

    resolved_root = assert_vault_dir_safe(vault_root)
    config = load_vault_config(resolved_root)

    # 1. Validate every path & scan every payload BEFORE touching disk
    resolved_targets: list[tuple[str, Path, str]] = []
    for rel_path, content in updates.items():
        target = assert_vault_writable(resolved_root, rel_path, allow_now=allow_now)
        findings = scan_secrets(content)
        if findings:
            summary = ", ".join(f"{f.kind}@L{f.line}" for f in findings[:5])
            raise VaultError(
                f"Refused vault write to {rel_path}: potential secret detected ({summary})."
            )
        norm_rel = target.relative_to(resolved_root).as_posix()
        resolved_targets.append((norm_rel, target, content))

    rel_paths = [item[0] for item in resolved_targets]
    dot_git = resolved_root / ".git"
    if os.path.lexists(dot_git) and is_symlink_or_junction(dot_git):
        raise VaultError(f"Refusing to operate on symlinked .git entry: {dot_git}")
    has_git = os.path.lexists(dot_git)

    # 2. Fail closed if any target file has uncommitted local edits when auto-commit is active
    if has_git and config.auto_commit:
        status = run_git(resolved_root, ["status", "--porcelain", "--", *rel_paths])
        if status.returncode != 0:
            raise VaultError(f"Unable to check git status in vault: {status.stderr.strip()}")
        dirty_lines = [line for line in status.stdout.splitlines() if line.strip()]
        if dirty_lines:
            raise VaultDirtyTargetError(
                "Target vault file(s) have uncommitted local edits; commit or stash them before "
                f"automated write: {'; '.join(dirty_lines)}"
            )

    # Snapshot prior bytes so a failed auto-commit leaves the vault untouched and unstaged
    prior_bytes: dict[Path, bytes | None] = {
        target: (target.read_bytes() if target.is_file() else None)
        for _, target, _ in resolved_targets
    }

    staged = False

    def _rollback_write() -> None:
        if staged:
            _unstage_files(resolved_root, rel_paths)
        for target, prev in prior_bytes.items():
            if prev is None:
                target.unlink(missing_ok=True)
            else:
                write_bytes_atomic(target, prev, prefix=".sb-rb.")

    # 3-4. Unit-of-Work: write files atomically and file-scoped commit (roll back on any error)
    committed = False
    commit_sha: str | None = None
    with ExitStack() as stack:
        stack.callback(_rollback_write)
        for _, target, content in resolved_targets:
            write_text_atomic(target, content, prefix=".sb-write.")

        if has_git and config.auto_commit:
            staged = True
            add_proc = run_git(resolved_root, ["add", "--", *rel_paths])
            if add_proc.returncode != 0:
                raise VaultError(f"git add failed for vault write: {add_proc.stderr.strip()}")
            commit_proc = run_git(
                resolved_root,
                ["commit", "--only", "-m", commit_message, "--", *rel_paths],
            )
            if commit_proc.returncode != 0:
                diff_check = run_git(resolved_root, ["diff", "--cached", "--quiet", "--", *rel_paths])
                if diff_check.returncode == 0:
                    stack.pop_all()
                    return VaultWriteResult(
                        written_files=tuple(rel_paths),
                        committed=False,
                        commit_sha=None,
                    )
                detail = (
                    commit_proc.stderr.strip()
                    or commit_proc.stdout.strip()
                    or f"exit code {commit_proc.returncode}"
                )
                raise VaultError(f"git commit failed for vault write: {detail}")
            committed = True
            sha_proc = run_git(resolved_root, ["rev-parse", "--short", "HEAD"])
            if sha_proc.returncode == 0:
                commit_sha = sha_proc.stdout.strip()
        stack.pop_all()

    return VaultWriteResult(
        written_files=tuple(rel_paths),
        committed=committed,
        commit_sha=commit_sha,
    )
