"""Stdlib-only YAML frontmatter parser/renderer and Markdown [[wikilink]] extractor."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re
from types import MappingProxyType
from typing import Any

__all__ = [
    "AdrAnchor",
    "ParsedNote",
    "extract_adr_anchors",
    "extract_adr_headings",
    "extract_wikilinks",
    "merge_frontmatter_on_append",
    "parse_markdown",
    "render_frontmatter",
]

_HEADING_LINE_RE = re.compile(r"^\s*#\s+(.+?)\s*$")
_WIKILINK_RE = re.compile(r"\[\[([^\]\r\n]+)\]\]")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_KEY_VAL_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_ADR_SECTION_RE = re.compile(r"^\s*##\s+(ADR-\d{3,})(?:\b(.*))?\s*$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


@dataclass(frozen=True, slots=True, kw_only=True)
class ParsedNote:
    frontmatter: Mapping[str, Any]
    body: str
    title: str
    kind: str
    repo: str | None
    paths: tuple[str, ...]
    commit: str | None
    sources: tuple[str, ...]
    tags: tuple[str, ...]
    wikilinks: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.frontmatter, MappingProxyType):
            object.__setattr__(self, "frontmatter", MappingProxyType(dict(self.frontmatter)))


@dataclass(frozen=True, slots=True, kw_only=True)
class AdrAnchor:
    """Path-anchored ADR section extracted from `wiki/decisions.md`."""

    adr_id: str
    title: str
    repo: str | None
    commit: str | None
    paths: tuple[str, ...]
    sources: tuple[str, ...]
    excerpt: str


def _strip_inline_comment(value: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(value):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (idx == 0 or value[idx - 1].isspace()):
            return value[:idx].rstrip()
    return value.strip()


def _parse_scalar(raw: str) -> Any:
    val = _strip_inline_comment(raw)
    if not val:
        return ""
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            return json.loads(val)
        except ValueError:
            return val[1:-1]
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?[0-9]+", val):
        return int(val)
    return val


def _parse_flow_list(raw: str) -> list[Any]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif ch == "," and not in_single and not in_double:
            items.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        items.append("".join(buf).strip())
    return [_parse_scalar(item) for item in items if item]


def _parse_yaml_block(block: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    lines = block.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        match = _KEY_VAL_RE.match(line)
        if not match:
            idx += 1
            continue
        key = match.group(1)
        rest = _strip_inline_comment(match.group(2))
        if rest == "":
            # Check for indented or zero-indented YAML block list following this key
            items: list[Any] = []
            look = idx + 1
            while look < len(lines):
                sub = lines[look]
                sub_strip = sub.strip()
                if not sub_strip or sub_strip.startswith("#"):
                    look += 1
                    continue
                if sub_strip.startswith("- ") or sub_strip == "-":
                    item_raw = sub_strip[2:] if sub_strip.startswith("- ") else ""
                    items.append(_parse_scalar(item_raw))
                    look += 1
                    continue
                break
            data[key] = items if items else ""
            idx = look
            continue
        if rest.startswith("[") and rest.endswith("]"):
            data[key] = _parse_flow_list(rest)
        else:
            data[key] = _parse_scalar(rest)
        idx += 1
    return data


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].rstrip(" \t") != "---":
        return ({}, normalized)
    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip(" \t") == "---":
            close_idx = idx
            break
    if close_idx is None:
        return ({}, normalized)
    fm_block = "\n".join(lines[1:close_idx])
    body = "\n".join(lines[close_idx + 1 :])
    return (_parse_yaml_block(fm_block), body)


def _extract_first_heading(markdown_body: str) -> str | None:
    in_fence = False
    for line in markdown_body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_LINE_RE.match(line)
        if match:
            return match.group(1).strip()
    return None


def extract_wikilinks(markdown_body: str) -> tuple[str, ...]:
    """Extract normalized `[[wikilink]]` targets outside fenced code blocks."""
    seen: set[str] = set()
    ordered: list[str] = []
    in_fence = False
    for line in markdown_body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _WIKILINK_RE.finditer(line):
            raw_target = match.group(1).strip()
            # Drop display alias `[[target|Alias]]` and fragment `[[target#p4]]`
            target = raw_target.split("|", 1)[0].split("#", 1)[0].strip()
            if not target or target.startswith("git:"):
                continue
            norm = target.replace("\\", "/")
            if norm not in seen:
                seen.add(norm)
                ordered.append(norm)
    return tuple(ordered)


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        out: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return tuple(out)
    return ()


def _infer_kind(rel_path: str, fm_type: Any) -> str:
    if isinstance(fm_type, str) and fm_type.strip():
        return fm_type.strip().lower()
    low = rel_path.replace("\\", "/").lower()
    if low == "now.md" or low.endswith("/now.md"):
        return "project"
    if low.startswith("inbox/"):
        return "inbox"
    if low.startswith("wiki/playbooks/"):
        return "playbook"
    if low.startswith("wiki/projects/"):
        return "project"
    if low.startswith("wiki/people/"):
        return "person"
    if low == "wiki/decisions.md":
        return "decision"
    if low.startswith("wiki/"):
        return "note"
    return "note"


def parse_markdown(text: str, *, rel_path: str = "") -> ParsedNote:
    """Parse a Vault Markdown note into structured frontmatter, body, and wikilinks."""
    fm, body = _split_frontmatter(text)
    raw_title = fm.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        title = raw_title.strip()
    else:
        heading = _extract_first_heading(body)
        if heading:
            title = heading
        elif rel_path:
            stem = rel_path.replace("\\", "/").rsplit("/", 1)[-1]
            title = stem.removesuffix(".md")
        else:
            title = "Untitled"

    repo_val = fm.get("repo")
    commit_val = fm.get("commit")
    if isinstance(commit_val, str) and commit_val.strip():
        commit_str: str | None = commit_val.strip()
    elif isinstance(commit_val, int) and not isinstance(commit_val, bool):
        commit_str = str(commit_val)
    else:
        commit_str = None
    return ParsedNote(
        frontmatter=fm,
        body=body,
        title=title,
        kind=_infer_kind(rel_path, fm.get("type")),
        repo=str(repo_val).strip() if isinstance(repo_val, str) and repo_val.strip() else None,
        paths=_as_str_tuple(fm.get("paths")),
        commit=commit_str,
        sources=_as_str_tuple(fm.get("sources")),
        tags=_as_str_tuple(fm.get("tags")),
        wikilinks=extract_wikilinks(body),
    )


def _split_adr_sections(markdown_body: str) -> list[tuple[str, str, list[str]]]:
    """Split fence-aware ``## ADR-XXX`` sections into ``(adr_id, display_title, lines)`` tuples."""
    sections: list[tuple[str, str, list[str]]] = []
    cur_id: str | None = None
    cur_title = ""
    cur_lines: list[str] = []
    in_fence = False

    for line in markdown_body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            if cur_id is not None:
                cur_lines.append(line)
            continue
        if not in_fence:
            heading = _ADR_SECTION_RE.match(line)
            if heading:
                if cur_id is not None:
                    sections.append((cur_id, cur_title, cur_lines))
                cur_id = heading.group(1).strip()
                raw_rest = (heading.group(2) or "").strip()
                if raw_rest.startswith(":"):
                    rest = raw_rest[1:].strip()
                    cur_title = f"{cur_id}: {rest}" if rest else cur_id
                elif raw_rest:
                    cur_title = f"{cur_id} {raw_rest}"
                else:
                    cur_title = cur_id
                cur_lines = [line]
                continue
        if cur_id is not None:
            cur_lines.append(line)
    if cur_id is not None:
        sections.append((cur_id, cur_title, cur_lines))
    return sections


