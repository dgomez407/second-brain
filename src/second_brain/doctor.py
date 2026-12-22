"""Deep health-check module (`sb doctor`) with injectable registry and client home directory."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any, Literal

from second_brain.errors import SecondBrainError
from second_brain.paths import (
    PathContainmentError,
    assert_vault_dir_safe,
    assert_vault_writable,
    resolve_contained_vault_file,
)
from second_brain.registry import Registry
from second_brain.vault import is_v2_vault

__all__ = [
    "DoctorCheck",
    "DoctorReport",
    "DoctorTag",
    "run_doctor",
]

DoctorTag = Literal["PASS", "WARN", "SKIP", "NOTE", "FAIL"]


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


def run_doctor(
    *,
    registry: Registry | None = None,
    workspace: Path | None = None,
    client_home_dir: Path | None = None,
) -> DoctorReport:
    """Execute read-only environment, ACL, vault, raw-guard, workspace, and client health checks."""
    from second_brain.clients import inspect_all_clients

    checks: list[DoctorCheck] = []

    def add(tag: DoctorTag, name: str, detail: str) -> None:
        checks.append(DoctorCheck(tag=tag, check=name, detail=detail))

    # 1. Python 3.14+ check
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 14):  # noqa: UP036
        add("PASS", "python", f"{py_ver} ({sys.executable})")
    else:
        add("FAIL", "python", f"Python 3.14+ required, found {py_ver}")

    # 2. Private registry ACL & state (`reg.load()` verifies home_dir and registry.json ACLs)
    reg = registry or Registry()
    state = None
    try:
        state = reg.load()
        add(
            "PASS",
            "registry",
            f"{reg.registry_path} ({len(state.vaults)} vaults, {len(state.attachments)} attachments)",
        )
    except (SecondBrainError, OSError) as exc:
        add("FAIL", "registry", str(exc))

    # 3. Registered vaults, rule budget & raw/ containment self-test
    if state is not None:
        if not state.vaults:
            add("SKIP", "vaults", "No vaults registered yet.")
        for alias, rec in sorted(state.vaults.items()):
            try:
                safe_vault = assert_vault_dir_safe(rec.path)
                if is_v2_vault(safe_vault):
                    agents_md = resolve_contained_vault_file(safe_vault, "AGENTS.md")
                    if agents_md.is_file() and agents_md.stat().st_size > 4096:
                        add(
                            "WARN",
                            f"vault:{alias}",
                            f"AGENTS.md exceeds 4 KB budget ({agents_md.stat().st_size} bytes)",
                        )
                    else:
                        add("PASS", f"vault:{alias}", f"v2 manifest OK ({safe_vault})")
                else:
                    add("WARN", f"vault:{alias}", f"Uninitialized vault (missing v2 manifest): {safe_vault}")

                try:
                    assert_vault_writable(safe_vault, "raw/doctor-probe.txt")
                    add("FAIL", f"raw-guard:{alias}", "raw/ write guard unexpectedly allowed write!")
                except PathContainmentError:
                    add("PASS", f"raw-guard:{alias}", "raw/ immutability guard active")
            except (SecondBrainError, OSError) as exc:
                add("FAIL", f"vault:{alias}", str(exc))

    # 4. Workspace resolution check (reuse loaded state snapshot; isolate path/OS faults)
    ws_path = workspace if workspace is not None else Path.cwd()
    if state is not None:
        try:
            if not ws_path.exists():
                add("FAIL", "workspace", f"Workspace path does not exist: {ws_path}")
            else:
                ws_match, vault_match = state.match_workspace_or_vault(ws_path)
                if ws_match is not None:
                    wt_note = " (git worktree)" if ws_match.is_worktree else ""
                    add(
                        "PASS",
                        "workspace",
                        f"{ws_path.resolve()} -> vault '{ws_match.vault.alias}'{wt_note}",
                    )
                elif vault_match is not None:
                    add(
                        "PASS",
                        "workspace",
                        f"{ws_path.resolve()} -> vault '{vault_match.alias}' (direct vault)",
                    )
                else:
                    add("NOTE", "workspace", f"{ws_path.resolve()} is not attached to a vault.")
        except (SecondBrainError, OSError) as exc:
            add("FAIL", "workspace", str(exc))

    # 5. Native client adapters (hermetic via optional client_home_dir)
    for client_name, status in inspect_all_clients(home_dir=client_home_dir).items():
        if status.installed:
            add("PASS", f"client:{client_name}", f"Installed ({status.destination})")
        else:
            add(
                "NOTE",
                f"client:{client_name}",
                f"Not installed; run `sb install --clients {client_name}` to configure.",
            )

    return DoctorReport(checks=tuple(checks))
