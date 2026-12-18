"""Explicit local ingestion into the inbox. Never fetch URLs or change raw files."""
from datetime import datetime, UTC
from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from document_adapters import extract, LIMIT

from filesystem import installation_lock, replace_group, snapshot


class VisibleText(HTMLParser):
    hidden = {"script", "style", "template", "head"}

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.depth += 1
        if tag in {"p", "br", "li", "div", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def normalize(data, suffix):
    if suffix not in {".txt", ".md", ".html", ".htm", ".csv", ".json", ".rst"}:
        return extract(data, suffix)
    text = data.decode("utf-8-sig")
    if suffix in {".html", ".htm"}:
        parser = VisibleText()
        parser.feed(text)
        parser.close()
        return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
    return text.replace("\r\n", "\n").replace("\r", "\n")


def capture(root, args):
    if args.file is not None:
        file = Path(args.file)
        if not file.is_file() or file.is_symlink():
            raise ValueError("Provide a regular document file")
        with file.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        origin = file.name
    elif args.stdin:
        data = sys.stdin.buffer.read(LIMIT + 1)
        origin = "stdin"
    else:
        if args.url is not None:
            url = urlsplit(args.url)
            if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or re.search(r"\s", args.url):
                raise ValueError("Provide a single HTTP(S) URL without credentials")
        data = (args.url or args.text or "").encode()
        origin = "link" if args.url else "capture"
    if len(data) > LIMIT:
        raise ValueError("Input exceeds 8 MiB")
    body = normalize(data, file.suffix.lower()) if args.file is not None else data.decode()
    if not body.strip() or "\x00" in body:
        raise ValueError("Expected nonempty text")
    now = datetime.now(UTC)
    day = str(now.date())
    digest = hashlib.sha256(data).hexdigest()
    slug = re.sub("[^a-z0-9]+", "-", (args.title or origin).lower())[:60].strip("-") or "capture"
    name = f"inbox/{day}-{slug}-{digest[:12]}.md"
    title = (args.title or origin).strip()
    if not title or title.lower() in ("null", "~") or title.startswith("#"):
        title = "Capture " + slug
    note = (f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\ntype: capture\ncreated: {day}\nupdated: {day}\ntags: []\nsources: []\n"
            f"origin: {json.dumps(origin)}\nsha256: {digest}\n---\n\n{body}")
    ledger = "wiki/log.md"
    if not (root / "inbox").is_dir() or (root / name).resolve() != root / name:
        raise ValueError("Missing or linked inbox")
    with installation_lock(root):
        old = (root / ledger).read_bytes()
        entry = f"- {now:%Y-%m-%d %H:%M UTC} | CAPTURE | [[{name}]]\n"
        replace_group(root, {name: note, ledger: old.decode() + "\n" + entry},
                      expected={name: None, ledger: snapshot(old)}, journal=True)
    return dict(path=name, sha256=digest, origin=origin)
