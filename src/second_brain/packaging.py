"""Zero-dependency reproducible zipapp (`.pyz`) bundler, verifier, and launcher shim renderer."""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from typing import Any
import zipfile
import zipimport

import second_brain
from second_brain.errors import SecondBrainError
from second_brain.fs import write_bytes_atomic
from second_brain.paths import (
    PathContainmentError,
    assert_no_symlink_ancestors,
    is_symlink_or_junction,
    reject_unsafe_raw_path,
)
from second_brain.templates import escape_posix_double_quoted

__all__ = [
    "DEFAULT_ZIP_EPOCH",
    "PackagingError",
    "PortableBundleReport",
    "PortableBundleVerification",
    "REQUIRED_CORE_MODULES",
    "build_pyz",
    "render_cmd_shim",
    "render_posix_shim",
    "render_ps1_shim",
    "verify_pyz",
]

DEFAULT_ZIP_EPOCH = 315532800  # 1980-01-01T00:00:00Z (ZIP DOS epoch lower bound)
_MAX_ZIP_EPOCH = 4354819199  # 2107-12-31T23:59:59Z (ZIP DOS epoch upper bound)
_MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
_MAX_MEMBER_BYTES = 2 * 1024 * 1024
_MAX_CHECKSUMS_BYTES = 65536
_PS1_SINGLE_QUOTE_CHARS: tuple[str, ...] = ("'", "\u2018", "\u2019", "\u201a", "\u201b")

# Single canonical core module list shared by `packaging.py` and `doctor.py`
REQUIRED_CORE_MODULES: tuple[str, ...] = (
    "second_brain.cli",
    "second_brain.doctor",
    "second_brain.hooks",
    "second_brain.mcp_server",
    "second_brain.packaging",
    "second_brain.templates",
    "second_brain.vault",
    "second_brain.workspace",
)

