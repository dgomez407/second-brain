"""Client-neutral lifecycle hook adapter supporting Antigravity (`agy`) and Claude Code contracts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Protocol, assert_never
import zipimport

import second_brain

from second_brain.errors import SecondBrainError, UsageError
from second_brain.paths import (
    VAULT_PROTECTED_DIRS,
    VAULT_PROTECTED_EXACT,
    PathContainmentError,
    assert_vault_dir_safe,
    assert_vault_writable,
    is_symlink_or_junction,
    normalize_user_path,
    path_is_lexically_inside,
)
from second_brain.registry import Registry, RegistryState, ResolvedWorkspace, VaultRecord
from second_brain.security import loads_json_safe, scrubbed_env
from second_brain.tool_schema import (
    FILE_MUTATION_TOOLS,
    SHELL_TOOLS,
    extract_shell_command_arg,
    extract_target_path_arg,
)

__all__ = [
    "AGY_PRE_TOOL_MATCHER",
    "CLAUDE_PRE_TOOL_MATCHER",
    "MINIAGENT_PRE_TOOL_MATCHER",
    "CaptureWorkerSpawner",
    "HookClient",
    "HookDecision",
    "HookEvent",
    "handle_pre_invocation",
    "handle_pre_tool",
    "handle_stop",
    "run_hook_stdin",
]

class HookEvent(StrEnum):
    PRE_INVOCATION = "pre-invocation"
    PRE_TOOL = "pre-tool"
    STOP = "stop"


class HookClient(StrEnum):
    AGY = "agy"
    CLAUDE = "claude"


# Shared canonical matcher strings consumed by `clients/agy.py`, `clients/claude.py`, and `clients/miniagent.py`
AGY_PRE_TOOL_MATCHER = (
    "write_file|edit_file|delete_file|write_to_file|"
    "replace_file_content|multi_replace_file_content|run_command"
)
CLAUDE_PRE_TOOL_MATCHER = "Write|Edit|MultiEdit|NotebookEdit|Bash"
MINIAGENT_PRE_TOOL_MATCHER = "write_file|edit_file|delete_file|run_command"

# Unified shell-guard policy (derived from VAULT_PROTECTED_EXACT and VAULT_PROTECTED_DIRS)
_SHELL_LEAD_DELIM = r"(?:^|[\s'\"/\\;`&|(><=])"
_SHELL_TRAIL_DELIM = r"(?:$|[\s'\";&|)><])"
_SHELL_DIR_TRAIL_DELIM = r"(?:[/\\]|$|[\s'\";&|)><])"
_RAW_SHELL_RE = re.compile(rf"(?i){_SHELL_LEAD_DELIM}raw{_SHELL_DIR_TRAIL_DELIM}")
_PROTECTED_SHELL_ALTERNATIVES = "|".join(
    sorted(
        {
            *(
                f"{re.escape(name)}{_SHELL_TRAIL_DELIM}"
                for name in VAULT_PROTECTED_EXACT
            ),
            *(
                f"{re.escape(d.rstrip('/'))}{_SHELL_DIR_TRAIL_DELIM}"
                for d in VAULT_PROTECTED_DIRS
            ),
        }
    )
)
_PROTECTED_SHELL_RE = re.compile(
    rf"(?i){_SHELL_LEAD_DELIM}(?:{_PROTECTED_SHELL_ALTERNATIVES})"
)

_SHELL_ARG_TOKEN = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\S+)"""
_GIT_GLOBAL_OPTS = (
    rf"(?:\s+(?:-[cC]\s+{_SHELL_ARG_TOKEN}"
    rf"|--git-dir(?:=|\s+){_SHELL_ARG_TOKEN}"
    rf"|--work-tree(?:=|\s+){_SHELL_ARG_TOKEN}"
    rf"|--namespace(?:=|\s+){_SHELL_ARG_TOKEN}"
    rf"|--super-prefix(?:=|\s+){_SHELL_ARG_TOKEN}"
    rf"|--bare|--no-pager|-p|--paginate|--literal-pathspecs"
    rf"|--glob-pathspecs|--noglob-pathspecs|--icase-pathspecs))*"
)
_GIT_CMD_PREFIX = rf"(?:^|[\s;&|()])git(?:\.exe)?{_GIT_GLOBAL_OPTS}"