def extract_adr_headings(markdown_body: str) -> tuple[tuple[str, str], ...]:
    """Return fence-aware ``(adr_id, heading_title)`` pairs from `wiki/decisions.md` text."""
    return tuple((adr_id, title) for adr_id, title, _ in _split_adr_sections(markdown_body))


def extract_adr_anchors(markdown_body: str) -> tuple[AdrAnchor, ...]:
    """Extract path-anchored ``## ADR-XXX`` blocks from `wiki/decisions.md` body text."""
    sections = _split_adr_sections(markdown_body)

    anchors: list[AdrAnchor] = []
    for adr_id, title, lines in sections:
        repo: str | None = None
        commit: str | None = None
        paths: list[str] = []
        sources: list[str] = []
        in_fence = False
        for line in lines[1:]:
            if _FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            stripped = line.strip()
            low = stripped.lower()
            if low.startswith(("- **paths:**", "- paths:")):
                val = stripped.split(":", 1)[1].strip().lstrip("*").strip()
                bt = _BACKTICK_RE.findall(val)
                items = bt if bt else [p.strip() for p in val.split(",")]
                for item in items:
                    if item.strip() and item.strip() not in paths:
                        paths.append(item.strip())
            elif low.startswith(("- **commit:**", "- commit:")):
                val = stripped.split(":", 1)[1].strip().lstrip("*").strip()
                bt = _BACKTICK_RE.findall(val)
                tok = bt[0].strip() if bt else (val.split()[0].strip("`") if val.split() else "")
                if tok:
                    commit = tok
            elif low.startswith(("- **project:**", "- project:", "- **repo:**", "- repo:")):
                val = stripped.split(":", 1)[1].strip().lstrip("*").strip()
                bt = _BACKTICK_RE.findall(val)
                tok = bt[0].strip() if bt else val.strip("`").strip()
                if tok:
                    repo = tok
            elif low.startswith(("- **sources:**", "- sources:")):
                val = stripped.split(":", 1)[1].strip().lstrip("*").strip()
                links = _WIKILINK_RE.findall(val)
                items = links if links else _BACKTICK_RE.findall(val)
                for item in items:
                    if item.strip() and item.strip() not in sources:
                        sources.append(item.strip())
        if not paths:
            continue
        section_text = "\n".join(lines).strip()
        excerpt = section_text[:400] + ("..." if len(section_text) > 400 else "")
        anchors.append(
            AdrAnchor(
                adr_id=adr_id,
                title=title,
                repo=repo,
                commit=commit,
                paths=tuple(paths),
                sources=tuple(sources),
                excerpt=excerpt,
            )
        )
    return tuple(anchors)


