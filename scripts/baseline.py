"""Commit only the reviewed snapshot using a separate Git index."""
import os
from pathlib import Path
import subprocess
import tempfile

from filesystem import snapshot, validate_snapshot


def git(root, *args, check=True, env=None, data=None):
    return subprocess.run(["git", *args], cwd=root, check=check, env=env,
                          input=data, capture_output=True)


def preflight(root):
    if git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode == 0:
        raise ValueError("A commit appeared during setup. Review the vault before retrying.")
    if git(root, "ls-files", "-z").stdout:
        raise ValueError("Index changed during setup. Review staged files.")
    for key in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        if git(root, "var", key, check=False).returncode:
            raise ValueError(f"Git identity unavailable ({key}). Configure author and committer or use --no-commit.")


def approved(data):
    # Git can normalize CRLF text while staging. Compare staged content to
    # the exact bytes or their LF equivalent, never to a fresh working copy.
    return snapshot(data), snapshot(data.replace(b"\r\n", b"\n"))


def validate_index(root, files, env):
    rows = git(root, "ls-files", "--stage", "-z", env=env).stdout.split(b"\0")
    blobs = {}
    for row in filter(None, rows):
        meta, path = row.split(b"\t", 1)
        mode, oid, stage = meta.split()
        if mode not in (b"100644", b"100755") or stage != b"0":
            raise ValueError("Unexpected file type or unmerged entry in baseline")
        blobs[path.decode("utf-8")] = oid
    if blobs.keys() != files.keys():
        raise ValueError("Staged paths differ from the approved baseline")
    payload = b"".join(oid + b"\n" for oid in blobs.values())
    raw = git(root, "cat-file", "--batch", env=env, data=payload).stdout
    offset = 0
    for name, oid in blobs.items():
        end = raw.index(b"\n", offset)
        actual, kind, size = raw[offset:end].split()
        offset = end + 1
        content = raw[offset:offset + int(size)]
        if actual != oid or kind != b"blob" or snapshot(content) not in files[name]:
            raise ValueError(f"Staged content differs from the approved snapshot: {name}")
        offset += len(content) + 1


def commit(root, files):
    if not files:
        return
    if os.environ.get("GIT_INDEX_FILE"):
        raise ValueError("A custom Git index is active. Use --no-commit.")
    expected = {name: hashes[0] for name, hashes in files.items()}
    gitdir = root / ".git"
    lock = gitdir / "index.lock"
    # Reserve the real index while Git and its hooks use only the temporary one.
    lock.touch(exist_ok=False)
    try:
        preflight(root)
        validate_snapshot(root, expected)
        with tempfile.TemporaryDirectory(dir=gitdir, prefix="baseline-") as tmp:
            index = Path(tmp) / "index"
            env = dict(os.environ, GIT_INDEX_FILE=str(index))
            git(root, "add", "--", *sorted(files), env=env)
            validate_index(root, files, env)
            validate_snapshot(root, expected)
            git(root, "commit", "-m", "chore: bootstrap second-brain vault", env=env)
            os.replace(index, gitdir / "index")
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"Baseline failed: {detail}") from error
    finally:
        lock.unlink(missing_ok=True)
