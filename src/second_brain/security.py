"""OS private-storage checks, hardened JSON parsing, secret scanning, and env scrubbing."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from second_brain.errors import SecondBrainError
from second_brain.paths import is_symlink_or_junction

__all__ = [
    "SECRET_PATTERN_SPECS",
    "SecretFinding",
    "SecurityValidationError",
    "check_private_storage",
    "ensure_private_dir",
    "is_regular_non_hardlinked_file",
    "loads_json_safe",
    "scan_secrets",
    "scrub_secrets",
    "scrubbed_env",
]


class SecurityValidationError(SecondBrainError):
    """Raised when storage permissions, JSON input, or secret checks fail."""


@dataclass(frozen=True, slots=True)
class SecretFinding:
    """A single detected secret pattern match (never stores the raw secret value)."""

    kind: str
    line: int
    preview: str


SECRET_PATTERN_SPECS: tuple[tuple[str, str], ...] = (
    ("private_key", r"-----BEGIN (?:[A-Z0-9 -]*?)PRIVATE KEY-----"),
    ("github_token", r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ("aws_access_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("google_api_key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("slack_token", r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
    ("api_sk_token", r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"),
    ("bearer_token", r"(?i)\bAuthorization\s*:\s*Bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    ("url_credentials", r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]{1,64}:[^/\s@]{6,128}@"),
    (
        "secret_assignment",
        r"""(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|password|passwd|private[_-]?key)\b\s*[:=]\s*['"]?([A-Za-z0-9._~+/=-]{12,})['"]?""",
    ),
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern)) for kind, pattern in SECRET_PATTERN_SPECS
)

_SENSITIVE_ENV_RE = re.compile(
    r"(?i)(?:^|_)(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|CREDENTIALS|AUTH|COOKIE|PRIVATE)$"
    r"|^(?:AWS_|GITHUB_TOKEN|GH_TOKEN|OPENAI_|ANTHROPIC_|GEMINI_API_KEY|GOOGLE_API_KEY|HF_TOKEN|SLACK_)"
)

# Allowed extra Windows trustee SIDs on owner-private storage:
# Owner Rights (S-1-3-4), Local SYSTEM (S-1-5-18), Builtin Administrators (S-1-5-32-544).
_ALLOWED_WINDOWS_EXTRA_SIDS: frozenset[str] = frozenset(
    {
        "S-1-3-4",
        "S-1-5-18",
        "S-1-5-32-544",
    }
)


def is_regular_non_hardlinked_file(path: Path) -> bool:
    """Return True if *path* is a regular file with link count 1 and no symlink/junction."""
    if not os.path.lexists(path) or is_symlink_or_junction(path):
        return False
    if not path.is_file():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    return st.st_nlink == 1


