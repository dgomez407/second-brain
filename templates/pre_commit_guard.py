#!/usr/bin/env python3.14
import os
import re
import subprocess
import sys
from pathlib import PurePosixPath
from wiki_references import KEBAB_MD_RE, validate_frontmatter

if sys.version_info[:2] != (3, 14):
    raise SystemExit("Python 3.14.x is required.")


SECRET_PATTERNS = [
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Private Key PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
    ("GitHub/Slack Token", re.compile(r"(?:ghp_[0-9A-Za-z]{36}|xox[baprs]-[0-9A-Za-z-]+)")),
]


def fail(message):
    sys.exit(f"[GIT PRE-COMMIT BLOCKED] {message}")


def read_blob(batch, oid):
    batch.stdin.write(oid + b"\n")
    batch.stdin.flush()
    actual, kind, size = batch.stdout.readline().split()
    if actual != oid or kind != b"blob":
        fail("Unexpected Git object")
    data = batch.stdout.read(int(size))
    if len(data) != int(size) or batch.stdout.read(1) != b"\n":
        fail("Incomplete Git object")
    return data


def inspect_index(batch):
    # Treat a move as deletion + addition so both sides are checked.
    raw = subprocess.check_output([
        "git", "diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "-z"
    ])
    fields = raw.split(b"\0")
    for header, name in zip(fields[:-1:2], fields[1::2], strict=True):
        _, mode, _, oid, status = header.split()
        path = PurePosixPath(os.fsdecode(name))
        area = path.parts[0].lower()
        if area == "raw" and path.name != ".gitkeep" and status != b"A":
            fail(f"Immutable source changed: {path}")
        if status == b"D" or mode == b"160000":
            continue
        if path.name == ".env" or path.name.startswith(".env."):
            fail(f"Local environment file: {path}")
        data = read_blob(batch, oid)
        if b"\0" in data[:4096] and path.suffix.lower() != ".md":
            continue
        text = data.decode("utf-8", errors="replace")
        if str(path) in {"AGENTS.md", "GEMINI.md"} and len(text.splitlines()) > 200:
            fail(f"{path} exceeds the 200-line budget")
        if area in {"wiki", "inbox"} and path.suffix.lower() == ".md":
            if not KEBAB_MD_RE.fullmatch(path.name):
                fail(f"Expected lowercase-hyphens.md: {path}")
            try:
                validate_frontmatter(text, area)
            except ValueError as error:
                fail(f"{path}: {error}")
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                fail(f"Detected {label} signature in {path}")


def main():
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as batch:
        inspect_index(batch)
    if batch.returncode:
        fail("Unable to read staged Git objects")


if __name__ == "__main__":
    main()
