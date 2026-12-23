"""Deep health-check module (`sb doctor`) with hermetic `DoctorContext` and injectable checks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import importlib
import os
from pathlib import Path
import pkgutil
import shutil
import sys
import tomllib
from types import ModuleType
from typing import Any, Literal
from urllib.parse import urlsplit

import second_brain
from second_brain import __version__
from second_brain.errors import SecondBrainError, UsageError
from second_brain.packaging import REQUIRED_CORE_MODULES
from second_brain.paths import (
    PathContainmentError,
    assert_vault_dir_safe,
    assert_vault_writable,
    resolve_contained_vault_file,
)
from second_brain.registry import Registry, RegistryState

__all__ = [
    "AGENTS_MD_MAX_BYTES",
    "DoctorCheck",
    "DoctorContext",
    "DoctorReport",
    "DoctorTag",
    "REINSTALL_HINT",
    "check_install_environment",
    "check_package_integrity",
    "check_uv_environment",
    "format_import_error",
    "run_doctor",
]

DoctorTag = Literal["PASS", "WARN", "SKIP", "NOTE", "FAIL"]

AGENTS_MD_MAX_BYTES = 4096
REINSTALL_HINT = "uv tool install --force --reinstall --no-cache ."

_PLACEHOLDER_INDEX_MARKERS: tuple[str, ...] = (
    "packages.example.com",
    "example.com",
    "example.invalid",
    "your_",
    "<your",
)


def format_import_error(
    exc: ImportError,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Format an actionable error message for a broken or shadowed `second-brain` installation."""
    active_env = os.environ if env is None else env
    pkg_file = getattr(second_brain, "__file__", None)
    location = exc.path or (
        str(Path(pkg_file).resolve().parent) if isinstance(pkg_file, str) and pkg_file else None
    )
    hints: list[str] = []
    if location:
        hints.append(f"loaded from {location}")
    if active_env.get("PYTHONPATH", "").strip():
        hints.append("PYTHONPATH is set")
    if active_env.get("VIRTUAL_ENV", "").strip():
        hints.append("VIRTUAL_ENV is active")
    context = f" ({'; '.join(hints)})" if hints else ""
    return (
        f"Broken or stale second-brain installation: {exc}{context}. "
        f"Reinstall via `{REINSTALL_HINT}` or run `sb doctor` for diagnostics."
    )


def _active_venv_path(env: Mapping[str, str]) -> Path | None:
    venv_raw = env.get("VIRTUAL_ENV", "").strip()
    return Path(venv_raw).resolve() if venv_raw else None


def _find_binaries_on_path(command: str, path_env: str) -> list[Path]:
    """Return distinct resolved *command* executables discovered in order along *path_env*."""
    found: list[Path] = []
    seen: set[str] = set()
    for raw_entry in path_env.split(os.pathsep):
        entry = raw_entry.strip().strip('"')
        if not entry:
            continue
        hit = shutil.which(command, path=entry)
        if not hit:
            continue
        resolved = Path(hit).resolve()
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            found.append(resolved)
    return found