_SHELL_MUTATION_VERBS_RE = re.compile(
    r"(?i)(?:\b(?:rm|rmdir|del|erase|unlink|mv|move|rename|ren|cp|copy|ln|dd|install|tee|truncate|"
    r"chmod|chown|touch|remove-item|ri|move-item|mi|rename-item|rni|set-content|sc|add-content|ac|"
    r"out-file|clear-content|clc|new-item|ni|sed\s+-i|perl\s+-i|"
    r"python(?:3(?:\.\d+)?)?(?:\.exe)?\s+-c|py(?:\.exe)?\s+(?:-\d(?:\.\d+)?\s+)?-c)\b|>>?)"
)
_GIT_MUTATION_SUBCMD_RE = re.compile(
    rf"(?i){_GIT_CMD_PREFIX}\s+(?:rm|mv|checkout|restore|reset|clean)\b"
)
_GIT_CONFIG_SEG_RE = re.compile(rf"(?i){_GIT_CMD_PREFIX}\s+config\b(.*)$")
_GIT_CONFIG_READONLY_RE = re.compile(
    r"(?i)(?:^|\s)(?:--get(?:-all|-regexp|-urlmatch|-color(?:bool)?)?|--list|-l|--help|-h)\b"
)
_GIT_CONFIG_MUTATE_FLAG_RE = re.compile(
    r"(?i)(?:^|\s)(?:--unset(?:-all)?|--add|--replace-all|--rename-section|--remove-section|--edit|-e|set|unset)\b"
)


def _shell_touches_raw_segment(command: str) -> bool:
    return bool(_RAW_SHELL_RE.search(command))


def _shell_touches_protected_vault_segment(command: str) -> bool:
    return bool(_PROTECTED_SHELL_RE.search(command))


def _matches_vault_path_in_command(
    command: str,
    vault_root: Path,
    workspace_paths: Sequence[Path] = (),
) -> bool:
    cmd_norm = re.sub(r"/+", "/", command.replace("\\", "/").lower())
    resolved = vault_root.resolve()
    v_posix = resolved.as_posix().lower()
    if v_posix in cmd_norm:
        return True
    if len(v_posix) >= 3 and v_posix[1] == ":" and v_posix[2] == "/":
        msys_form = f"/{v_posix[0]}{v_posix[2:]}"
        if msys_form in cmd_norm:
            return True
    try:
        home_rel = resolved.relative_to(Path.home().resolve()).as_posix().lower()
        for home_prefix in ("~/", "$home/", "${home}/", "%userprofile%/", "$env:userprofile/"):
            if f"{home_prefix}{home_rel}" in cmd_norm:
                return True
    except ValueError:
        pass
    for ws in workspace_paths:
        try:
            rel_from_ws = os.path.relpath(resolved, ws.resolve()).replace("\\", "/").lower()
        except ValueError:
            continue
        if rel_from_ws and rel_from_ws != "." and rel_from_ws in cmd_norm:
            return True
    return False


def _shell_mutates_git_config(cmd: str) -> bool:
    """Return True if any command segment runs a mutating `git config` invocation."""
    for seg in re.split(r"[;\r\n|&]+", cmd):
        m = _GIT_CONFIG_SEG_RE.search(seg)
        if not m:
            continue
        rest = m.group(1)
        if _GIT_CONFIG_MUTATE_FLAG_RE.search(rest) or not _GIT_CONFIG_READONLY_RE.search(rest):
            return True
    return False


def _shell_has_mutation_verb(cmd: str) -> bool:
    return bool(_SHELL_MUTATION_VERBS_RE.search(cmd) or _GIT_MUTATION_SUBCMD_RE.search(cmd))


