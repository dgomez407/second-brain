"""Stage same-directory replacements and restore previous contents on failure."""
import os
import uuid
from datetime import UTC, datetime
import base64
import json
import hashlib
from contextlib import contextmanager
import stat
import tempfile
from pathlib import Path


def prepare(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sb-stage-", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            if path.exists():
                tmp.chmod(stat.S_IMODE(path.stat().st_mode))
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    return tmp


def workspace(root):
    key = hashlib.sha256(os.fsencode(os.path.normcase(root.resolve()))).hexdigest()
    return Path(tempfile.gettempdir()) / ("second-brain-" + key)


def pending(root):
    return workspace(root) / "pending.json"


def snapshot(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def fingerprint(path):
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f"Expected a regular vault path: {path}")
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def validate_snapshot(root, expected):
    changed = [name for name, value in expected.items() if fingerprint(root / name) != value]
    if changed:
        raise ValueError("Vault changed after planning. Review and retry: " + ", ".join(sorted(changed)))


def restore(root, records):
    # Validate the entire rollback before changing any file. Keep later edits.
    todo = []
    for name, record in records.items():
        path = root / name
        if not path.is_relative_to(root) or path.resolve() != path or ".." in path.parts:
            raise ValueError(f"Unsafe rollback path: {name}")
        old = None if record["old"] is None else base64.b64decode(record["old"])
        current = path.read_bytes() if path.exists() else None
        if current == old:
            continue
        if snapshot(current) != record["new"]:
            raise ValueError(f"Recovery paused for later edits to {name}. Inspect {pending(root)}")
        todo.append((path, old))
    for name, record in records.items():
        tmp = record.get("stage", "")
        if tmp.startswith(".sb-stage-") and Path(tmp).name == tmp:
            path = (root / name).with_name(tmp)
            if path.is_file() and not path.is_symlink() and snapshot(path.read_bytes()) == record["new"]:
                path.unlink()
    for path, data in reversed(todo):
        if data is None:
            path.unlink()
        else:
            os.replace(prepare(path, data), path)


class Transaction:
    """Keep the latest operation's checkpoints outside the user's Git history."""
    def __init__(self, directory):
        self.path = directory / "transaction.json"
        self.id = str(uuid.uuid7())
        self.events = []

    def checkpoint(self, stage, **details):
        self.events.append(dict(stage=stage, time=datetime.now(UTC).isoformat(), **details))
        data = json.dumps(dict(transaction_id=self.id, events=self.events)).encode()
        os.replace(prepare(self.path, data), self.path)


@contextmanager
def installation_lock(root):
    directory = workspace(root)
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or (os.name != "nt" and directory.stat().st_uid != os.getuid()):
        raise ValueError("Invalid installer working directory")
    with (directory / "lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Another installation is active for this vault") from error
        transaction = Transaction(directory)
        journal = pending(root)
        if journal.exists():
            restore(root, json.loads(journal.read_text(encoding="utf-8")))
            journal.unlink()
            transaction.checkpoint("RECOVERED")
            print("[RECOVERED] Rolled back interrupted file replacements")
        try:
            yield transaction
        except BaseException as error:
            transaction.checkpoint("FAILED", error=type(error).__name__)
            (directory / "last-failure.txt").write_text(type(error).__name__, encoding="utf-8")
            raise


def replace_group(root, changes, *, journal=False, expected=None, on_staged=None):
    staged, records = {}, {}
    log = pending(root) if journal else None
    try:
        for name, text in changes.items():
            path = root / name
            if path.resolve() != path or not path.is_relative_to(root) or ".." in path.parts:
                raise ValueError(f"Expected a regular vault path: {name}")
            original = path.read_bytes() if path.exists() else None
            if expected is not None and snapshot(original) != expected[name]:
                raise ValueError(f"Changed during staging: {name}")
            data = text.encode("utf-8")
            if original != data:
                staged[path] = prepare(path, data)
                records[name] = dict(old=None if original is None else base64.b64encode(original).decode(),
                                     new=snapshot(data), stage=staged[path].name)
        if on_staged:
            on_staged()
        if not staged:
            return 0
        if expected is not None:
            validate_snapshot(root, expected)
        if log:
            os.replace(prepare(log, json.dumps(records).encode()), log)
        installed = {}
        try:
            for path, tmp in staged.items():
                name = path.relative_to(root).as_posix()
                if expected is not None:
                    validate_snapshot(root, {name: expected[name]})
                if expected is not None and expected[name] is None:
                    # Same-directory exclusive creation. Never overwrite a late arrival.
                    os.link(tmp, path)
                else:
                    os.replace(tmp, path)
                installed[name] = records[name]
        except BaseException:
            restore(root, installed)
            if log:
                log.unlink()
            raise
        if log:
            log.unlink()
    finally:
        for tmp in staged.values():
            tmp.unlink(missing_ok=True)
    return len(staged)