def _default_uv_user_config_dir(env: Mapping[str, str]) -> Path:
    if os.name == "nt":
        appdata = env.get("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "uv"
        return Path.home() / "AppData" / "Roaming" / "uv"
    xdg = env.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "uv"
    return Path.home() / ".config" / "uv"


def _summarize_index_url(raw_url: str) -> str:
    """Return a credential-free scheme://host label for an index URL."""
    parsed = urlsplit(raw_url.strip())
    if parsed.scheme and parsed.hostname:
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{parsed.hostname}{port}"
    return "<configured>"


def _extract_uv_toml_indexes(data: Mapping[str, Any]) -> list[str]:
    urls: list[str] = []
    for key in ("index-url", "default-index"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            urls.append(val.strip())
    extra = data.get("extra-index-url")
    if isinstance(extra, list):
        urls.extend(item.strip() for item in extra if isinstance(item, str) and item.strip())
    indexes = data.get("index")
    if isinstance(indexes, list):
        for entry in indexes:
            if isinstance(entry, Mapping):
                url = entry.get("url")
                if isinstance(url, str) and url.strip():
                    urls.append(url.strip())
    return urls


def check_package_integrity(
    *,
    module_names: tuple[str, ...] | None = None,
    importer: Callable[[str], ModuleType] | None = None,
) -> DoctorCheck:
    """Import every `second_brain.*` module and verify all load cleanly from one package root."""
    pkg_file = getattr(second_brain, "__file__", None)
    pkg_root = Path(pkg_file).resolve().parent if isinstance(pkg_file, str) and pkg_file else None
    import_fn: Callable[[str], ModuleType] = importer if importer is not None else importlib.import_module

    discovered: set[str] = set(REQUIRED_CORE_MODULES)
    if module_names is not None:
        discovered = set(module_names)
    else:
        for mod_info in pkgutil.walk_packages(second_brain.__path__, prefix="second_brain."):
            discovered.add(mod_info.name)

    failures: list[str] = []
    split_roots: list[str] = []
    loaded_count = 0

    for mod_name in sorted(discovered):
        try:
            mod = import_fn(mod_name)
        except Exception as exc:
            failures.append(f"{mod_name} ({type(exc).__name__}: {exc})")
            continue
        loaded_count += 1
        mod_file = getattr(mod, "__file__", None)
        if pkg_root is not None and isinstance(mod_file, str) and mod_file:
            resolved_mod = Path(mod_file).resolve()
            if not resolved_mod.is_relative_to(pkg_root):
                split_roots.append(f"{mod_name} -> {resolved_mod}")

    if failures:
        sample = "; ".join(failures[:3])
        extra = f" (+{len(failures) - 3} more)" if len(failures) > 3 else ""
        return DoctorCheck(
            tag="FAIL",
            check="package",
            detail=f"Broken module import(s): {sample}{extra}. Reinstall via `{REINSTALL_HINT}`.",
        )

    if split_roots:
        sample = "; ".join(split_roots[:3])
        return DoctorCheck(
            tag="FAIL",
            check="package",
            detail=(
                f"Mixed second_brain install roots (expected {pkg_root}): {sample}. "
                f"Clear PYTHONPATH or reinstall via `{REINSTALL_HINT}`."
            ),
        )

    root_label = str(pkg_root) if pkg_root is not None else "unknown root"
    return DoctorCheck(
        tag="PASS",
        check="package",
        detail=f"v{__version__} ({loaded_count} modules OK from {root_label})",
    )


def check_install_environment(
    *,
    env: Mapping[str, str] | None = None,
    sb_binaries: list[Path] | None = None,
) -> DoctorCheck:
    """Detect `PYTHONPATH` overrides and duplicate/shadowed `sb` binaries on `PATH`."""
    active_env = os.environ if env is None else env
    warnings: list[str] = []

    pythonpath = active_env.get("PYTHONPATH", "").strip()
    if pythonpath:
        warnings.append(f"PYTHONPATH is set ({pythonpath}) and may shadow installed modules")

    binaries = (
        sb_binaries
        if sb_binaries is not None
        else _find_binaries_on_path("sb", active_env.get("PATH", ""))
    )
    venv_path = _active_venv_path(active_env)

    if len(binaries) > 1:
        others = ", ".join(str(p) for p in binaries[1:3])
        warnings.append(f"multiple `sb` binaries on PATH ({binaries[0]} shadows {others})")
    elif len(binaries) == 1 and venv_path is not None and binaries[0].is_relative_to(venv_path):
        warnings.append(
            f"active virtualenv ({venv_path}) provides `sb` ({binaries[0]}); "
            "deactivate when testing a global install"
        )

    if warnings:
        return DoctorCheck(tag="WARN", check="install", detail="; ".join(warnings))

    if not binaries:
        return DoctorCheck(
            tag="NOTE",
            check="install",
            detail="`sb` not found on PATH; run `uv tool install .` and `uv tool update-shell`.",
        )

    return DoctorCheck(tag="PASS", check="install", detail=f"sb resolved at {binaries[0]}")


def check_uv_environment(
    *,
    env: Mapping[str, str] | None = None,
    uv_binaries: list[Path] | None = None,
    project_dir: Path | None = None,
    user_config_dir: Path | None = None,
) -> DoctorCheck:
    """Diagnose `uv` availability, venv-scoped `uv`, `uv.toml` syntax/placeholders, and TLS/index config."""
    active_env = os.environ if env is None else env
    found_uv = (
        uv_binaries
        if uv_binaries is not None
        else _find_binaries_on_path("uv", active_env.get("PATH", ""))
    )

    failures: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    # 1. Inspect candidate uv.toml files (explicit UV_CONFIG_FILE, local project uv.toml, user uv.toml)
    candidate_configs: list[tuple[str, Path, bool]] = []
    explicit_cfg = active_env.get("UV_CONFIG_FILE", "").strip()
    if explicit_cfg:
        candidate_configs.append(("UV_CONFIG_FILE", Path(explicit_cfg).expanduser(), True))
    cwd_cfg = (project_dir if project_dir is not None else Path.cwd()) / "uv.toml"
    candidate_configs.append(("local uv.toml", cwd_cfg, False))
    usr_cfg = (
        user_config_dir if user_config_dir is not None else _default_uv_user_config_dir(active_env)
    ) / "uv.toml"
    candidate_configs.append(("user uv.toml", usr_cfg, False))

    seen_cfgs: set[str] = set()
    active_index_sources: list[str] = []
    native_tls_enabled = active_env.get("UV_NATIVE_TLS", "").strip().lower() in ("1", "true", "yes")

    for label, cfg_path, required in candidate_configs:
        key = os.path.normcase(str(cfg_path.resolve())) if cfg_path.exists() else os.path.normcase(str(cfg_path))
        if key in seen_cfgs:
            continue
        seen_cfgs.add(key)

        if not cfg_path.is_file():
            if required:
                warnings.append(f"UV_CONFIG_FILE points to missing file ({cfg_path})")
            continue

        try:
            raw_text = cfg_path.read_text(encoding="utf-8", errors="replace")
            parsed = tomllib.loads(raw_text)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            failures.append(f"invalid {label} ({cfg_path}): {exc}")
            continue

        if parsed.get("native-tls") is True:
            native_tls_enabled = True

        for url in _extract_uv_toml_indexes(parsed):
            lowered = url.lower()
            if any(marker in lowered for marker in _PLACEHOLDER_INDEX_MARKERS):
                warnings.append(
                    f"{label} ({cfg_path}) has an unedited placeholder index URL; "
                    "replace it with your mirror URL or comment it out"
                )
            else:
                active_index_sources.append(f"{label} ({_summarize_index_url(url)})")

    # 2. Check index, TLS CA bundle, and offline env vars
    for env_key in ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_INDEX", "UV_EXTRA_INDEX_URL"):
        val = active_env.get(env_key, "").strip()
        if not val:
            continue
        if any(marker in val.lower() for marker in _PLACEHOLDER_INDEX_MARKERS):
            warnings.append(f"{env_key} contains a placeholder URL")
        else:
            active_index_sources.append(f"{env_key} ({_summarize_index_url(val)})")

    for cert_var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        cert_val = active_env.get(cert_var, "").strip()
        if cert_val and not Path(cert_val).expanduser().is_file():
            warnings.append(f"{cert_var} points to missing CA bundle ({cert_val})")

    if active_env.get("UV_OFFLINE", "").strip().lower() in ("1", "true", "yes"):
        notes.append("UV_OFFLINE enabled (source install requires cached hatchling or a pre-built .whl)")

    # 3. Check venv-scoped uv (`pip install uv` inside a virtualenv)
    venv_path = _active_venv_path(active_env)
    if found_uv and venv_path is not None and found_uv[0].is_relative_to(venv_path):
        notes.append("venv-scoped uv (installed via pip in active venv)")

    if active_index_sources:
        notes.append("index: " + ", ".join(active_index_sources[:2]))
    if native_tls_enabled:
        notes.append("native-tls=on")

    if failures:
        return DoctorCheck(tag="FAIL", check="uv", detail="; ".join(failures))

    if warnings:
        return DoctorCheck(tag="WARN", check="uv", detail="; ".join(warnings))

    if not found_uv:
        suffix = f" ({'; '.join(notes)})" if notes else ""
        return DoctorCheck(
            tag="NOTE",
            check="uv",
            detail=(
                "`uv` not found on PATH (if installed via `pip install uv` in a venv, activate that venv "
                f"to run `uv`, or install a pre-built `.whl` via `pip install --no-index --no-deps`){suffix}."
            ),
        )

    extra = f" ({'; '.join(notes)})" if notes else ""
    return DoctorCheck(tag="PASS", check="uv", detail=f"uv resolved at {found_uv[0]}{extra}")


@dataclass(frozen=True, slots=True, kw_only=True)
class DoctorContext:
    """Injectable environment & dependency parameters for hermetic `run_doctor` execution."""

    registry: Registry | None = None
    workspace: Path | None = None
    client_home_dir: Path | None = None
    env: Mapping[str, str] | None = None
    project_dir: Path | None = None
    user_config_dir: Path | None = None
    importer: Callable[[str], ModuleType] | None = None


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    tag: DoctorTag
    check: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "status": self.tag.lower(),
            "check": self.check,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class DoctorReport:
    checks: tuple[DoctorCheck, ...]

    @property
    def ok(self) -> bool:
        return not any(item.tag == "FAIL" for item in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.ok else "fail",
            "checks": [item.to_dict() for item in self.checks],
        }


def _check_python_runtime() -> DoctorCheck:
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 14):  # noqa: UP036
        return DoctorCheck(tag="PASS", check="python", detail=f"{py_ver} ({sys.executable})")
    return DoctorCheck(tag="FAIL", check="python", detail=f"Python 3.14+ required, found {py_ver}")


def _check_vaults(state: RegistryState) -> list[DoctorCheck]:
    if not state.vaults:
        return [DoctorCheck(tag="SKIP", check="vaults", detail="No vaults registered yet.")]
    try:
        from second_brain.vault import is_v2_vault
    except ImportError as exc:
        return [DoctorCheck(tag="FAIL", check="vaults", detail=f"Unable to import second_brain.vault: {exc}")]

    out: list[DoctorCheck] = []
    for alias, rec in sorted(state.vaults.items()):
        try:
            safe_vault = assert_vault_dir_safe(rec.path)
            if is_v2_vault(safe_vault):
                agents_md = resolve_contained_vault_file(safe_vault, "AGENTS.md")
                agents_size = agents_md.stat().st_size if agents_md.is_file() else 0
                if agents_size > AGENTS_MD_MAX_BYTES:
                    out.append(
                        DoctorCheck(
                            tag="WARN",
                            check=f"vault:{alias}",
                            detail=f"AGENTS.md exceeds 4 KB budget ({agents_size} bytes)",
                        )
                    )
                else:
                    out.append(DoctorCheck(tag="PASS", check=f"vault:{alias}", detail=f"v2 manifest OK ({safe_vault})"))
            else:
                out.append(
                    DoctorCheck(
                        tag="WARN",
                        check=f"vault:{alias}",
                        detail=f"Uninitialized vault (missing v2 manifest): {safe_vault}",
                    )
                )

            try:
                assert_vault_writable(safe_vault, "raw/doctor-probe.txt")
                out.append(
                    DoctorCheck(
                        tag="FAIL",
                        check=f"raw-guard:{alias}",
                        detail="raw/ write guard unexpectedly allowed write!",
                    )
                )
            except PathContainmentError:
                out.append(
                    DoctorCheck(
                        tag="PASS",
                        check=f"raw-guard:{alias}",
                        detail="raw/ immutability guard active",
                    )
                )
        except (SecondBrainError, OSError) as exc:
            out.append(DoctorCheck(tag="FAIL", check=f"vault:{alias}", detail=str(exc)))
    return out


def _check_workspace(state: RegistryState, ws_path: Path) -> DoctorCheck:
    try:
        if not ws_path.exists():
            return DoctorCheck(tag="FAIL", check="workspace", detail=f"Workspace path does not exist: {ws_path}")
        ws_match, vault_match = state.match_workspace_or_vault(ws_path)
        if ws_match is not None:
            wt_note = " (git worktree)" if ws_match.is_worktree else ""
            return DoctorCheck(
                tag="PASS",
                check="workspace",
                detail=f"{ws_path.resolve()} -> vault '{ws_match.vault.alias}'{wt_note}",
            )
        if vault_match is not None:
            return DoctorCheck(
                tag="PASS",
                check="workspace",
                detail=f"{ws_path.resolve()} -> vault '{vault_match.alias}' (direct vault)",
            )
        return DoctorCheck(
            tag="NOTE",
            check="workspace",
            detail=f"{ws_path.resolve()} is not attached to a vault.",
        )
    except (SecondBrainError, OSError) as exc:
        return DoctorCheck(tag="FAIL", check="workspace", detail=str(exc))


def _check_clients(client_home_dir: Path | None) -> list[DoctorCheck]:
    try:
        from second_brain.clients import inspect_all_clients
    except ImportError as exc:
        return [DoctorCheck(tag="FAIL", check="clients", detail=f"Unable to import second_brain.clients: {exc}")]

    out: list[DoctorCheck] = []
    for client_name, status in inspect_all_clients(home_dir=client_home_dir).items():
        if status.installed:
            out.append(DoctorCheck(tag="PASS", check=f"client:{client_name}", detail=f"Installed ({status.destination})"))
        else:
            out.append(
                DoctorCheck(
                    tag="NOTE",
                    check=f"client:{client_name}",
                    detail=f"Not installed; run `sb install --clients {client_name}` to configure.",
                )
            )
    return out


def run_doctor(
    *,
    registry: Registry | None = None,
    workspace: Path | None = None,
    client_home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    project_dir: Path | None = None,
    user_config_dir: Path | None = None,
    importer: Callable[[str], ModuleType] | None = None,
    context: DoctorContext | None = None,
) -> DoctorReport:
    """Execute read-only environment, package, ACL, vault, raw-guard, workspace, and client health checks."""
    if context is not None and any(
        val is not None
        for val in (registry, workspace, client_home_dir, env, project_dir, user_config_dir, importer)
    ):
        raise UsageError("Pass either `context` or individual keyword arguments to run_doctor, not both.")
    ctx = context or DoctorContext(
        registry=registry,
        workspace=workspace,
        client_home_dir=client_home_dir,
        env=env,
        project_dir=project_dir,
        user_config_dir=user_config_dir,
        importer=importer,
    )
    checks: list[DoctorCheck] = [
        _check_python_runtime(),
        check_package_integrity(importer=ctx.importer),
        check_install_environment(env=ctx.env),
        check_uv_environment(
            env=ctx.env,
            project_dir=ctx.project_dir,
            user_config_dir=ctx.user_config_dir,
        ),
    ]

    reg = ctx.registry or Registry()
    state: RegistryState | None = None
    try:
        state = reg.load()
        checks.append(
            DoctorCheck(
                tag="PASS",
                check="registry",
                detail=f"{reg.registry_path} ({len(state.vaults)} vaults, {len(state.attachments)} attachments)",
            )
        )
    except (SecondBrainError, OSError) as exc:
        checks.append(DoctorCheck(tag="FAIL", check="registry", detail=str(exc)))

    if state is not None:
        checks.extend(_check_vaults(state))
        ws_path = ctx.workspace if ctx.workspace is not None else Path.cwd()
        checks.append(_check_workspace(state, ws_path))

    checks.extend(_check_clients(ctx.client_home_dir))
    return DoctorReport(checks=tuple(checks))
