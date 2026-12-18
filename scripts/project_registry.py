"""Machine-private vault and workspace bindings. Never trust a project-supplied identifier."""
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

from assistant_core import distinct_fields, label
from filesystem import installation_lock, pending, prepare


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def now():
    return datetime.now(UTC).isoformat()


def check_private(path):
    """Require owner-only storage, allowing Windows system and administrators."""
    if os.name != "nt":
        status = path.stat()
        if status.st_uid != os.getuid() or status.st_mode & 0o077:
            raise ValueError("Keep Second Brain storage private to this user")
        return
    from ctypes import WinDLL, byref, c_ubyte, c_uint32, c_void_p, c_wchar_p, create_string_buffer
    from ctypes.wintypes import HANDLE

    security = WinDLL("advapi32", use_last_error=True)
    kernel = WinDLL("kernel32", use_last_error=True)
    token = HANDLE()
    # TOKEN_QUERY and TokenUser. The first field of TOKEN_USER is the SID pointer.
    if not security.OpenProcessToken(HANDLE(-1), 8, byref(token)):
        raise ValueError("Unable to verify Windows account")
    try:
        size = c_uint32()
        user = create_string_buffer(512)
        if not security.GetTokenInformation(token, 1, user, len(user), byref(size)):
            raise ValueError("Unable to identify Windows account")
    finally:
        kernel.CloseHandle(token)
    owner, acl, descriptor = c_void_p(), c_void_p(), c_void_p()
    # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    if security.GetNamedSecurityInfoW(c_wchar_p(str(path)), 1, 5, byref(owner), None, byref(acl),
                                      None, byref(descriptor)):
        raise ValueError("Unable to read Windows file permissions")
    try:
        if not owner or not acl or not security.EqualSid(owner, c_void_p.from_buffer(user)):
            raise ValueError("Expected a private file owned by this account")
        # ACL_SIZE_INFORMATION. Reject unfamiliar access grants rather than guessing.
        info = (c_uint32 * 3)()
        if not security.GetAclInformation(acl, info, 12, 2):
            raise ValueError("Unable to read Windows access rules")
        for index in range(info[0]):
            ace = c_void_p()
            if not security.GetAce(acl, index, byref(ace)):
                raise ValueError("Unreadable Windows access rule")
            kind = c_ubyte.from_address(ace.value).value
            if kind == 1:  # ACCESS_DENIED_ACE
                continue
            if kind != 0:
                raise ValueError("Unsupported Windows access rule in private storage")
            sid = c_void_p(ace.value + 8)  # ACCESS_ALLOWED_ACE.SidStart
            if security.EqualSid(owner, sid):
                continue
            value = c_wchar_p()
            if not security.ConvertSidToStringSidW(sid, byref(value)):
                raise ValueError("Unable to verify Windows trustee")
            try:
                if value.value not in ("S-1-3-4", "S-1-5-18", "S-1-5-32-544"):
                    raise ValueError("Additional Windows accounts have access. Choose private storage.")
            finally:
                kernel.LocalFree(value)
    finally:
        kernel.LocalFree(descriptor)


def home():
    folder = Path.home().resolve() / ".second-brain"
    if folder.is_symlink() or folder.is_junction() or (folder.exists() and not folder.is_dir()):
        raise ValueError("Expected a private Second Brain settings directory")
    if folder.exists():
        check_private(folder)
    return folder


def regular(path):
    return path.is_file() and not path.is_symlink() and not path.is_junction() and path.resolve() == path


def read_registry():
    path = home() / "projects.json"
    if not os.path.lexists(path):
        return dict(version=1, serial=0, default=None, vaults={}, bindings={}, transfers=[])
    if not regular(path) or path.stat().st_nlink != 1:
        raise ValueError("Invalid project registry path")
    check_private(path)
    data = json.loads(path.read_bytes(), object_pairs_hook=distinct_fields)
    if (not isinstance(data, dict) or data.get("version") != 1 or type(data.get("serial")) is not int
            or not isinstance(data.get("vaults"), dict) or not isinstance(data.get("bindings"), dict)
            or not isinstance(data.get("transfers"), list)):
        raise ValueError("Unsupported project registry")
    validate_associations(data)
    return data


