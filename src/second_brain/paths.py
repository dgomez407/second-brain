"""Centralized path containment, Windows/MSYS2 normalization, and vault protection policy."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
import tempfile
import unicodedata

from second_brain.errors import SecondBrainError

__all__ = [
    "PathContainmentError",
    "VAULT_PROTECTED_DIRS",
    "VAULT_PROTECTED_EXACT",
    "assert_no_symlink_ancestors",
    "assert_vault_dir_safe",
    "assert_vault_writable",
    "find_git_root",
    "is_protected_vault_path",
    "is_raw_path",
    "is_symlink_or_junction",
    "normalize_user_path",
    "path_is_lexically_inside",
    "path_match_key",
    "reject_unsafe_raw_path",
    "resolve_contained",
    "resolve_contained_vault_file",
    "slugify",
    "validate_markdown_filename",
    "validate_slug",
]


class PathContainmentError(SecondBrainError):
    """Raised when a path violates containment, normalization, or vault boundaries."""


VAULT_PROTECTED_EXACT: frozenset[str] = frozenset(
    {
        "agents.md",
        "agents.local.md",
        "gemini.md",
        "gemini.local.md",
        "claude.md",
        "claude.local.md",
        "memory.md",
        ".geminiignore",
        ".gitignore",
        ".mcp.json",
    }
)

VAULT_PROTECTED_DIRS: tuple[str, ...] = (
    "raw/",
    ".git/",
    ".second-brain/",
    ".agents/",
    ".gemini/",
    ".claude/",
    ".github/",
    ".cursor/",
    ".windsurf/",
    ".vscode/",
    "rules/",
    "skills/",
)

_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_MSYS_DRIVE_RE = re.compile(r"^/([a-zA-Z])(?:/(.*))?$")
_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_MD_FILENAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?\.md$")


def is_symlink_or_junction(path: Path) -> bool:
    """Return True if *path* is a symlink or a Windows NTFS junction."""
    return path.is_symlink() or path.is_junction()


def _exempt_os_ancestors(candidate: Path, stop_at: Path | None) -> set[str]:
    """Return normcased lexical ancestor directories above the security inspection anchor."""
    exempt: set[str] = set()
    cand_norm = os.path.normcase(str(candidate))

    def _add_anchor_chain(anchor: Path) -> None:
        for base in (Path(os.path.abspath(str(anchor))), anchor.resolve()):
            base_norm = os.path.normcase(str(base))
            if cand_norm == base_norm:
                continue
            prefix = base_norm if base_norm.endswith(os.sep) else (base_norm + os.sep)
            if cand_norm.startswith(prefix):
                for anc in (base, *base.parents):
                    exempt.add(os.path.normcase(str(anc)))

    if stop_at is not None:
        _add_anchor_chain(stop_at.expanduser())
        if exempt:
            return exempt

    # External targets: exempt OS-managed ancestor chains (e.g., macOS /var -> /private/var,
    # /tmp -> /private/tmp, Linux /home -> /var/home) when candidate sits strictly inside them.
    for os_anchor in (Path(tempfile.gettempdir()), Path.home(), Path.cwd()):
        try:
            _add_anchor_chain(os_anchor)
        except OSError:
            continue
    if sys.platform == "darwin":
        for mac_root in (Path("/tmp"), Path("/var"), Path("/etc")):
            _add_anchor_chain(mac_root)
    return exempt


def assert_no_symlink_ancestors(
    target: Path,
    *,
    stop_at: Path | None = None,
    check_target: bool = True,
    label: str = "Path",
) -> None:
    """Reject symlink/junction ancestors (and optionally *target* itself) without dereferencing.

    When *stop_at* is provided and *target* sits lexically inside it, inspection starts immediately
    beneath *stop_at* (avoiding false positives from OS root symlinks like macOS ``/var``).
    Otherwise inspection walks every component below trusted OS roots (tempdir, home, cwd) with no
    arbitrary depth cap.
    """
    cand = Path(os.path.abspath(str(target.expanduser())))
    exempt = _exempt_os_ancestors(cand, stop_at)
    chain = (*reversed(cand.parents), cand) if check_target else tuple(reversed(cand.parents))
    for cur in chain:
        if cur == cur.parent:
            continue
        if os.path.normcase(str(cur)) in exempt:
            continue
        if os.path.lexists(cur) and is_symlink_or_junction(cur):
            raise PathContainmentError(f"{label} must not traverse a symlink or junction: {cur}")


def reject_unsafe_raw_path(raw: str) -> str:
    """Pre-syscall validation rejecting UNC, device prefixes, control chars, ADS, and reserved names."""
    if not isinstance(raw, str):
        raise PathContainmentError("Path must be a string.")
    if not raw or not raw.strip():
        raise PathContainmentError("Path must not be empty or whitespace.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise PathContainmentError("Path contains control characters or null bytes.")

    if raw.startswith(("\\\\", "//", "\\/", "/\\", "\\??\\")):
        raise PathContainmentError(f"UNC or device path blocked pre-syscall: {raw!r}")

    body = raw
    if _WINDOWS_DRIVE_RE.match(raw):
        if len(raw) == 2 or raw[2] not in ("\\", "/"):
            raise PathContainmentError(f"Drive-relative path blocked: {raw!r}")
        body = raw[2:]

    if ":" in body:
        raise PathContainmentError(f"Alternate data stream or stray colon blocked: {raw!r}")

    segments = [seg for seg in re.split(r"[\\/]+", body) if seg]
    for seg in segments:
        if seg not in (".", "..") and seg[-1] in (".", " "):
            raise PathContainmentError(
                f"Trailing dot or space in path segment blocked (Windows alias bypass): {seg!r}"
            )
        stem = seg.split(".", 1)[0].rstrip(" ").lower()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise PathContainmentError(f"Windows reserved device name blocked: {seg!r}")

    return raw


def normalize_user_path(raw: str | Path, *, platform_nt: bool | None = None) -> Path:
    """Normalize a user-supplied filesystem path, handling MSYS2 drive paths on Windows."""
    raw_str = os.fspath(raw)
    reject_unsafe_raw_path(raw_str)

    is_nt = (os.name == "nt") if platform_nt is None else platform_nt
    if is_nt:
        match = _MSYS_DRIVE_RE.match(raw_str)
        if match:
            drive = match.group(1).upper()
            rest = (match.group(2) or "").replace("/", "\\")
            raw_str = f"{drive}:\\{rest}" if rest else f"{drive}:\\"

    return Path(raw_str).expanduser()


def path_match_key(path: Path) -> str:
    """Return a normalized comparison key for registry lookups (case-folded on Windows)."""
    return os.path.normcase(str(path.resolve()))


def path_is_lexically_inside(candidate: Path, root: Path) -> bool:
    """Return True if *candidate* starts under *root* BEFORE following symlinks/junctions."""
    cand_abs = os.path.normcase(os.path.abspath(str(candidate)))
    for base in (os.path.abspath(str(root)), str(root.resolve())):
        root_abs = os.path.normcase(base)
        prefix = root_abs if root_abs.endswith(os.sep) else (root_abs + os.sep)
        if cand_abs == root_abs or cand_abs.startswith(prefix):
            return True
    return False


def _relative_parts_case_aware(joined: Path, resolved_root: Path) -> tuple[str, ...] | None:
    """Extract relative path components beneath *resolved_root*, handling Windows case differences."""
    try:
        return joined.relative_to(resolved_root).parts
    except ValueError:
        if os.name != "nt":
            return None
    j_norm = os.path.normcase(os.path.abspath(str(joined)))
    r_norm = os.path.normcase(str(resolved_root))
    prefix = r_norm if r_norm.endswith(os.sep) else (r_norm + os.sep)
    if j_norm == r_norm:
        return ()
    if not j_norm.startswith(prefix):
        return None
    rel_raw = os.path.abspath(str(joined))[len(prefix) :]
    return Path(rel_raw).parts


def resolve_contained(
    root: Path,
    candidate: str | Path,
    *,
    allow_root: bool = False,
    reject_symlinks: bool = True,
) -> Path:
    """Resolve *candidate* inside *root*, rejecting traversal, UNC, and escaping links."""
    raw_str = os.fspath(candidate)
    reject_unsafe_raw_path(raw_str)

    if is_symlink_or_junction(root):
        raise PathContainmentError(f"Root path must not be a symlink or junction: {root}")
    resolved_root = root.resolve()

    posix_parts = PurePosixPath(raw_str.replace("\\", "/")).parts
    win_parts = PureWindowsPath(raw_str).parts
    if ".." in posix_parts or ".." in win_parts:
        raise PathContainmentError(f"Parent directory traversal blocked: {raw_str!r}")

    cand_path = normalize_user_path(raw_str)
    joined = cand_path if cand_path.is_absolute() else (resolved_root / cand_path)

    # Walk each component from root downward BEFORE resolving to catch symlinks/junctions
    if reject_symlinks:
        rel_parts = _relative_parts_case_aware(joined, resolved_root)
        walk_base = resolved_root
        if rel_parts is None:
            abs_root = Path(os.path.abspath(str(root)))
            rel_parts = _relative_parts_case_aware(joined, abs_root)
            walk_base = abs_root
        if rel_parts is not None:
            current = walk_base
            for part in rel_parts:
                current = current / part
                if os.path.lexists(current) and is_symlink_or_junction(current):
                    raise PathContainmentError(
                        f"Symlink or junction blocked inside contained root: {current}"
                    )
        else:
            # External absolute path (e.g. entering root via an external symlink):
            # reject any symlink/junction along joined that is not a lexical ancestor of root.
            abs_root_path = Path(os.path.abspath(str(root)))
            abs_root_ancestors = {
                os.path.normcase(str(p)) for p in (abs_root_path, *abs_root_path.parents)
            }
            abs_joined = Path(os.path.abspath(str(joined)))
            for current in (*reversed(abs_joined.parents), abs_joined):
                if os.path.normcase(str(current)) in abs_root_ancestors:
                    continue
                if os.path.lexists(current) and is_symlink_or_junction(current):
                    raise PathContainmentError(
                        f"Symlink or junction blocked in path to contained root: {current}"
                    )

    resolved = joined.resolve()
    if reject_symlinks and os.path.lexists(joined) and is_symlink_or_junction(joined):
        raise PathContainmentError(f"Target must not be a symlink or junction: {joined}")

    try:
        rel = resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise PathContainmentError(
            f"Path escapes containment root '{resolved_root}': {raw_str!r}"
        ) from exc

    if not allow_root and rel == Path("."):
        raise PathContainmentError("Target path resolves to root directory itself.")

    return resolved


def assert_vault_dir_safe(vault_root: Path) -> Path:
    """Verify *vault_root* exists as a real (non-symlink/junction) directory and return its resolved path."""
    if not os.path.lexists(vault_root):
        raise PathContainmentError(f"Vault directory does not exist: {vault_root}")
    if is_symlink_or_junction(vault_root):
        raise PathContainmentError(f"Vault root must not be a symlink or junction: {vault_root}")
    if not vault_root.is_dir():
        raise PathContainmentError(f"Vault root is not a directory: {vault_root}")
    return vault_root.resolve()


def resolve_contained_vault_file(
    vault_root: Path,
    candidate: str | Path,
    *,
    allow_root: bool = False,
) -> Path:
    """Verify *vault_root* and resolve *candidate* inside it with full parent+leaf symlink rejection."""
    assert_vault_dir_safe(vault_root)
    return resolve_contained(vault_root, candidate, allow_root=allow_root, reject_symlinks=True)


def _vault_rel_posix(vault_root: Path, candidate: str | Path) -> str:
    resolved_root = assert_vault_dir_safe(vault_root)
    resolved = resolve_contained(vault_root, candidate, allow_root=False, reject_symlinks=True)
    return resolved.relative_to(resolved_root).as_posix().lower()


def is_raw_path(vault_root: Path, candidate: str | Path) -> bool:
    """Return True if *candidate* resolves inside `<vault_root>/raw/`."""
    rel = _vault_rel_posix(vault_root, candidate)
    return rel == "raw" or rel.startswith("raw/")


def _is_protected_rel(rel: str) -> bool:
    if rel in VAULT_PROTECTED_EXACT:
        return True
    return any(rel == prefix.rstrip("/") or rel.startswith(prefix) for prefix in VAULT_PROTECTED_DIRS)


def is_protected_vault_path(vault_root: Path, candidate: str | Path) -> bool:
    """Return True if *candidate* targets `raw/` or a protected vault control-plane file/dir."""
    return _is_protected_rel(_vault_rel_posix(vault_root, candidate))


def assert_vault_writable(
    vault_root: Path,
    candidate: str | Path,
    *,
    allow_now: bool = True,
    allow_memory: bool = False,
) -> Path:
    """Return resolved path if agent-writable within *vault_root*, else raise PathContainmentError."""
    resolved_root = assert_vault_dir_safe(vault_root)
    resolved = resolve_contained(vault_root, candidate, allow_root=False, reject_symlinks=True)
    rel = resolved.relative_to(resolved_root).as_posix().lower()

    if rel == "raw" or rel.startswith("raw/"):
        raise PathContainmentError(f"Immutable raw/ source path is read-only: {rel}")
    if rel == "memory.md":
        if not allow_memory:
            raise PathContainmentError("memory.md is user-only and cannot be modified by agent tools.")
        return resolved
    if rel == "now.md" and not allow_now:
        raise PathContainmentError("now.md is restricted for this operation.")
    if _is_protected_rel(rel):
        raise PathContainmentError(f"Protected vault control-plane path is read-only: {rel}")

    return resolved


def validate_slug(slug: str) -> str:
    """Validate a lowercase kebab-case vault or project slug."""
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise PathContainmentError(
            f"Invalid slug {slug!r}: use lowercase letters, digits, and single/internal hyphens."
        )
    if "--" in slug:
        raise PathContainmentError(f"Invalid slug {slug!r}: consecutive hyphens are not allowed.")
    return slug


def slugify(text: str, *, max_len: int = 64, fallback: str | None = None) -> str:
    """Convert arbitrary text into a validated lowercase ASCII kebab-case slug."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    cleaned = "".join(ch if (ch.isascii() and ch.isalnum()) else "-" for ch in folded.lower())
    parts = [part for part in cleaned.split("-") if part]
    slug = "-".join(parts)[:max_len].strip("-")
    if not slug:
        if fallback is not None:
            return validate_slug(fallback)
        raise PathContainmentError(f"Unable to derive a valid lowercase-hyphens slug from {text!r}.")
    return validate_slug(slug)


def validate_markdown_filename(name: str) -> str:
    """Validate a `lowercase-hyphens.md` vault filename."""
    if not isinstance(name, str) or not _MD_FILENAME_RE.match(name) or "--" in name:
        raise PathContainmentError(
            f"Invalid Markdown filename {name!r}: must match lowercase-hyphens.md."
        )
    return name


def find_git_root(start: Path) -> tuple[Path, bool] | None:
    """Walk upward from *start* to find the nearest git checkout root.

    Returns ``(repo_root, is_worktree)`` or ``None`` if not inside a git repository.
    """
    resolved = start.resolve()
    current = resolved if resolved.is_dir() else resolved.parent
    for directory in (current, *current.parents):
        dot_git = directory / ".git"
        if not os.path.lexists(dot_git):
            continue
        if is_symlink_or_junction(dot_git):
            raise PathContainmentError(f"Refusing to follow symlinked .git entry: {dot_git}")
        if dot_git.is_dir():
            return (directory, False)
        if dot_git.is_file():
            return (directory, True)
    return None
