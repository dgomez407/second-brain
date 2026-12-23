"""Zero-dependency reproducible zipapp (`.pyz`) bundler, verifier, and launcher shim renderer."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any
import zipfile

import second_brain
from second_brain.errors import SecondBrainError
from second_brain.fs import write_bytes_atomic
from second_brain.paths import is_symlink_or_junction

__all__ = [
    "DEFAULT_ZIP_EPOCH",
    "PackagingError",
    "PortableBundleReport",
    "PortableBundleVerification",
    "build_pyz",
    "render_cmd_shim",
    "render_posix_shim",
    "render_ps1_shim",
    "verify_pyz",
]

DEFAULT_ZIP_EPOCH = 315532800  # 1980-01-01T00:00:00Z (ZIP DOS epoch lower bound)
_MAX_ZIP_EPOCH = 4354819199  # 2107-12-31T23:59:59Z (ZIP DOS epoch upper bound)
_MAX_CHECKSUMS_BYTES = 65536
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA384_HEX_RE = re.compile(r"^[0-9a-f]{96}$")
_PS1_SINGLE_QUOTE_CHARS: tuple[str, ...] = ("'", "\u2018", "\u2019", "\u201a", "\u201b")

_REQUIRED_ARCHIVE_MODULES: tuple[str, ...] = (
    "__main__.py",
    "second_brain/__init__.py",
    "second_brain/cli.py",
    "second_brain/doctor.py",
    "second_brain/mcp_server.py",
    "second_brain/templates.py",
    "second_brain/vault.py",
    "second_brain/workspace.py",
)

_PYZ_MAIN_SOURCE = (
    '"""Zipapp entry point for Second Brain (`sb.pyz`)."""\n\n'
    "from __future__ import annotations\n\n"
    "from second_brain.cli import main\n\n"
    'if __name__ == "__main__":\n'
    "    raise SystemExit(main())\n"
)


class PackagingError(SecondBrainError):
    """Raised when building or verifying a portable `.pyz` bundle fails."""


@dataclass(frozen=True, slots=True)
class PortableBundleReport:
    """Structured result returned by ``build_pyz``."""

    bundle: str
    checksums_sha256: str
    checksums_sha384: str
    sha256: str
    sha384: str
    size_bytes: int
    module_count: int
    source_date_epoch: int
    shims: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "bundle": self.bundle,
            "checksums_sha256": self.checksums_sha256,
            "checksums_sha384": self.checksums_sha384,
            "sha256": self.sha256,
            "sha384": self.sha384,
            "size_bytes": self.size_bytes,
            "module_count": self.module_count,
            "source_date_epoch": self.source_date_epoch,
            "shims": list(self.shims),
        }


@dataclass(frozen=True, slots=True)
class PortableBundleVerification:
    """Structured result returned by ``verify_pyz``."""

    bundle: str
    sha256: str
    sha384: str
    size_bytes: int
    module_count: int
    checksums_sha256_ok: bool
    checksums_sha384_ok: bool
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.verified else "fail",
            "bundle": self.bundle,
            "sha256": self.sha256,
            "sha384": self.sha384,
            "size_bytes": self.size_bytes,
            "module_count": self.module_count,
            "checksums_sha256_ok": self.checksums_sha256_ok,
            "checksums_sha384_ok": self.checksums_sha384_ok,
            "verified": self.verified,
        }


def _assert_no_link_components(path: Path, label: str) -> None:
    cand = path.expanduser()
    if not cand.is_absolute():
        cand = Path.cwd() / cand
    cur = cand
    while True:
        if os.path.lexists(cur) and is_symlink_or_junction(cur):
            raise PackagingError(f"{label} must not traverse a symlink or junction: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _resolve_source_date_epoch(explicit_epoch: int | None = None) -> int:
    if explicit_epoch is not None:
        if isinstance(explicit_epoch, bool) or not (DEFAULT_ZIP_EPOCH <= explicit_epoch <= _MAX_ZIP_EPOCH):
            raise PackagingError(
                f"source_date_epoch must be an integer between {DEFAULT_ZIP_EPOCH} and {_MAX_ZIP_EPOCH}"
            )
        return explicit_epoch
    raw = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if not raw:
        return DEFAULT_ZIP_EPOCH
    try:
        parsed = int(raw, 10)
    except ValueError:
        raise PackagingError(f"Invalid SOURCE_DATE_EPOCH value: {raw!r}") from None
    if not (DEFAULT_ZIP_EPOCH <= parsed <= _MAX_ZIP_EPOCH):
        raise PackagingError(
            f"SOURCE_DATE_EPOCH must be between {DEFAULT_ZIP_EPOCH} (1980-01-01) and {_MAX_ZIP_EPOCH} (2107-12-31)"
        )
    return parsed


def _collect_package_entries(source_root: Path | None = None) -> list[tuple[str, bytes]]:
    """Collect normalized UTF-8 LF `(archive_rel_posix, bytes)` pairs for `second_brain`."""
    entries: dict[str, bytes] = {"__main__.py": _PYZ_MAIN_SOURCE.encode("utf-8")}

    candidates: list[Path] = []
    if source_root is not None:
        resolved = source_root.expanduser().resolve()
        candidates.extend([resolved / "src" / "second_brain", resolved / "second_brain"])
    else:
        pkg_file = getattr(second_brain, "__file__", None)
        if isinstance(pkg_file, str) and pkg_file:
            candidates.append(Path(pkg_file).resolve().parent)

    pkg_dir = next((c for c in candidates if c.is_dir() and not is_symlink_or_junction(c)), None)
    if pkg_dir is not None:
        pkg_parent = pkg_dir.parent
        for py_file in sorted(pkg_dir.rglob("*.py"), key=lambda p: p.relative_to(pkg_parent).as_posix()):
            if "__pycache__" in py_file.parts or is_symlink_or_junction(py_file) or not py_file.is_file():
                continue
            rel = py_file.relative_to(pkg_parent).as_posix()
            raw = py_file.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            entries[rel] = raw
    else:
        # Support rebuilding from an already-packaged .pyz archive
        pkg_file = getattr(second_brain, "__file__", None)
        archive_cand = Path(pkg_file).resolve().parents[1] if isinstance(pkg_file, str) and pkg_file else None
        if archive_cand is not None and archive_cand.is_file() and zipfile.is_zipfile(archive_cand):
            with zipfile.ZipFile(archive_cand, "r") as zf:
                for member in sorted(zf.namelist()):
                    if member.startswith("second_brain/") and member.endswith(".py"):
                        entries[member] = zf.read(member).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        else:
            raise PackagingError(f"Unable to locate second_brain package sources under {source_root or Path.cwd()}")

    missing = [req for req in _REQUIRED_ARCHIVE_MODULES if req not in entries]
    if missing:
        raise PackagingError(f"Incomplete package sources; missing required module(s): {', '.join(missing)}")

    return sorted(entries.items(), key=lambda item: item[0])


def _escape_bash_double_quoted(value: str) -> str:
    if any(ch in value for ch in ("\n", "\r", "\x00")):
        raise PackagingError("Launcher shim paths cannot contain newline or NUL characters.")
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")


def _escape_cmd_quoted(value: str) -> str:
    if any(ch in value for ch in ('"', "\n", "\r", "\x00")):
        raise PackagingError("Windows CMD launcher shim paths cannot contain double quotes or control characters.")
    return value.replace("%", "%%")


def _escape_ps1_single_quoted(value: str) -> str:
    if any(ch in value for ch in ("\n", "\r", "\x00")):
        raise PackagingError("PowerShell launcher shim paths cannot contain newline or NUL characters.")
    escaped = value
    for ch in _PS1_SINGLE_QUOTE_CHARS:
        if ch in escaped:
            escaped = escaped.replace(ch, ch + ch)
    return escaped


def render_posix_shim(pyz_path: Path, python_executable: str | Path) -> str:
    """Render a POSIX/Git Bash launcher shim for `sb.pyz` with portable Python 3 fallback."""
    pyz_str = _escape_bash_double_quoted(pyz_path.resolve().as_posix())
    py_str = _escape_bash_double_quoted(Path(python_executable).resolve().as_posix())
    return (
        "#!/usr/bin/env sh\n"
        "set -eu\n"
        'export PYTHONUTF8="${PYTHONUTF8:-1}"\n'
        'export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8:replace}"\n'
        f'_sb_py="{py_str}"\n'
        'if [ -f "$_sb_py" ] && [ -x "$_sb_py" ]; then\n'
        f'  exec "$_sb_py" "{pyz_str}" "$@"\n'
        "fi\n"
        "for _sb_py in python3 python; do\n"
        '  if command -v "$_sb_py" >/dev/null 2>&1 '
        '&& "$_sb_py" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)" >/dev/null 2>&1; then\n'
        f'    exec "$_sb_py" "{pyz_str}" "$@"\n'
        "  fi\n"
        "done\n"
        'if command -v py >/dev/null 2>&1 && py -3.14 -c "import sys" >/dev/null 2>&1; then\n'
        f'  exec py -3.14 "{pyz_str}" "$@"\n'
        "fi\n"
        'echo "[ERROR] Python 3.14+ not found for sb.pyz." >&2\n'
        "exit 1\n"
    )


def render_cmd_shim(pyz_path: Path, python_executable: str | Path) -> str:
    """Render a Windows CMD launcher shim (`sb.cmd`) for `sb.pyz`."""
    win_pyz = _escape_cmd_quoted(str(pyz_path.resolve()))
    win_py = _escape_cmd_quoted(str(Path(python_executable).resolve()))
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        'if not defined PYTHONUTF8 set "PYTHONUTF8=1"\r\n'
        'if not defined PYTHONIOENCODING set "PYTHONIOENCODING=utf-8:replace"\r\n'
        f'if exist "{win_py}" (\r\n'
        f'  "{win_py}" "{win_pyz}" %*\r\n'
        "  exit /b %ERRORLEVEL%\r\n"
        ")\r\n"
        'where py >nul 2>nul && (py -3.14 "%~dp0sb.pyz" %* & exit /b %ERRORLEVEL%)\r\n'
        f'python "{win_pyz}" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
    )


def render_ps1_shim(pyz_path: Path, python_executable: str | Path) -> str:
    """Render a PowerShell launcher shim (`sb.ps1`) for `sb.pyz`."""
    win_pyz = _escape_ps1_single_quoted(str(pyz_path.resolve()))
    win_py = _escape_ps1_single_quoted(str(Path(python_executable).resolve()))
    return (
        "#!/usr/bin/env pwsh\n"
        "$ErrorActionPreference = 'Stop'\n"
        "if (-not $env:PYTHONUTF8) { $env:PYTHONUTF8 = '1' }\n"
        "if (-not $env:PYTHONIOENCODING) { $env:PYTHONIOENCODING = 'utf-8:replace' }\n"
        f"$pyCmd = '{win_py}'\n"
        "if (-not (Test-Path -LiteralPath $pyCmd)) {\n"
        "    if (Get-Command py -ErrorAction SilentlyContinue) {\n"
        f"        & py -3.14 '{win_pyz}' @args\n"
        "        exit $LASTEXITCODE\n"
        "    }\n"
        "    $pyCmd = 'python'\n"
        "}\n"
        f"& $pyCmd '{win_pyz}' @args\n"
        "exit $LASTEXITCODE\n"
    )


def _write_shims(target_dir: Path, pyz_path: Path, python_executable: str | Path) -> tuple[str, ...]:
    _assert_no_link_components(target_dir, "Shim directory")
    posix_shim = target_dir / "sb"
    cmd_shim = target_dir / "sb.cmd"
    ps1_shim = target_dir / "sb.ps1"
    for shim in (posix_shim, cmd_shim, ps1_shim):
        if os.path.lexists(shim) and is_symlink_or_junction(shim):
            raise PackagingError(f"Refusing to overwrite symlinked launcher shim: {shim}")

    write_bytes_atomic(posix_shim, render_posix_shim(pyz_path, python_executable).encode("utf-8"), prefix=".sb-shim.")
    if os.name != "nt":
        os.chmod(posix_shim, posix_shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    write_bytes_atomic(cmd_shim, render_cmd_shim(pyz_path, python_executable).encode("utf-8"), prefix=".sb-shim.")
    write_bytes_atomic(ps1_shim, render_ps1_shim(pyz_path, python_executable).encode("utf-8"), prefix=".sb-shim.")
    return (str(posix_shim), str(cmd_shim), str(ps1_shim))


def _resolve_output_pyz_path(output_path: Path | None) -> Path:
    if output_path is None:
        cand = Path.cwd() / "dist" / "sb.pyz"
    else:
        cand = output_path.expanduser()
        if not cand.is_absolute():
            cand = Path.cwd() / cand
        if cand.is_dir() or str(output_path).endswith(("/", "\\")):
            cand = cand / "sb.pyz"
    _assert_no_link_components(cand, "Portable bundle output path")
    return cand.parent.resolve() / cand.name


def build_pyz(
    output_path: Path | None = None,
    *,
    source_root: Path | None = None,
    source_date_epoch: int | None = None,
    write_shims: bool = False,
    python_executable: str | Path | None = None,
) -> PortableBundleReport:
    """Build a byte-reproducible `sb.pyz` zipapp plus `SHA256SUMS.txt` and `SHA384SUMS.txt`."""
    pyz_path = _resolve_output_pyz_path(output_path)
    epoch = _resolve_source_date_epoch(source_date_epoch)
    entries = _collect_package_entries(source_root=source_root)

    utc = time.gmtime(epoch)
    fixed_dt = (utc.tm_year, utc.tm_mon, utc.tm_mday, utc.tm_hour, utc.tm_min, utc.tm_sec)
    buf = io.BytesIO()
    buf.write(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel, payload in entries:
            info = zipfile.ZipInfo(filename=rel, date_time=fixed_dt)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix
            info.external_attr = 0o644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    raw_bytes = buf.getvalue()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    sha384_hex = hashlib.sha384(raw_bytes).hexdigest()

    write_bytes_atomic(pyz_path, raw_bytes, prefix=".sb-pyz.")
    if os.name != "nt":
        os.chmod(pyz_path, pyz_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    sha256_path = pyz_path.parent / "SHA256SUMS.txt"
    sha384_path = pyz_path.parent / "SHA384SUMS.txt"
    _assert_no_link_components(sha256_path, "SHA256SUMS output path")
    _assert_no_link_components(sha384_path, "SHA384SUMS output path")
    write_bytes_atomic(sha256_path, f"{sha256_hex}  {pyz_path.name}\n".encode(), prefix=".sb-sha256.")
    write_bytes_atomic(sha384_path, f"{sha384_hex}  {pyz_path.name}\n".encode(), prefix=".sb-sha384.")

    shims: tuple[str, ...] = ()
    if write_shims:
        py_exec = python_executable if python_executable is not None else sys.executable
        shims = _write_shims(pyz_path.parent, pyz_path, py_exec)

    return PortableBundleReport(
        bundle=str(pyz_path),
        checksums_sha256=str(sha256_path),
        checksums_sha384=str(sha384_path),
        sha256=sha256_hex,
        sha384=sha384_hex,
        size_bytes=len(raw_bytes),
        module_count=len(entries),
        source_date_epoch=epoch,
        shims=shims,
    )


def _read_checksum_entry(sums_path: Path, target_name: str, *, pattern: re.Pattern[str], label: str) -> str:
    _assert_no_link_components(sums_path, f"{label} checksums file")
    if not sums_path.is_file():
        raise PackagingError(f"Missing {label} checksums file: {sums_path}")
    raw = sums_path.read_bytes()
    if len(raw) > _MAX_CHECKSUMS_BYTES:
        raise PackagingError(f"{label} checksums file exceeds {_MAX_CHECKSUMS_BYTES} bytes: {sums_path}")
    text = raw.decode("utf-8")
    matches: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2:
            continue
        digest_tok, name_tok = parts[0].lower(), parts[1].lstrip("* ").strip()
        if name_tok == target_name:
            if not pattern.fullmatch(digest_tok):
                raise PackagingError(f"Invalid {label} digest format for {target_name} in {sums_path}")
            matches.append(digest_tok)
    if not matches:
        raise PackagingError(f"No {label} entry for {target_name!r} in {sums_path}")
    if len(matches) > 1:
        raise PackagingError(f"Duplicate {label} entries for {target_name!r} in {sums_path}")
    return matches[0]


def verify_pyz(
    pyz_path: Path,
    *,
    require_checksums: bool = True,
) -> PortableBundleVerification:
    """Verify a `.pyz` archive's zip integrity, Python AST syntax, required modules, and checksums."""
    _assert_no_link_components(pyz_path, "Portable bundle path")
    resolved = pyz_path.expanduser().resolve()
    if not resolved.is_file():
        raise PackagingError(f"Portable bundle does not exist: {resolved}")

    raw_bytes = resolved.read_bytes()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    sha384_hex = hashlib.sha384(raw_bytes).hexdigest()

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                raise PackagingError(f"Corrupt ZIP entry in {resolved}: {bad_member}")
            names = set(zf.namelist())
            missing = [req for req in _REQUIRED_ARCHIVE_MODULES if req not in names]
            if missing:
                raise PackagingError(f"Incomplete .pyz archive {resolved}; missing: {', '.join(missing)}")
            py_members = sorted(name for name in names if name.endswith(".py"))
            for member in py_members:
                source = zf.read(member).decode("utf-8")
                try:
                    ast.parse(source, filename=member)
                except SyntaxError as exc:
                    raise PackagingError(f"Syntax error in {resolved}:{member}: {exc}") from None
    except zipfile.BadZipFile as exc:
        raise PackagingError(f"Invalid ZIP/zipapp archive {resolved}: {exc}") from None

    sha256_path = resolved.parent / "SHA256SUMS.txt"
    sha384_path = resolved.parent / "SHA384SUMS.txt"

    sha256_ok = False
    if sha256_path.is_file() or require_checksums:
        expected_256 = _read_checksum_entry(sha256_path, resolved.name, pattern=_SHA256_HEX_RE, label="SHA-256")
        if expected_256 != sha256_hex:
            raise PackagingError(
                f"SHA-256 mismatch for {resolved.name}: expected {expected_256}, actual {sha256_hex}"
            )
        sha256_ok = True

    sha384_ok = False
    if sha384_path.is_file() or require_checksums:
        expected_384 = _read_checksum_entry(sha384_path, resolved.name, pattern=_SHA384_HEX_RE, label="SHA-384")
        if expected_384 != sha384_hex:
            raise PackagingError(
                f"SHA-384 mismatch for {resolved.name}: expected {expected_384}, actual {sha384_hex}"
            )
        sha384_ok = True

    return PortableBundleVerification(
        bundle=str(resolved),
        sha256=sha256_hex,
        sha384=sha384_hex,
        size_bytes=len(raw_bytes),
        module_count=len(py_members),
        checksums_sha256_ok=sha256_ok,
        checksums_sha384_ok=sha384_ok,
        verified=True,
    )
