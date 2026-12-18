"""Disposable metadata accelerator for explicitly requested status scans."""
from collections import defaultdict
import hashlib
import json
import re
import os

from filesystem import prepare


class SourceCache:
    def __init__(self, directory):
        self.path = directory / "sources-v1.json"
        if directory.is_symlink() or directory.is_junction() or self.path.is_symlink():
            raise ValueError("Linked cache directory or file")
        directory.mkdir(mode=0o700, exist_ok=True)
        if os.name != "nt" and directory.stat().st_uid != os.getuid():
            raise ValueError("Unexpected cache directory owner")
        self.previous = {}
        try:
            entries = json.loads(self.path.read_bytes())
            if isinstance(entries, dict):
                self.previous = {k: v for k, v in entries.items()
                                 if isinstance(v, list) and len(v) == 6
                                 and all(type(i) is int for i in v[:-1])
                                 and isinstance(v[-1], str) and re.fullmatch("[0-9a-f]{64}", v[-1])}
        except (FileNotFoundError, ValueError):
            pass
        self.current = {}
        self.hits = 0

    def digest(self, name, path):
        stat = path.stat()
        meta = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
        old = self.previous.get(name)
        if old and old[:-1] == meta:
            digest = old[-1]
            self.hits += 1
        else:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        self.current[name] = [*meta, digest]
        return digest

    def finish(self):
        old, new = self.previous, self.current
        added = sorted(new.keys() - old.keys())
        deleted = sorted(old.keys() - new.keys())
        modified = sorted(k for k in new.keys() & old.keys() if old[k][-1] != new[k][-1])
        before, after = defaultdict(list), defaultdict(list)
        for k in deleted:
            before[old[k][-1]].append(k)
        for k in added:
            after[new[k][-1]].append(k)
        renames = {v[0]: after[h][0] for h, v in before.items() if len(v) == len(after[h]) == 1}
        if old != new:
            prepare(self.path, json.dumps(new).encode()).replace(self.path)
        return dict(hits=self.hits, hashed=len(new) - self.hits, added=added,
                    deleted=deleted, modified=modified, renames=renames)