class CaptureWorkerSpawner(Protocol):
    """Typed seam for spawning the detached Stop-hook Breadcrumb worker."""

    def __call__(
        self,
        *,
        vault_root: Path,
        workspace_root: Path,
        conversation_id: str,
        transcript_path: Path,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class HookDecision:
    """Client-neutral PreToolUse policy decision."""

    allow: bool
    reason: str | None = None


class _HookWire(Protocol):
    """Internal wire dialect seam separating harness JSON framing from guard policy."""

    def matches_payload(self, payload: dict[str, Any], *, for_stop: bool = False) -> bool: ...

    def extract_pre_tool(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None: ...

    def encode_pre_tool(self, decision: HookDecision) -> dict[str, Any]: ...

    def extract_stop(self, payload: dict[str, Any]) -> tuple[str, str] | None: ...

    def encode_stop_allow(self) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class _AgyWire:
    def matches_payload(self, payload: dict[str, Any], *, for_stop: bool = False) -> bool:
        if for_stop:
            return "conversationId" in payload or "transcriptPath" in payload
        return "toolCall" in payload

    def extract_pre_tool(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        tool_call = payload.get("toolCall")
        if isinstance(tool_call, dict):
            name = tool_call.get("name")
            args = tool_call.get("args", {})
            if isinstance(name, str) and name.strip() and isinstance(args, dict):
                return (name.strip(), args)
        return None

    def encode_pre_tool(self, decision: HookDecision) -> dict[str, Any]:
        if decision.allow:
            return {"decision": "allow"}
        return {"decision": "deny", "reason": decision.reason or ""}

    def extract_stop(self, payload: dict[str, Any]) -> tuple[str, str] | None:
        conv_id = payload.get("conversationId")
        transcript_raw = payload.get("transcriptPath")
        if (
            isinstance(conv_id, str)
            and conv_id.strip()
            and isinstance(transcript_raw, str)
            and transcript_raw.strip()
        ):
            return (conv_id.strip(), transcript_raw.strip())
        return None

    def encode_stop_allow(self) -> dict[str, Any]:
        return {"decision": "allow"}


@dataclass(frozen=True, slots=True)
class _ClaudeWire:
    def matches_payload(self, payload: dict[str, Any], *, for_stop: bool = False) -> bool:
        if for_stop:
            return (
                "session_id" in payload
                or "transcript_path" in payload
                or payload.get("hook_event_name") == "Stop"
            )
        return "tool_name" in payload or payload.get("hook_event_name") == "PreToolUse"

    def extract_pre_tool(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        name = payload.get("tool_name")
        args = payload.get("tool_input", {})
        if isinstance(name, str) and name.strip() and isinstance(args, dict):
            return (name.strip(), args)
        return None

    def encode_pre_tool(self, decision: HookDecision) -> dict[str, Any]:
        inner: dict[str, Any] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if decision.allow else "deny",
        }
        if decision.reason:
            inner["permissionDecisionReason"] = decision.reason
        return {"hookSpecificOutput": inner}

    def extract_stop(self, payload: dict[str, Any]) -> tuple[str, str] | None:
        conv_id = payload.get("session_id")
        transcript_raw = payload.get("transcript_path")
        if (
            isinstance(conv_id, str)
            and conv_id.strip()
            and isinstance(transcript_raw, str)
            and transcript_raw.strip()
        ):
            return (conv_id.strip(), transcript_raw.strip())
        return None

    def encode_stop_allow(self) -> dict[str, Any]:
        return {}


_AGY_WIRE: _HookWire = _AgyWire()
_CLAUDE_WIRE: _HookWire = _ClaudeWire()


def _select_wire(
    *,
    client: HookClient | str | None,
    payload: Any,
    for_stop: bool = False,
) -> _HookWire:
    if client is not None:
        try:
            client_enum = HookClient(client)
        except ValueError:
            raise UsageError(f"Unknown hook client: {client!r}") from None
        match client_enum:
            case HookClient.CLAUDE:
                return _CLAUDE_WIRE
            case HookClient.AGY:
                return _AGY_WIRE
            case _:
                assert_never(client_enum)
    if isinstance(payload, dict):
        for wire in (_CLAUDE_WIRE, _AGY_WIRE):
            if wire.matches_payload(payload, for_stop=for_stop):
                return wire
    return _AGY_WIRE


def _extract_workspace_paths(payload: dict[str, Any]) -> list[Path]:
    out: list[Path] = []
    seen: set[Path] = set()

    raw_list = payload.get("workspacePaths")
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, str) or not item.strip():
                continue
            try:
                cand = normalize_user_path(item)
            except PathContainmentError:
                continue
            if cand.exists():
                resolved = cand.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    out.append(resolved)

    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        cwd_cand: Path | None
        try:
            cwd_cand = normalize_user_path(raw_cwd)
        except PathContainmentError:
            cwd_cand = None
        if cwd_cand is not None and cwd_cand.exists():
            resolved = cwd_cand.resolve()
            if resolved not in seen:
                seen.add(resolved)
                out.append(resolved)

    return out


def _first_resolved_workspace(
    state: RegistryState,
    workspace_paths: list[Path],
) -> ResolvedWorkspace | None:
    for ws in workspace_paths:
        resolved = state.match_workspace(ws)
        if resolved is not None:
            return resolved
    return None


def handle_pre_invocation(
    payload: Any,
    *,
    registry: Registry | None = None,
) -> dict[str, Any]:
    """Inject a compact Brief on the first invocation (`invocationNum == 0`, proto3 omitted)."""
    if not isinstance(payload, dict):
        return {}
    inv_num = payload.get("invocationNum", 0)
    if isinstance(inv_num, bool) or inv_num != 0:
        return {}

    workspace_paths = _extract_workspace_paths(payload)
    if not workspace_paths:
        return {}

    reg = registry or Registry()
    resolved = _first_resolved_workspace(reg.load(), workspace_paths)
    if resolved is None:
        return {}
    try:
        assert_vault_dir_safe(resolved.vault.path)
    except PathContainmentError:
        return {}

    from second_brain.workspace import build_layer1_brief

    brief = build_layer1_brief(
        resolved.vault.path,
        vault_alias=resolved.vault.alias,
        workspace_root=resolved.matched_root,
        project=resolved.attachment.project,
    )
    return {"injectSteps": [{"ephemeralMessage": brief}]}


def _normalize_shell_for_inspection(command: str) -> str:
    return re.sub(r"[\\`]\r?\n", " ", command)


def _collect_relevant_vaults(
    state: RegistryState,
    workspace_paths: list[Path],
) -> tuple[list[VaultRecord], bool]:
    vaults = list(state.vaults.values())
    ws_in_vault = any(state.match_vault(ws) is not None for ws in workspace_paths)
    return vaults, ws_in_vault


def _evaluate_pre_tool(
    tool_name: str,
    tool_args: dict[str, Any],
    workspace_paths: list[Path],
    *,
    registry: Registry | None = None,
) -> HookDecision:
    """Pure client-neutral PreToolUse guard policy."""
    tool_low = tool_name.lower()
    reg = registry or Registry()
    vaults, ws_in_vault = _collect_relevant_vaults(reg.load(), workspace_paths)
    if not vaults:
        return HookDecision(allow=True)

    # 1. File-mutation tools (evaluate unresolved path BEFORE .resolve() so symlinks inside vault are caught)
    if tool_low in FILE_MUTATION_TOOLS:
        raw_target = extract_target_path_arg(tool_args)
        if not raw_target:
            return HookDecision(allow=True)
        try:
            cand = normalize_user_path(raw_target)
        except PathContainmentError as exc:
            return HookDecision(allow=False, reason=f"Unsafe target path blocked: {exc}")

        if not cand.is_absolute() and not workspace_paths:
            return HookDecision(
                allow=False,
                reason=(
                    "[Second Brain Guard] Relative file target cannot be verified without "
                    "workspacePaths or cwd."
                ),
            )

        candidates: list[Path] = (
            [cand] if cand.is_absolute() else [ws / cand for ws in workspace_paths]
        )
        for unres_target in candidates:
            for vault in vaults:
                vault_root = vault.path.resolve()
                in_lexical = path_is_lexically_inside(unres_target, vault.path)
                in_resolved = False
                if not in_lexical:
                    try:
                        unres_target.resolve().relative_to(vault_root)
                        in_resolved = True
                    except (ValueError, OSError):
                        in_resolved = False
                if not (in_lexical or in_resolved):
                    continue
                try:
                    assert_vault_writable(vault.path, unres_target)
                except PathContainmentError as exc:
                    return HookDecision(allow=False, reason=f"[Second Brain Guard] {exc}")
        return HookDecision(allow=True)

    # 2. Shell command tools (unified fail-closed shell-guard seam)
    if tool_low in SHELL_TOOLS:
        raw_cmd = extract_shell_command_arg(tool_args)
        if not raw_cmd:
            return HookDecision(allow=True)
        cmd = _normalize_shell_for_inspection(raw_cmd)
        git_cfg_mutation = _shell_mutates_git_config(cmd)
        if not git_cfg_mutation and not _shell_has_mutation_verb(cmd):
            return HookDecision(allow=True)

        touches_raw = _shell_touches_raw_segment(cmd)
        touches_protected = _shell_touches_protected_vault_segment(cmd)

        for vault in vaults:
            if _matches_vault_path_in_command(cmd, vault.path, workspace_paths=workspace_paths) and (
                git_cfg_mutation or touches_raw or touches_protected
            ):
                return HookDecision(
                    allow=False,
                    reason=(
                        f"[Second Brain Guard] Shell mutation targeting protected vault "
                        f"path in '{vault.alias}' is blocked."
                    ),
                )

        if not workspace_paths and (git_cfg_mutation or touches_raw or touches_protected):
            return HookDecision(
                allow=False,
                reason=(
                    "[Second Brain Guard] Shell mutation targeting protected vault path "
                    "cannot be verified without workspacePaths or cwd."
                ),
            )

        if ws_in_vault:
            if git_cfg_mutation:
                return HookDecision(
                    allow=False,
                    reason="[Second Brain Guard] Mutating git config inside a vault is blocked.",
                )
            if touches_raw:
                return HookDecision(
                    allow=False,
                    reason="[Second Brain Guard] Shell mutation targeting immutable raw/ is blocked.",
                )
            if touches_protected:
                return HookDecision(
                    allow=False,
                    reason=(
                        "[Second Brain Guard] Shell mutation targeting protected vault "
                        "control-plane path is blocked."
                    ),
                )

    return HookDecision(allow=True)


def handle_pre_tool(
    payload: Any,
    *,
    registry: Registry | None = None,
    client: HookClient | str | None = None,
) -> dict[str, Any]:
    """Enforce `raw/`, `memory.md`, and vault control-plane immutability on `PreToolUse`."""
    wire = _select_wire(client=client, payload=payload, for_stop=False)
    if not isinstance(payload, dict):
        return wire.encode_pre_tool(
            HookDecision(allow=False, reason="Malformed PreToolUse payload (expected JSON object).")
        )

    extracted = wire.extract_pre_tool(payload)
    if extracted is None:
        return wire.encode_pre_tool(
            HookDecision(
                allow=False,
                reason="Malformed PreToolUse payload (missing toolCall or tool_name/tool_input).",
            )
        )

    tool_name, tool_args = extracted
    workspace_paths = _extract_workspace_paths(payload)
    decision = _evaluate_pre_tool(tool_name, tool_args, workspace_paths, registry=registry)
    return wire.encode_pre_tool(decision)


def _build_capture_worker_cmd(
    *,
    vault_root: Path,
    workspace_root: Path,
    conversation_id: str,
    transcript_path: Path,
) -> list[str]:
    loader = getattr(second_brain, "__loader__", None)
    if isinstance(loader, zipimport.zipimporter) and Path(loader.archive).is_file():
        prefix = [sys.executable, str(Path(loader.archive).resolve())]
    else:
        prefix = [sys.executable, "-m", "second_brain"]
    return [
        *prefix,
        "_capture-worker",
        "--vault",
        str(vault_root),
        "--workspace",
        str(workspace_root),
        "--conversation-id",
        conversation_id,
        "--transcript",
        str(transcript_path),
    ]


def _default_spawn_capture_worker(
    *,
    vault_root: Path,
    workspace_root: Path,
    conversation_id: str,
    transcript_path: Path,
) -> None:
    cmd = _build_capture_worker_cmd(
        vault_root=vault_root,
        workspace_root=workspace_root,
        conversation_id=conversation_id,
        transcript_path=transcript_path,
    )
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": scrubbed_env(),
    }
    if sys.platform == "win32":
        detached = int(getattr(subprocess, "DETACHED_PROCESS", 0x00000008))
        new_group = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
        no_window = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        kwargs["creationflags"] = detached | new_group | no_window
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def handle_stop(
    payload: Any,
    *,
    registry: Registry | None = None,
    spawn_worker: CaptureWorkerSpawner | None = None,
    client: HookClient | str | None = None,
) -> dict[str, Any]:
    """Spawn a detached episodic capture worker on `Stop` ONLY when `--auto-capture` is enabled."""
    wire = _select_wire(client=client, payload=payload, for_stop=True)
    allow_resp = wire.encode_stop_allow()
    if not isinstance(payload, dict):
        return allow_resp

    workspace_paths = _extract_workspace_paths(payload)
    if not workspace_paths:
        return allow_resp

    stop_fields = wire.extract_stop(payload)
    if stop_fields is None:
        return allow_resp
    conv_id, transcript_raw = stop_fields

    reg = registry or Registry()
    resolved = _first_resolved_workspace(reg.load(), workspace_paths)
    if resolved is None or not resolved.attachment.auto_capture:
        return allow_resp
    try:
        assert_vault_dir_safe(resolved.vault.path)
    except PathContainmentError:
        return allow_resp

    try:
        transcript_path = normalize_user_path(transcript_raw)
    except PathContainmentError:
        return allow_resp
    if is_symlink_or_junction(transcript_path) or not transcript_path.is_file():
        return allow_resp

    spawner: CaptureWorkerSpawner = spawn_worker or _default_spawn_capture_worker
    try:
        spawner(
            vault_root=resolved.vault.path,
            workspace_root=resolved.matched_root.resolve(),
            conversation_id=conv_id,
            transcript_path=transcript_path,
        )
    except OSError:
        pass

    return allow_resp


def run_hook_stdin(
    hook_name: HookEvent | str,
    *,
    raw_stdin: str | bytes,
    registry: Registry | None = None,
    client: HookClient | str | None = None,
) -> dict[str, Any]:
    """Parse stdin JSON safely and dispatch to the requested hook handler (fail-closed on pre-tool)."""
    try:
        event = HookEvent(hook_name)
    except ValueError:
        raise UsageError(f"Unknown hook event: {hook_name!r}") from None

    client_enum: HookClient | None = None
    if client is not None:
        try:
            client_enum = HookClient(client)
        except ValueError:
            raise UsageError(f"Unknown hook client: {client!r}") from None

    wire = _select_wire(client=client_enum, payload=None, for_stop=(event == HookEvent.STOP))
    try:
        payload = loads_json_safe(raw_stdin) if raw_stdin.strip() else {}
        wire = _select_wire(client=client_enum, payload=payload, for_stop=(event == HookEvent.STOP))
        match event:
            case HookEvent.PRE_INVOCATION:
                return handle_pre_invocation(payload, registry=registry)
            case HookEvent.PRE_TOOL:
                return handle_pre_tool(payload, registry=registry, client=client_enum)
            case HookEvent.STOP:
                return handle_stop(payload, registry=registry, client=client_enum)
            case _:
                assert_never(event)
    except (SecondBrainError, OSError) as exc:
        match event:
            case HookEvent.PRE_TOOL:
                return wire.encode_pre_tool(
                    HookDecision(
                        allow=False,
                        reason=f"[Second Brain Guard] Fail-closed PreToolUse error: {exc}",
                    )
                )
            case HookEvent.STOP:
                return wire.encode_stop_allow()
            case HookEvent.PRE_INVOCATION:
                return {}
            case _:
                assert_never(event)