def backup_path(value):
    """Interpret the source platform's path without accessing its filesystem."""
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Expected an absolute backup path")
    path = PurePosixPath(value) if value.startswith("/") else PureWindowsPath(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Use an absolute path without parent references")
    return path


def validate_binding(item):
    grants = item.get("grants", {})
    if (not isinstance(grants, dict) or not re.fullmatch("[a-f0-9]{64}", item["generation"])
            or len(set(item["clients"])) != len(item["clients"])
            or (item["clients"] and item["state"] != "attached")):
        raise ValueError("Invalid project grants")
    for client, generation in grants.items():
        label(client)
        if not re.fullmatch("[a-f0-9]{64}", generation):
            raise ValueError("Invalid client generation")
    sources = item.get("profile", [])
    if not isinstance(sources, list) or len(sources) > 8:
        raise ValueError("Invalid project profile")
    for source in sources:
        if (not isinstance(source["name"], str) or not re.fullmatch("[a-f0-9]{64}", source["sha256"])
                or not isinstance(source["evidence"], list)):
            raise ValueError("Invalid profile source")
        for row in source["evidence"]:
            if (not isinstance(row["kind"], str) or not isinstance(row["quote"], str)
                    or (row["line"] is not None and type(row["line"]) is not int)):
                raise ValueError("Malformed profile excerpt")


def validate_transfers(data):
    bindings = data["bindings"]
    for share in data["transfers"]:
        source = bindings[share["source"]]
        if (source["vault"] != share["vault"] or share["scope"] not in ("global", "domain", "project")
                or not isinstance(share["text"], str) or not isinstance(share["lesson"], str)
                or not isinstance(share["recipients"], list) or not isinstance(share["destinations"], list)
                or not share["destinations"] or not re.fullmatch("[a-f0-9]{64}", share["baseline"])):
            raise ValueError("Malformed project transfer")
        for key in share["destinations"]:
            destination = bindings[key]
            if (destination["vault"] != source["vault"] or destination["project"] == source["project"]
                    or destination["project"] not in share["recipients"]
                    or (share["scope"] == "domain" and not (
                        share["domain"] and source["domain"] == destination["domain"] == share["domain"]))):
                raise ValueError("Invalid project transfer destination")


def validate_associations(data, *, backup=False):
    """Validate metadata before resolving any supplied path, including inactive imports."""
    try:
        vaults, bindings = data["vaults"], data["bindings"]
        if not isinstance(vaults, dict) or not isinstance(bindings, dict):
            raise ValueError("Expected vault and project maps")
        if type(data.get("default_chosen", False)) is not bool:
            raise ValueError("Invalid default vault selection")
        if vaults and data["default"] not in vaults:
            raise ValueError("Missing default vault")
        parse = backup_path if backup else Path
        for alias, info in vaults.items():
            label(alias)
            if not parse(info["path"]).is_absolute():
                raise ValueError("Expected an absolute vault path")
        seen = set()
        for key, item in bindings.items():
            path = parse(item["location"]["path"])
            if (not re.fullmatch("[a-f0-9]{32}", key) or item["id"] != key or item["vault"] not in vaults
                    or not path.is_absolute() or path in seen or ".." in path.parts
                    or item["type"] not in ("software", "research", "writing", "general")
                    or item["state"] not in ("attached", "disconnected", "archived")
                    or not isinstance(item["aliases"], list) or not isinstance(item["clients"], list)
                    or (backup and (item["clients"] or item["state"] != "disconnected"))):
                raise ValueError("Invalid project association")
            seen.add(path)
            label(item["project"])
            for client in item["clients"]:
                label(client)
            if item["domain"] is not None:
                label(item["domain"])
            if not all(isinstance(n, str) and n.strip() and n.isprintable() and len(n) <= 256
                       for n in [item["name"], *item["aliases"]]):
                raise ValueError("Invalid project name or alias")
            if item["updated"] is not None or backup:
                datetime.fromisoformat(item["updated"])
            if not backup:
                validate_binding(item)
        if not backup:
            validate_transfers(data)
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError("Malformed project associations") from error


def save_registry(before, updated):
    validate_associations(updated)
    folder = home()
    folder.mkdir(mode=0o700, exist_ok=True)
    with installation_lock(folder):
        if read_registry() != before:
            raise ValueError("Registry changed. Review again.")
        updated["serial"] = before["serial"] + 1
        path = folder / "projects.json"
        temp = prepare(path, (json.dumps(updated, indent=2) + "\n").encode())
        try:
            check_private(temp)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def physical(path):
    stat = path.stat()
    if not stat.st_ino:
        raise ValueError("This filesystem cannot identify folders reliably")
    return [stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime_ns", None)]


def folder_path(value):
    path = Path(value).absolute()
    if not path.is_dir() or path.resolve() != path or path.is_junction() or path.is_symlink():
        raise ValueError("Choose an existing, unlinked folder by its real path")
    return path


def vault_identity(root):
    root = folder_path(root)
    for name in (".second-brain/manifest.json", "wiki/log.md", "AGENTS.md"):
        if not regular(root / name):
            raise ValueError("Choose an installed vault with regular control files")
    if pending(root).exists():
        raise ValueError("Recover the interrupted installation before attaching")
    return dict(path=str(root), identity=physical(root))


def vault_root(state, alias):
    info = state["vaults"].get(alias)
    if not info:
        raise ValueError("Register a vault first or choose an available vault")
    root = Path(info["path"])
    if vault_identity(root) != info:
        raise ValueError("Vault identity changed. Review the vault location again.")
    return root


def identify(workspace):
    """Bind the directory and nearest Git boundary without executing Git or reading remote URLs."""
    path = folder_path(workspace)
    info = dict(path=str(path), identity=physical(path), repository=None)
    for parent in (path, *path.parents):
        marker = parent / ".git"
        if not os.path.lexists(marker):
            continue
        if marker.is_symlink() or marker.is_junction() or not (marker.is_dir() or regular(marker)):
            raise ValueError("Unsupported Git metadata at this location")
        info["repository"] = dict(path=str(parent), identity=physical(marker),
                                  kind="worktree" if marker.is_file() else "repository")
        if marker.is_file():
            if marker.stat().st_size > 8192:
                raise ValueError("Unexpected Git pointer")
            pointer = marker.read_bytes()
            if not re.fullmatch(rb"gitdir: [^\r\n\x00]+\r?\n?", pointer):
                raise ValueError("Invalid Git pointer")
            info["repository"]["pointer"] = hashlib.sha256(pointer).hexdigest()
        break
    return info


def find_binding(state, workspace, *, exact=False):
    path = folder_path(workspace)
    by_path = {Path(b["location"]["path"]): b for b in state["bindings"].values()}
    for parent in (path, *path.parents):
        if parent in by_path:
            binding = by_path[parent]
            if binding["location"] != identify(parent):
                raise ValueError("Workspace identity changed. No access. Review a replacement attachment.")
            return binding
        if exact or os.path.lexists(parent / ".git"):
            break
    return None


def resolve(workspace, state=None):
    state = read_registry() if state is None else state
    binding = find_binding(state, workspace)
    if not binding or binding["state"] != "attached":
        raise ValueError("No active attachment here. Ask to connect this project to your Second Brain.")
    return vault_root(state, binding["vault"]), binding


def slug(name):
    return label(re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")[:80].rstrip("-"))


def check_separate(state, location):
    workspace = Path(location["path"])
    for info in state["vaults"].values():
        root = Path(info["path"])
        if workspace.is_relative_to(root) or root.is_relative_to(workspace):
            raise ValueError("Keep the attached workspace separate from registered vaults")
    if home().is_relative_to(workspace) or workspace.is_relative_to(home()):
        raise ValueError("Keep the registry outside the workspace")