_REQUIRED_ARCHIVE_MODULES: tuple[str, ...] = (
    "__main__.py",
    "second_brain/__init__.py",
    *(f"{mod.replace('.', '/')}.py" for mod in REQUIRED_CORE_MODULES),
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
class _ChecksumSpec:
    algorithm: str
    filename: str
    label: str
    hex_re: re.Pattern[str]
    temp_prefix: str


_CHECKSUM_SPECS: tuple[_ChecksumSpec, ...] = (
    _ChecksumSpec(
        algorithm="sha256",
        filename="SHA256SUMS.txt",
        label="SHA-256",
        hex_re=re.compile(r"^[0-9a-f]{64}$"),
        temp_prefix=".sb-sha256.",
    ),
    _ChecksumSpec(
        algorithm="sha384",
        filename="SHA384SUMS.txt",
        label="SHA-384",
        hex_re=re.compile(r"^[0-9a-f]{96}$"),
        temp_prefix=".sb-sha384.",
    ),
)


@dataclass(frozen=True, slots=True)
class _ShimSpec:
    filename: str
    renderer: Callable[[Path, str | Path], str]
    executable: bool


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


def _assert_safe_packaging_path(path: Path, label: str, *, stop_at: Path | None = None) -> None:
    try:
        reject_unsafe_raw_path(os.fspath(path))
        assert_no_symlink_ancestors(path, stop_at=stop_at, check_target=True, label=label)
    except PathContainmentError as exc:
        raise PackagingError(str(exc)) from exc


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

    if source_root is not None:
        _assert_safe_packaging_path(source_root, "Source root")
        resolved = source_root.expanduser().resolve()
        candidates = [resolved / "src" / "second_brain", resolved / "second_brain"]
        pkg_dir = next((c for c in candidates if c.is_dir() and not is_symlink_or_junction(c)), None)
        if pkg_dir is None:
            raise PackagingError(f"Unable to locate second_brain package sources under {source_root}")
        _read_dir_entries(pkg_dir, entries)
    else:
        loader = getattr(second_brain, "__loader__", None)
        if isinstance(loader, zipimport.zipimporter):
            archive_path = Path(loader.archive)
            if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
                raise PackagingError(f"Unable to read running zipapp archive: {archive_path}")
            with zipfile.ZipFile(archive_path, "r") as zf:
                for member in sorted(zf.namelist()):
                    if member.startswith("second_brain/") and member.endswith(".py"):
                        entries[member] = zf.read(member).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        else:
            pkg_file = getattr(second_brain, "__file__", None)
            pkg_dir = Path(pkg_file).resolve().parent if isinstance(pkg_file, str) and pkg_file else None
            if pkg_dir is None or not pkg_dir.is_dir() or is_symlink_or_junction(pkg_dir):
                raise PackagingError(f"Unable to locate second_brain package sources under {Path.cwd()}")
            _read_dir_entries(pkg_dir, entries)

    missing = [req for req in _REQUIRED_ARCHIVE_MODULES if req not in entries]
    if missing:
        raise PackagingError(f"Incomplete package sources; missing required module(s): {', '.join(missing)}")

    return sorted(entries.items(), key=lambda item: item[0])


def _read_dir_entries(pkg_dir: Path, entries: dict[str, bytes]) -> None:
    pkg_parent = pkg_dir.parent
    for py_file in sorted(pkg_dir.rglob("*.py"), key=lambda p: p.relative_to(pkg_parent).as_posix()):
        if "__pycache__" in py_file.parts or is_symlink_or_junction(py_file) or not py_file.is_file():
            continue
        rel = py_file.relative_to(pkg_parent).as_posix()
        raw = py_file.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        entries[rel] = raw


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
    try:
        pyz_str = escape_posix_double_quoted(pyz_path.resolve().as_posix(), label="Launcher shim path")
        py_str = escape_posix_double_quoted(
            Path(python_executable).resolve().as_posix(),
            label="Launcher shim Python path",
        )
    except SecondBrainError as exc:
        raise PackagingError(str(exc)) from exc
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
    """Render a Windows CMD launcher shim (`sb.cmd`) preserving exit codes under DisableDelayedExpansion."""
    win_pyz = _escape_cmd_quoted(str(pyz_path.resolve()))
    win_py = _escape_cmd_quoted(str(Path(python_executable).resolve()))
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        'if not defined PYTHONUTF8 set "PYTHONUTF8=1"\r\n'
        'if not defined PYTHONIOENCODING set "PYTHONIOENCODING=utf-8:replace"\r\n'
        f'if exist "{win_py}" goto :sb_run_baked\r\n'
        "where py >nul 2>nul\r\n"
        "if not errorlevel 1 goto :sb_run_py\r\n"
        f'python "{win_pyz}" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
        ":sb_run_baked\r\n"
        f'"{win_py}" "{win_pyz}" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
        ":sb_run_py\r\n"
        f'py -3.14 "{win_pyz}" %*\r\n'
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


_SHIM_SPECS: tuple[_ShimSpec, ...] = (
    _ShimSpec(filename="sb", renderer=render_posix_shim, executable=True),
    _ShimSpec(filename="sb.cmd", renderer=render_cmd_shim, executable=False),
    _ShimSpec(filename="sb.ps1", renderer=render_ps1_shim, executable=False),
)


def _write_shims(target_dir: Path, pyz_path: Path, python_executable: str | Path) -> tuple[str, ...]:
    _assert_safe_packaging_path(target_dir, "Shim directory")
    written: list[str] = []
    for spec in _SHIM_SPECS:
        shim_path = target_dir / spec.filename
        _assert_safe_packaging_path(shim_path, "Launcher shim", stop_at=target_dir)
        rendered = spec.renderer(pyz_path, python_executable).encode("utf-8")
        write_bytes_atomic(shim_path, rendered, prefix=".sb-shim.", executable=spec.executable)
        written.append(str(shim_path))
    return tuple(written)


def _resolve_pyz_path(path: Path | None, *, label: str) -> Path:
    if path is None:
        cand = Path.cwd() / "dist" / "sb.pyz"
    else:
        _assert_safe_packaging_path(path, label)
        cand = path.expanduser()
        if not cand.is_absolute():
            cand = Path.cwd() / cand
        if cand.is_dir() or str(path).endswith(("/", "\\")):
            cand = cand / "sb.pyz"
    _assert_safe_packaging_path(cand, label)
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
    pyz_path = _resolve_pyz_path(output_path, label="Portable bundle output path")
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
    write_bytes_atomic(pyz_path, raw_bytes, prefix=".sb-pyz.", executable=True)

    digests: dict[str, str] = {}
    sum_paths: dict[str, str] = {}
    for spec in _CHECKSUM_SPECS:
        digest_hex = hashlib.new(spec.algorithm, raw_bytes).hexdigest()
        sums_path = pyz_path.parent / spec.filename
        _assert_safe_packaging_path(sums_path, f"{spec.label} checksums output path", stop_at=pyz_path.parent)
        write_bytes_atomic(
            sums_path,
            f"{digest_hex}  {pyz_path.name}\n".encode(),
            prefix=spec.temp_prefix,
        )
        digests[spec.algorithm] = digest_hex
        sum_paths[spec.algorithm] = str(sums_path)

    shims: tuple[str, ...] = ()
    if write_shims:
        py_exec = python_executable if python_executable is not None else sys.executable
        shims = _write_shims(pyz_path.parent, pyz_path, py_exec)

    return PortableBundleReport(
        bundle=str(pyz_path),
        checksums_sha256=sum_paths["sha256"],
        checksums_sha384=sum_paths["sha384"],
        sha256=digests["sha256"],
        sha384=digests["sha384"],
        size_bytes=len(raw_bytes),
        module_count=len(entries),
        source_date_epoch=epoch,
        shims=shims,
    )


def _read_checksum_entry(sums_path: Path, target_name: str, *, spec: _ChecksumSpec) -> str:
    _assert_safe_packaging_path(sums_path, f"{spec.label} checksums file", stop_at=sums_path.parent)
    if not sums_path.is_file():
        raise PackagingError(f"Missing {spec.label} checksums file: {sums_path}")
    raw = sums_path.read_bytes()
    if len(raw) > _MAX_CHECKSUMS_BYTES:
        raise PackagingError(f"{spec.label} checksums file exceeds {_MAX_CHECKSUMS_BYTES} bytes: {sums_path}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PackagingError(f"{spec.label} checksums file is not valid UTF-8 ({sums_path}): {exc}") from None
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
            if not spec.hex_re.fullmatch(digest_tok):
                raise PackagingError(f"Invalid {spec.label} digest format for {target_name} in {sums_path}")
            matches.append(digest_tok)
    if not matches:
        raise PackagingError(f"No {spec.label} entry for {target_name!r} in {sums_path}")
    if len(matches) > 1:
        raise PackagingError(f"Duplicate {spec.label} entries for {target_name!r} in {sums_path}")
    return matches[0]


def _validate_archive_member_name(name: str, resolved: Path) -> None:
    if not name or "\\" in name or name.startswith("/"):
        raise PackagingError(f"Unsafe ZIP member path in {resolved}: {name!r}")
    parts = PurePosixPath(name).parts
    if ".." in parts:
        raise PackagingError(f"ZIP path traversal member blocked in {resolved}: {name!r}")
    if name != "__main__.py" and not (name.startswith("second_brain/") and name.endswith(".py")):
        raise PackagingError(f"Unexpected member outside second_brain/ in {resolved}: {name!r}")


def verify_pyz(
    pyz_path: Path | None = None,
    *,
    require_checksums: bool = True,
) -> PortableBundleVerification:
    """Verify a `.pyz` archive's zip safety, Python AST syntax, required modules, and checksums."""
    resolved = _resolve_pyz_path(pyz_path, label="Portable bundle path")
    if not resolved.is_file():
        raise PackagingError(f"Portable bundle does not exist: {resolved}")

    file_size = resolved.stat().st_size
    if file_size > _MAX_ARCHIVE_BYTES:
        raise PackagingError(
            f"Portable bundle exceeds {_MAX_ARCHIVE_BYTES} byte limit ({file_size} bytes): {resolved}"
        )

    raw_bytes = resolved.read_bytes()
    actual_digests = {
        spec.algorithm: hashlib.new(spec.algorithm, raw_bytes).hexdigest() for spec in _CHECKSUM_SPECS
    }

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                raise PackagingError(f"Corrupt ZIP entry in {resolved}: {bad_member}")

            infos = zf.infolist()
            seen_names: set[str] = set()
            total_uncompressed = 0
            for info in infos:
                name = info.filename
                _validate_archive_member_name(name, resolved)
                if name in seen_names:
                    raise PackagingError(f"Duplicate ZIP member blocked in {resolved}: {name!r}")
                seen_names.add(name)
                if info.file_size > _MAX_MEMBER_BYTES:
                    raise PackagingError(
                        f"ZIP member exceeds {_MAX_MEMBER_BYTES} bytes in {resolved}: {name}"
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_ARCHIVE_BYTES:
                    raise PackagingError(
                        f"Total uncompressed ZIP size exceeds {_MAX_ARCHIVE_BYTES} bytes in {resolved}"
                    )

            missing = [req for req in _REQUIRED_ARCHIVE_MODULES if req not in seen_names]
            if missing:
                raise PackagingError(f"Incomplete .pyz archive {resolved}; missing: {', '.join(missing)}")

            py_members = sorted(name for name in seen_names if name.endswith(".py"))
            for member in py_members:
                with zf.open(member, "r") as handle:
                    member_bytes = handle.read(_MAX_MEMBER_BYTES + 1)
                if len(member_bytes) > _MAX_MEMBER_BYTES:
                    raise PackagingError(
                        f"Decompressed ZIP member exceeds {_MAX_MEMBER_BYTES} bytes in {resolved}: {member}"
                    )
                try:
                    source = member_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise PackagingError(
                        f"Non-UTF-8 Python member in {resolved}:{member}: {exc}"
                    ) from None
                try:
                    ast.parse(source, filename=member)
                except SyntaxError as exc:
                    raise PackagingError(f"Syntax error in {resolved}:{member}: {exc}") from None
    except zipfile.BadZipFile as exc:
        raise PackagingError(f"Invalid ZIP/zipapp archive {resolved}: {exc}") from None

    checksum_ok: dict[str, bool] = {}
    for spec in _CHECKSUM_SPECS:
        sums_path = resolved.parent / spec.filename
        if sums_path.is_file() or require_checksums:
            expected = _read_checksum_entry(sums_path, resolved.name, spec=spec)
            actual = actual_digests[spec.algorithm]
            if expected != actual:
                raise PackagingError(
                    f"{spec.label} mismatch for {resolved.name}: expected {expected}, actual {actual}"
                )
            checksum_ok[spec.algorithm] = True
        else:
            checksum_ok[spec.algorithm] = False

    return PortableBundleVerification(
        bundle=str(resolved),
        sha256=actual_digests["sha256"],
        sha384=actual_digests["sha384"],
        size_bytes=len(raw_bytes),
        module_count=len(py_members),
        checksums_sha256_ok=checksum_ok["sha256"],
        checksums_sha384_ok=checksum_ok["sha384"],
        verified=True,
    )
