"""Flat frontmatter and wikilinks shared by installer checks and standalone vault tools."""
from datetime import date
import json
import re


KEBAB_MD_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
LINK = re.compile(r"\[\[([^\]\n]+)\]\]")
SOURCE_TOKEN = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|\[\[[^\]]+\]\]''')
HEADER_TOKEN = re.compile(SOURCE_TOKEN.pattern + r"|(?<!\S)#")


def parse_sources(text, *, inline):
    """Read a flat list. Only unquoted commas in an inline list separate paths."""
    if inline:
        if not (text.startswith("[") and text.endswith("]")):
            raise ValueError("sources must be a list")
        text = text[1:-1]
        if not text.strip():
            return []
    result = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        token = SOURCE_TOKEN.match(text, pos)
        if token:
            value = token.group()
            pos = token.end()
            if value.startswith('"'):
                value = json.loads(value)
            elif value.startswith("'"):
                value = value[1:-1].replace("''", "'")
        else:
            if text.startswith(('"', "'", "["), pos):
                raise ValueError("invalid quote or wikilink in sources")
            end = text.find(",", pos) if inline else -1
            if end == -1:
                end = len(text)
            value = text[pos:end].strip()
            if value == "-" or value.startswith(("- ", "-\t", "{")):
                raise ValueError("sources must be a flat list of paths")
            if '"' in value or (inline and ("[" in value or "]" in value)):
                raise ValueError("quote paths containing brackets or double quotes in sources")
            pos = end
        if not value.strip() or any(c in value for c in "\r\n\0"):
            raise ValueError("empty or invalid source entry")
        link = re.fullmatch(r"\[\[([^\]]+)\]\]", value)
        if value.startswith("[[") and not link:
            raise ValueError("invalid wikilink in sources")
        result.append(value)
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos == len(text):
            return result
        if not inline or text[pos] != ",":
            raise ValueError("unexpected text after source entry")
        pos += 1


def read_frontmatter(text):
    """Separate source entries from ordinary wikilinks without requiring a complete page."""
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("missing YAML frontmatter")
    values = {}
    sources = []
    source_indent = None
    key = None
    for number, line in enumerate(lines[1:lines.index("---", 1)], 1):
        if not line.strip() or line.lstrip().startswith("#"):
            lines[number] = ""
            continue
        # Only scan non-comment metadata for links. Keep the original field
        # text for source paths with literal hashes and quoted values.
        for token in HEADER_TOKEN.finditer(line):
            if token.group() == "#":
                lines[number] = line[:token.start()]
                break
        if line.lstrip().startswith("- ") and key in {"sources", "tags"}:
            if values[key] not in ("", None):
                raise ValueError(f"mixed list styles in {key}")
            if key == "sources":
                indent = len(line) - len(line.lstrip())
                if source_indent is not None and indent != source_indent:
                    raise ValueError("inconsistent indentation in sources")
                source_indent = indent
                sources.extend(parse_sources(line.lstrip()[2:], inline=False))
                lines[number] = ""
            values[key] = None
            continue
        if line[0].isspace():
            if key == "sources":
                raise ValueError("expected a flat list item in sources")
            continue
        key, sep, value = line.partition(":")
        if not sep or key in values:
            raise ValueError(f"invalid or duplicate field {key}")
        values[key] = value.strip()
        if key == "sources":
            lines[number] = ""
    if "sources" in values and values["sources"] is not None:
        sources = parse_sources(values["sources"], inline=True)
    return values, sources, "\n".join(lines)


def validate_frontmatter(text, area):
    values, sources, remaining = read_frontmatter(text)
    required = {"title", "type", "created", "updated", "tags"}
    if area == "wiki" and "sources" not in values:
        raise ValueError("missing sources")
    for key in sorted(required):
        value = values.get(key, "")
        if value is None:
            continue
        scalar = value.strip("\"'").strip()
        if not scalar or scalar.startswith("#") or scalar.lower() in ("null", "~"):
            raise ValueError(f"missing {key}")
        if key == "tags":
            if not (value.startswith("[") and value.endswith("]")):
                raise ValueError(f"{key} must be a list")
        elif key in ("created", "updated"):
            if date.fromisoformat(scalar).isoformat() != scalar:
                raise ValueError(f"{key} must be YYYY-MM-DD")
    return sources, remaining


def prose(text):
    """Skip code examples while retaining links in surrounding prose."""
    fence = None
    indented = True
    for line in text.splitlines():
        # Quoted examples may contain fences of their own.
        content = re.sub(r"^(?: {0,3}>[ \t]?)+", "", line)
        quoted = line != content
        if fence and quoted == fence[0]:
            closing = content.strip()
            if closing.startswith(fence[1]) and not closing.strip(fence[1][0]):
                fence = None
            continue
        if fence and not fence[0]:
            continue
        fence = None
        if not content.strip():
            indented = True
            continue
        if indented and content.startswith(("    ", "\t")):
            continue
        indented = False
        marker = re.match(r"^\s*(?:(?:[-+*]|\d+[.)])\s+)?(`{3,}|~{3,})", content)
        if marker:
            fence = (quoted, marker[1])
        else:
            yield re.sub(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", " ", content)


def wikilink_target(ref):
    return ref.split("|")[0].split("#")[0].strip()


def page_targets(name, text, issue):
    try:
        fields, remaining = validate_frontmatter(text, name.split("/")[0])
    except ValueError as error:
        fields, remaining = [], text
        issue("Frontmatter", str(error))
    return reference_targets(fields, remaining, issue)


def reference_targets(fields, remaining, issue):
    targets = {(ref, wikilink_target(ref)) for line in prose(remaining) for ref in LINK.findall(line)}
    for entry in fields:
        link = LINK.fullmatch(entry)
        ref = link[1] if link else entry
        if not ref.startswith(("raw/", "inbox/")):
            issue("Source reference", ref)
            continue
        targets.add((ref, wikilink_target(ref) if link else ref))
    return sorted(targets)
