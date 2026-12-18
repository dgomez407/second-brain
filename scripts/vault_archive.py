"""Portable content snapshots. Never extract arbitrary ZIP members or replace a vault."""
from datetime import UTC, datetime
import hashlib
import json
import ntpath
import os
from pathlib import Path
import stat
import tempfile
import zipfile

from knowledge import files

AREAS = ("wiki", "inbox", "raw", "rules")
NOTES = {"memory.md", "now.md"}
LOCAL = {"AGENTS.local.md", "CLAUDE.local.md", "GEMINI.local.md", ".gemini/audit.jsonl"}
MANIFEST = "snapshot.json"
FORMAT = "second-brain-content-v1"


def validate_name(name, local):
    parts = name.split("/")
    if any(p in ("", ".", "..") or p.casefold() == ".git" or "\\" in p
           or ntpath.isreserved(p) for p in parts):
        raise ValueError(f"Unsafe archive name: {name}")
    if not (name in NOTES or (local and name in LOCAL) or (len(parts) > 1 and parts[0] in AREAS)):
        raise ValueError(f"Out-of-scope archive entry: {name}")


def inventory(root, local):
    paths = {}
    for area in AREAS:
        for path in files(root, area):
            paths[path.relative_to(root).as_posix()] = path
    for name in sorted(NOTES | (LOCAL if local else set())):
        path = root / name
        if path.is_symlink() or path.parent.is_junction() or path.parent.is_symlink():
            raise ValueError(f"Linked path: {name}")
        if path.exists():
            if not path.is_file():
                raise ValueError(f"Expected regular file: {name}")
            paths[name] = path
    if not {"wiki/index.md", "wiki/log.md"} <= paths.keys():
        raise ValueError("Expected wiki/index.md and wiki/log.md")
    for name in paths:
        validate_name(name, local)
    return paths


def transfer(source, output=None):
    digest = hashlib.sha256()
    while block := source.read(1024 * 1024):
        digest.update(block)
        if output is not None:
            output.write(block)
    return digest.hexdigest()


def check_archive(archive, destination=None):
    entries = archive.infolist()
    names = set()
    for entry in entries:
        name = entry.filename
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if (name != entry.orig_filename or name.casefold() in names or entry.is_dir()
                or kind not in (0, stat.S_IFREG) or entry.compress_type != zipfile.ZIP_STORED):
            raise ValueError(f"Invalid or duplicate archive member: {name}")
        names.add(name.casefold())
    if archive.getinfo(MANIFEST).file_size > 32 * 1024 * 1024:
        raise ValueError("Snapshot manifest too large")
    manifest = json.loads(archive.read(MANIFEST))
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ValueError("Unsupported snapshot format")
    hashes = manifest.get("sha256")
    local = manifest.get("include_local")
    if not isinstance(hashes, dict) or type(local) is not bool:
        raise ValueError("Invalid snapshot fields")
    if set(archive.namelist()) != hashes.keys() | {MANIFEST} or not {"wiki/index.md", "wiki/log.md"} <= hashes.keys():
        raise ValueError("Archive and manifest file lists differ")
    for name, expected in hashes.items():
        validate_name(name, local)
        with archive.open(name) as source:
            if destination is None:
                actual = transfer(source)
            else:
                path = destination / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as out:
                    actual = transfer(source, out)
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch: {name}")
    return manifest


def backup(root, output, local):
    paths = inventory(root, local)
    output = output.absolute()
    if output.suffix.lower() != ".zip" or output.is_dir():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        output /= f"brain-{stamp}.zip"
    if output.resolve().is_relative_to(root) or output.exists() or output.is_symlink():
        raise ValueError("Choose a new archive outside the vault")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "snapshot.zip"
        hashes = {}
        with zipfile.ZipFile(stage, "x") as archive:
            for name, path in paths.items():
                with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as out:
                    hashes[name] = transfer(source, out)
            manifest = dict(format=FORMAT, created=datetime.now(UTC).isoformat(),
                            include_local=local, sha256=hashes)
            archive.writestr(MANIFEST, json.dumps(manifest, sort_keys=True))
        stage.chmod(0o600)
        with zipfile.ZipFile(stage) as archive:
            check_archive(archive)
        if paths != inventory(root, local):
            raise ValueError("Vault file list changed during backup")
        for name, path in paths.items():
            with path.open("rb") as source:
                if transfer(source) != hashes[name]:
                    raise ValueError(f"File changed during backup: {name}")
        # Publish only a complete archive, without overwriting an existing file.
        os.link(stage, output)
    return output, manifest


def restore(source, target, plan):
    if target.exists() or target.is_symlink() or target.is_junction():
        raise ValueError("Restore requires a new target directory")
    with zipfile.ZipFile(source) as archive:
        if plan:
            return check_archive(archive)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            stage = Path(temp) / "vault"
            stage.mkdir(mode=0o700)
            for area in AREAS:
                (stage / area).mkdir()
            manifest = check_archive(archive, stage)
            if target.exists() or target.is_symlink() or target.is_junction():
                raise ValueError("Restore target appeared during verification")
            stage.rename(target)
            return manifest