def _check_windows_private_acl(path: Path) -> None:
    """Verify Windows file/directory ownership and DACL allow only current user + SYSTEM/Admins."""
    if sys.platform != "win32":
        return

    import ctypes
    from ctypes import POINTER, byref, c_ubyte, c_uint32, c_void_p, c_wchar_p, create_string_buffer
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    ctypes_any: Any = ctypes
    security: Any = ctypes_any.WinDLL("advapi32", use_last_error=True)
    kernel: Any = ctypes_any.WinDLL("kernel32", use_last_error=True)

    security.OpenProcessToken.argtypes = [HANDLE, DWORD, POINTER(HANDLE)]
    security.OpenProcessToken.restype = BOOL
    security.GetTokenInformation.argtypes = [HANDLE, DWORD, c_void_p, DWORD, POINTER(DWORD)]
    security.GetTokenInformation.restype = BOOL
    security.GetNamedSecurityInfoW.argtypes = [
        c_wchar_p,
        DWORD,
        DWORD,
        POINTER(c_void_p),
        POINTER(c_void_p),
        POINTER(c_void_p),
        POINTER(c_void_p),
        POINTER(c_void_p),
    ]
    security.GetNamedSecurityInfoW.restype = DWORD
    security.EqualSid.argtypes = [c_void_p, c_void_p]
    security.EqualSid.restype = BOOL
    security.GetAclInformation.argtypes = [c_void_p, c_void_p, DWORD, DWORD]
    security.GetAclInformation.restype = BOOL
    security.GetAce.argtypes = [c_void_p, DWORD, POINTER(c_void_p)]
    security.GetAce.restype = BOOL
    security.ConvertSidToStringSidW.argtypes = [c_void_p, POINTER(c_wchar_p)]
    security.ConvertSidToStringSidW.restype = BOOL
    kernel.CloseHandle.argtypes = [HANDLE]
    kernel.CloseHandle.restype = BOOL
    kernel.LocalFree.argtypes = [c_void_p]
    kernel.LocalFree.restype = c_void_p

    with ExitStack() as stack:
        token = HANDLE()
        # TOKEN_QUERY = 8, TokenUser = 1
        if not security.OpenProcessToken(HANDLE(-1), 8, byref(token)):
            raise SecurityValidationError("Unable to verify Windows account token.")
        stack.callback(kernel.CloseHandle, token)

        size = DWORD()
        user_buf = create_string_buffer(512)
        if not security.GetTokenInformation(token, 1, user_buf, len(user_buf), byref(size)):
            raise SecurityValidationError("Unable to identify Windows account SID.")

        owner = c_void_p()
        acl = c_void_p()
        descriptor = c_void_p()
        # SE_FILE_OBJECT = 1, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION = 5
        err = security.GetNamedSecurityInfoW(
            c_wchar_p(str(path)),
            1,
            5,
            byref(owner),
            None,
            byref(acl),
            None,
            byref(descriptor),
        )
        if err != 0:
            raise SecurityValidationError(f"Unable to read Windows ACL for {path} (err={err}).")
        stack.callback(kernel.LocalFree, descriptor)

        user_sid = c_void_p.from_buffer(user_buf)
        if not owner or not acl or not security.EqualSid(owner, user_sid):
            raise SecurityValidationError(f"Expected private storage owned by current user: {path}")

        # ACL_SIZE_INFORMATION = 2 (AceCount, AclBytesInUse, AclBytesFree)
        acl_info = (c_uint32 * 3)()
        if not security.GetAclInformation(acl, acl_info, 12, 2):
            raise SecurityValidationError("Unable to inspect Windows DACL entries.")

        for index in range(int(acl_info[0])):
            ace = c_void_p()
            if not security.GetAce(acl, index, byref(ace)):
                raise SecurityValidationError("Unreadable Windows ACE entry.")
            if ace.value is None:
                raise SecurityValidationError("Null Windows ACE pointer.")
            ace_type = c_ubyte.from_address(ace.value).value
            if ace_type == 1:  # ACCESS_DENIED_ACE_TYPE
                continue
            if ace_type != 0:  # ACCESS_ALLOWED_ACE_TYPE
                raise SecurityValidationError(
                    f"Unsupported Windows ACE type {ace_type} on private storage: {path}"
                )
            sid_ptr = c_void_p(ace.value + 8)  # ACCESS_ALLOWED_ACE.SidStart
            if security.EqualSid(owner, sid_ptr):
                continue
            sid_str = c_wchar_p()
            if not security.ConvertSidToStringSidW(sid_ptr, byref(sid_str)):
                raise SecurityValidationError("Unable to resolve Windows trustee SID.")
            try:
                if sid_str.value not in _ALLOWED_WINDOWS_EXTRA_SIDS:
                    raise SecurityValidationError(
                        f"Additional Windows account ({sid_str.value}) has access to private storage: {path}"
                    )
            finally:
                kernel.LocalFree(sid_str)