def merge_frontmatter_on_append(
    existing_text: str,
    *,
    updated: str,
    body_addition: str,
    paths: Sequence[str] = (),
    sources: Sequence[str] = (),
    tags: Sequence[str] = (),
    commit: str | None = None,
) -> str:
    """Append an update section while refreshing `updated:` and merging frontmatter metadata."""
    fm, body = _split_frontmatter(existing_text)
    if not fm and not (paths or sources or tags):
        return f"{existing_text.rstrip()}\n\n## Update ({updated})\n\n{body_addition}\n"

    merged: dict[str, Any] = dict(fm)
    merged["updated"] = updated

    def _merge_list(key: str, new_items: Sequence[str]) -> None:
        if not new_items:
            return
        cur = list(_as_str_tuple(merged.get(key)))
        for item in new_items:
            clean = item.strip()
            if clean and clean not in cur:
                cur.append(clean)
        merged[key] = cur

    _merge_list("paths", paths)
    _merge_list("sources", sources)
    _merge_list("tags", tags)
    if commit and any(p.strip() for p in paths):
        merged["commit"] = commit

    body_clean = body.lstrip("\n").rstrip()
    return render_frontmatter(merged) + f"\n{body_clean}\n\n## Update ({updated})\n\n{body_addition}\n"


_YAML_RESERVED_SCALARS: frozenset[str] = frozenset({"true", "false", "null", "~"})


def _format_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if value is None:
        return "null"
    text = str(value)
    # Quote strings safely via JSON escaping for YAML double-quoted scalar compatibility;
    # always quote numeric-only strings (e.g. all-digit git short SHAs) and YAML keywords.
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return text
    if (
        text.lower() not in _YAML_RESERVED_SCALARS
        and not re.fullmatch(r"-?[0-9]+", text)
        and re.fullmatch(r"[a-z0-9_-]+", text)
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def render_frontmatter(fields: Mapping[str, Any]) -> str:
    """Render a deterministic YAML frontmatter block (`---\\n...\\n---\\n`)."""
    lines: list[str] = ["---"]
    for key, val in fields.items():
        if val is None:
            continue
        if isinstance(val, (list, tuple)):
            items = [item for item in val if item is not None and str(item).strip()]
            if not items:
                lines.append(f"{key}: []")
            elif key == "tags":
                rendered = ", ".join(json.dumps(str(i), ensure_ascii=False) for i in items)
                lines.append(f"{key}: [{rendered}]")
            else:
                lines.append(f"{key}:")
                for item in items:
                    lines.append(f"  - {json.dumps(str(item), ensure_ascii=False)}")
        else:
            lines.append(f"{key}: {_format_scalar(val)}")
    lines.append("---")
    return "\n".join(lines) + "\n"
