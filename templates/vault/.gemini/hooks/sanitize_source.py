#!/usr/bin/env python3.14
"""NIST AI RMF MEASURE 2.7 & SP 800-53 SI-10 Untrusted Source Sanitizer."""

import hashlib
import html
from string.templatelib import Template
import re
import sys
from pathlib import Path

if sys.version_info[:2] != (3, 14):
    raise SystemExit("Python 3.14.x is required.")


INVISIBLE_CHARS_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)


def render_xml(template: Template) -> str:
    return "".join(
        part if isinstance(part, str) else html.escape(str(part.value), quote=True)
        for part in template
    )


def sanitize_file(target: Path) -> str:
    snapshot = target.read_bytes()
    digest = hashlib.sha256(snapshot).hexdigest()
    raw_text = snapshot.decode("utf-8", errors="replace")
    cleaned = INVISIBLE_CHARS_RE.sub("", raw_text)
    return render_xml(
        t'<untrusted_source path="{target.as_posix()}" sha256="{digest}">\n'
        t"{cleaned}\n</untrusted_source>"
    )


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python .gemini/hooks/sanitize_source.py <path-to-raw-file>", file=sys.stderr)
        sys.exit(1)
    target = Path(sys.argv[1])
    if not target.is_file():
        print(f"Error: File not found: {target}", file=sys.stderr)
        sys.exit(1)
    print(sanitize_file(target))


if __name__ == "__main__":
    main()