def check_private_storage(path: Path) -> None:
    """Require owner-only permissions on *path* (POSIX 0o700/0o600; Windows owner/SYSTEM/Admins)."""
    if not os.path.lexists(path):
        raise SecurityValidationError(f"Private storage path does not exist: {path}")
    if is_symlink_or_junction(path):
        raise SecurityValidationError(f"Private storage path must not be a symlink or junction: {path}")
    if path.is_file() and path.stat().st_nlink != 1:
        raise SecurityValidationError(f"Private storage file must not be hardlinked: {path}")

    if sys.platform == "win32":
        _check_windows_private_acl(path)
        return

    st = path.stat()
    getuid = getattr(os, "getuid", None)
    if callable(getuid) and st.st_uid != getuid():
        raise SecurityValidationError(f"Private storage must be owned by current user: {path}")
    if st.st_mode & 0o077:
        raise SecurityValidationError(
            f"Private storage permissions are too broad ({oct(st.st_mode & 0o777)}): {path}"
        )


def ensure_private_dir(path: Path) -> Path:
    """Create *path* with owner-only permissions if absent, then verify private-storage invariants."""
    if os.path.lexists(path):
        if is_symlink_or_junction(path) or not path.is_dir():
            raise SecurityValidationError(f"Expected a private directory at: {path}")
    else:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        if sys.platform != "win32":
            os.chmod(path, 0o700)
    check_private_storage(path)
    return path


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise SecurityValidationError(f"Duplicate JSON key rejected: {key!r}")
        out[key] = value
    return out


def _check_json_depth(obj: Any, *, max_depth: int) -> None:
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise SecurityValidationError(
                f"JSON nesting depth exceeds limit ({max_depth})."
            )
        if isinstance(current, dict):
            for val in current.values():
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))


def _reject_json_constant(token: str) -> Any:
    raise SecurityValidationError(f"Non-standard JSON constant rejected: {token!r}")


def loads_json_safe(
    raw: str | bytes,
    *,
    max_bytes: int = 2 * 1024 * 1024,
    max_depth: int = 64,
) -> Any:
    """Parse JSON safely: enforce byte & depth caps, reject duplicate keys & NaN/Inf, guard RecursionError."""
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
        if len(raw_bytes) > max_bytes:
            raise SecurityValidationError(
                f"JSON payload exceeds size limit ({len(raw_bytes)} > {max_bytes} bytes)."
            )
        text = raw
    else:
        if len(raw) > max_bytes:
            raise SecurityValidationError(
                f"JSON payload exceeds size limit ({len(raw)} > {max_bytes} bytes)."
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecurityValidationError(f"Invalid UTF-8 in JSON payload: {exc}") from exc
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except SecurityValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise SecurityValidationError(f"Invalid or deeply nested JSON payload: {exc}") from exc
    _check_json_depth(parsed, max_depth=max_depth)
    return parsed


def scan_secrets(text: str) -> list[SecretFinding]:
    """Scan *text* for common credentials, tokens, and private keys."""
    findings: list[SecretFinding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in _SECRET_PATTERNS:
            match = pattern.search(line)
            if match:
                token = match.group(0)
                preview = f"{token[:6]}...[redacted]" if len(token) > 10 else "[redacted]"
                findings.append(SecretFinding(kind=kind, line=line_no, preview=preview))
    return findings


def scrub_secrets(text: str) -> tuple[str, int]:
    """Replace detected secret tokens in *text* with `[REDACTED:<kind>]` markers."""
    redacted = text
    total = 0
    for kind, pattern in _SECRET_PATTERNS:
        redacted, count = pattern.subn(f"[REDACTED:{kind}]", redacted)
        total += count
    return redacted, total


def scrubbed_env(
    extra: Mapping[str, str] | None = None,
    *,
    unset_msys_no_pathconv: bool = True,
) -> dict[str, str]:
    """Return a copy of ``os.environ`` with secret-like variables removed for child processes."""
    clean: dict[str, str] = {}
    for key, val in os.environ.items():
        if unset_msys_no_pathconv and key == "MSYS_NO_PATHCONV":
            continue
        if _SENSITIVE_ENV_RE.search(key):
            continue
        clean[key] = val
    if extra:
        clean.update(extra)
    return clean
