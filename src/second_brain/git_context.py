"""Single hardened git subprocess and read-only repository/staleness query seam."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any

from second_brain.paths import find_git_root
from second_brain.security import scrubbed_env

__all__ = [
    "RepoStatus",
    "StalenessReport",
    "StalenessStatus",
    "check_paths_staleness",
    "inspect_repo",
    "is_safe_git_ref",
    "match_repo_paths",
    "recent_commits_since",
    "run_git",
]


class StalenessStatus(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNVERIFIED = "unverified"
    UNKNOWN = "unknown"


# Safe git ref / commit SHA pattern: rejects leading '-', whitespace, control chars, and '..'
_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]{0,127}$")


@dataclass(frozen=True, slots=True)
class RepoStatus:
    repo_root: Path
    is_worktree: bool
    branch: str
    head_sha: str | None
    dirty_files: tuple[str, ...]
    recent_commits: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "branch": self.branch,
            "head_sha": self.head_sha,
            "is_worktree": self.is_worktree,
            "dirty_count": len(self.dirty_files),
            "dirty_sample": list(self.dirty_files[:10]),
            "recent_commits": list(self.recent_commits),
        }


@dataclass(frozen=True, slots=True)
class StalenessReport:
    status: StalenessStatus
    verified_commit: str | None
    commits_since: int
    recent_changes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": str(self.status),
            "verified_commit": self.verified_commit,
            "commits_since": self.commits_since,
            "recent_changes": list(self.recent_changes),
        }


def is_safe_git_ref(ref: str) -> bool:
    """Return True if *ref* is safe to pass as a git revision (no flag injection or range syntax)."""
    if not ref or ref.startswith("-") or ".." in ref or ref.endswith("."):
        return False
    return bool(_SAFE_GIT_REF_RE.match(ref))


def run_git(
    cwd: Path,
    args: Sequence[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    """Run git in *cwd* with a secret-scrubbed environment, detached stdin, and timeout."""
    cmd = ["git", *args]
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=scrubbed_env({"GIT_TERMINAL_PROMPT": "0"}),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=124,
            stdout="",
            stderr=f"git timed out after {timeout}s: {exc}",
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=127,
            stdout="",
            stderr=f"git executable not found on PATH: {exc}",
        )


def inspect_repo(path: Path, *, max_commits: int = 5) -> RepoStatus | None:
    """Inspect git branch, HEAD SHA, dirty files, and recent commits for *path*."""
    git_info = find_git_root(path)
    if git_info is None:
        return None
    repo_root, is_worktree = git_info

    branch_proc = run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else "(unborn)"

    sha_proc = run_git(repo_root, ["rev-parse", "--short", "HEAD"])
    head_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else None

    status_proc = run_git(repo_root, ["-c", "core.quotepath=false", "status", "--porcelain"])
    dirty: list[str] = []
    if status_proc.returncode == 0:
        for line in status_proc.stdout.splitlines():
            if line.strip():
                dirty.append(line.rstrip("\r\n"))

    commits: list[str] = []
    if head_sha is not None and max_commits > 0:
        log_proc = run_git(repo_root, ["log", f"-n{max_commits}", "--oneline"])
        if log_proc.returncode == 0:
            commits = [line.strip() for line in log_proc.stdout.splitlines() if line.strip()]

    return RepoStatus(
        repo_root=repo_root,
        is_worktree=is_worktree,
        branch=branch,
        head_sha=head_sha,
        dirty_files=tuple(dirty[:50]),
        recent_commits=tuple(commits),
    )


def recent_commits_since(
    path: Path | None,
    *,
    days: int = 7,
    limit: int = 40,
) -> tuple[str, ...]:
    """Return oneline commits from the last *days* days for the git checkout containing *path*."""
    if path is None:
        return ()
    git_info = find_git_root(path)
    if git_info is None:
        return ()
    repo_root, _ = git_info
    proc = run_git(
        repo_root,
        ["log", f"--since={max(1, days)} days ago", "--oneline", "-n", str(max(1, limit))],
    )
    if proc.returncode != 0:
        return ()
    return tuple(line.strip() for line in proc.stdout.splitlines() if line.strip())


def _normalize_rel_posix(raw: str) -> str:
    cleaned = raw.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _to_git_glob_pathspec(pattern: str) -> str:
    norm = _normalize_rel_posix(pattern)
    if norm.endswith("/"):
        norm = norm + "**"
    return f":(glob){norm}"


def match_repo_paths(
    query_paths: Sequence[str],
    frontmatter_patterns: Sequence[str],
) -> list[str]:
    """Return subset of *query_paths* that match any glob or exact pattern in *frontmatter_patterns*."""
    norm_patterns = [_normalize_rel_posix(p) for p in frontmatter_patterns if p.strip()]
    if not norm_patterns:
        return []

    matched: list[str] = []
    for raw_q in query_paths:
        q = _normalize_rel_posix(raw_q)
        if not q:
            continue
        q_posix = PurePosixPath(q)
        hit = False
        for pat in norm_patterns:
            if q == pat:
                hit = True
                break
            if pat.endswith("/") and q.startswith(pat):
                hit = True
                break
            effective_pat = (pat + "**") if pat.endswith("/") else pat
            try:
                if q_posix.full_match(effective_pat):
                    hit = True
                    break
            except ValueError:
                pass
        if hit and q not in matched:
            matched.append(q)
    return matched


def check_paths_staleness(
    repo_root: Path | None,
    *,
    verified_commit: str | None,
    patterns: Sequence[str],
    matched_files: Sequence[str] = (),
) -> StalenessReport:
    """Check whether git history has modified matched paths since *verified_commit*."""
    if not verified_commit:
        return StalenessReport(
            status=StalenessStatus.UNVERIFIED,
            verified_commit=None,
            commits_since=0,
            recent_changes=(),
        )
    if repo_root is None or not is_safe_git_ref(verified_commit):
        return StalenessReport(
            status=StalenessStatus.UNKNOWN,
            verified_commit=verified_commit,
            commits_since=0,
            recent_changes=(),
        )

    verify_proc = run_git(repo_root, ["rev-parse", "--verify", f"{verified_commit}^{{commit}}"])
    if verify_proc.returncode != 0:
        return StalenessReport(
            status=StalenessStatus.UNKNOWN,
            verified_commit=verified_commit,
            commits_since=0,
            recent_changes=(),
        )

    pathspecs = (
        [_normalize_rel_posix(p) for p in matched_files if p.strip()]
        if matched_files
        else [_to_git_glob_pathspec(p) for p in patterns if p.strip()]
    )
    if not pathspecs:
        return StalenessReport(
            status=StalenessStatus.FRESH,
            verified_commit=verified_commit,
            commits_since=0,
            recent_changes=(),
        )
    cmd = ["log", f"{verified_commit}..HEAD", "--oneline", "--", *pathspecs]

    log_proc = run_git(repo_root, cmd)
    if log_proc.returncode != 0:
        return StalenessReport(
            status=StalenessStatus.UNKNOWN,
            verified_commit=verified_commit,
            commits_since=0,
            recent_changes=(),
        )

    lines = [line.strip() for line in log_proc.stdout.splitlines() if line.strip()]
    if not lines:
        return StalenessReport(
            status=StalenessStatus.FRESH,
            verified_commit=verified_commit,
            commits_since=0,
            recent_changes=(),
        )
    return StalenessReport(
        status=StalenessStatus.STALE,
        verified_commit=verified_commit,
        commits_since=len(lines),
        recent_changes=tuple(lines[:5]),
    )
