"""Deterministic read-only consolidation digest (zero raw SQLite or git subprocess calls)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from second_brain.episodic import EpisodicEntry, list_recent_episodic
from second_brain.errors import UsageError
from second_brain.git_context import StalenessStatus, check_paths_staleness, recent_commits_since
from second_brain.indexer import VaultIndex
from second_brain.paths import assert_vault_dir_safe

if TYPE_CHECKING:
    from second_brain.workspace import ResolvedTarget

__all__ = [
    "ConsolidationDigest",
    "StaleNoteItem",
    "build_consolidation_digest_for_target",
    "validate_consolidation_days",
]


def validate_consolidation_days(days: int) -> int:
    """Validate the consolidation lookback window (`1 <= days <= 365`) in one place."""
    if isinstance(days, bool) or not (1 <= days <= 365):
        raise UsageError("--days must be between 1 and 365.")
    return days


@dataclass(frozen=True, slots=True)
class StaleNoteItem:
    rel_path: str
    title: str
    verified_commit: str
    commits_since: int
    recent_changes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.rel_path,
            "title": self.title,
            "verified_commit": self.verified_commit,
            "commits_since": self.commits_since,
            "recent_changes": list(self.recent_changes),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsolidationDigest:
    vault_alias: str
    vault_root: Path
    workspace_root: Path | None
    days: int
    generated_at: str
    episodic_entries: tuple[EpisodicEntry, ...]
    touched_files: tuple[str, ...]
    git_commits: tuple[str, ...]
    inbox_notes: tuple[str, ...]
    stale_notes: tuple[StaleNoteItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "vault": self.vault_alias,
            "vault_root": str(self.vault_root),
            "workspace": str(self.workspace_root) if self.workspace_root else None,
            "days": self.days,
            "generated_at": self.generated_at,
            "counts": {
                "episodic": len(self.episodic_entries),
                "touched_files": len(self.touched_files),
                "git_commits": len(self.git_commits),
                "inbox_notes": len(self.inbox_notes),
                "stale_notes": len(self.stale_notes),
            },
            "touched_files": list(self.touched_files),
            "git_commits": list(self.git_commits),
            "inbox_notes": list(self.inbox_notes),
            "stale_notes": [item.to_dict() for item in self.stale_notes],
            "episodic": [entry.to_dict() for entry in self.episodic_entries],
        }

    def to_markdown(self) -> str:
        lines = [
            f"# Second Brain Consolidation Digest (`{self.vault_alias}`, last {self.days}d)",
            f"> Generated {self.generated_at} (read-only digest; review before promoting to `wiki/`)",
            "",
        ]
        if self.workspace_root:
            lines.append(f"- **Workspace:** `{self.workspace_root}`")
        lines.append(
            f"- **Summary:** {len(self.episodic_entries)} episodic breadcrumb(s), "
            f"{len(self.git_commits)} git commit(s), {len(self.inbox_notes)} inbox note(s), "
            f"{len(self.stale_notes)} stale path-anchored note(s)."
        )

        lines.append("\n## 1. Stale Path-Anchored Notes (Refresh Candidates)")
        if not self.stale_notes:
            lines.append("- None detected.")
        else:
            for item in self.stale_notes:
                lines.append(
                    f"- `{item.rel_path}` (**{item.title}**) — {item.commits_since} commit(s) "
                    f"since `{item.verified_commit}`"
                )
                for change in item.recent_changes[:3]:
                    lines.append(f"  - `{change}`")

        lines.append("\n## 2. Uncompiled Inbox Notes (Promotion Candidates)")
        if not self.inbox_notes:
            lines.append("- Inbox is clean.")
        else:
            for rel in self.inbox_notes:
                lines.append(f"- `{rel}`")

        lines.append("\n## 3. Recent Repo Commits")
        if not self.git_commits:
            lines.append("- No commits found in window (or no attached git repo).")
        else:
            for commit in self.git_commits[:20]:
                lines.append(f"- `{commit}`")

        lines.append("\n## 4. Episodic Session Breadcrumbs")
        if not self.episodic_entries:
            lines.append("- No episodic entries recorded in window.")
        else:
            if self.touched_files:
                lines.append(
                    "- **Frequently edited files:** "
                    + ", ".join(f"`{f}`" for f in self.touched_files[:15])
                )
            for entry in self.episodic_entries[:25]:
                lines.append(f"- [{entry.kind}] {entry.summary}")

        return "\n".join(lines) + "\n"


def _find_stale_notes(
    index: VaultIndex,
    *,
    repo_root: Path | None,
    repo_alias: str | None,
) -> tuple[StaleNoteItem, ...]:
    if repo_root is None:
        return ()
    effective_alias = repo_alias or repo_root.name

    stale: list[StaleNoteItem] = []
    for doc in index.list_path_anchored(repo_alias=effective_alias, sync=True):
        report = check_paths_staleness(
            repo_root,
            verified_commit=doc.commit_sha,
            patterns=doc.paths,
        )
        if report.status == StalenessStatus.STALE:
            stale.append(
                StaleNoteItem(
                    rel_path=doc.rel_path,
                    title=doc.title,
                    verified_commit=doc.commit_sha,
                    commits_since=report.commits_since,
                    recent_changes=report.recent_changes,
                )
            )
    return tuple(stale)


def _build_consolidation_digest(
    vault_root: Path,
    *,
    vault_alias: str,
    workspace_root: Path | None = None,
    repo_root: Path | None = None,
    repo_alias: str | None = None,
    days: int = 7,
    now: datetime | None = None,
) -> ConsolidationDigest:
    """Build a deterministic read-only consolidation digest for human/skill promotion review."""
    validate_consolidation_days(days)
    resolved_vault = assert_vault_dir_safe(vault_root)
    resolved_ws = workspace_root.resolve() if workspace_root is not None else None
    ws_filter = str(resolved_ws) if resolved_ws is not None else None

    index = VaultIndex(resolved_vault)
    episodic = list_recent_episodic(resolved_vault, days=days, workspace=ws_filter, now=now)
    touched: list[str] = []
    seen_files: set[str] = set()
    for entry in episodic:
        for fpath in entry.files:
            if fpath not in seen_files:
                seen_files.add(fpath)
                touched.append(fpath)

    git_target = repo_root if repo_root is not None else resolved_ws
    return ConsolidationDigest(
        vault_alias=vault_alias,
        vault_root=resolved_vault,
        workspace_root=resolved_ws,
        days=days,
        generated_at=(now or datetime.now(UTC)).isoformat(),
        episodic_entries=tuple(episodic),
        touched_files=tuple(touched),
        git_commits=recent_commits_since(git_target, days=days),
        inbox_notes=index.list_inbox(),
        stale_notes=_find_stale_notes(
            index,
            repo_root=repo_root,
            repo_alias=repo_alias,
        ),
    )


def build_consolidation_digest_for_target(
    target: ResolvedTarget,
    *,
    days: int = 7,
    now: datetime | None = None,
) -> ConsolidationDigest:
    """Build a consolidation digest using the canonical `ResolvedTarget` anchor."""
    return _build_consolidation_digest(
        target.vault_root,
        vault_alias=target.vault_alias,
        workspace_root=target.workspace_path,
        repo_root=target.repo_root,
        repo_alias=target.effective_repo_alias,
        days=days,
        now=now,
    )
