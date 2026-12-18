"""Conflict snapshots, explicit state transitions and read-only history."""
import hashlib
import json
import re
import subprocess

from filesystem import replace_group, snapshot
from wiki_references import prose, LINK, wikilink_target

REGISTER = "rules/contradictions.json"
STATES = ("detected", "under-review", "resolved", "accepted", "superseded")


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in conflict register")
    return result


def conflicts(root, inventory, today, args):
    path = root / REGISTER
    if path.resolve() != path or path.is_symlink() or path.parent.is_junction():
        raise ValueError("Linked conflict register")
    data = path.read_bytes() if path.exists() else None
    records = json.loads(data, object_pairs_hook=unique_keys) if data is not None else {}
    if not isinstance(records, dict) or any(
        not isinstance(r, dict) or r.get("id") != key or r.get("state") not in STATES
        or not isinstance(r.get("history"), list) or not {"path", "evidence", "discovered", "sources"} <= r.keys()
        for key, r in records.items()
    ):
        raise ValueError("Invalid conflict register")
    for name, text in inventory.text.items():
        if not name.startswith("wiki/") or name == "wiki/log.md":
            continue
        visible = set(prose(text))
        pattern = r"(?im)^ {0,3}>[ \t]*\[!warning\] Conflicting Evidence.*(?:\n {0,3}>(?!\s*\[!).*)*"
        for match in re.finditer(pattern, text):
            block = match[0]
            if re.sub(r"^ {0,3}>[ \t]?", "", block.splitlines()[0]) not in visible:
                continue
            key = hashlib.sha256((name + "\0" + block).encode()).hexdigest()[:16]
            sources = sorted({wikilink_target(link) for link in LINK.findall(block)})
            records.setdefault(key, dict(id=key, path=name, evidence=block, sources=sources,
                                         discovered=str(today),
                                         state="detected", history=[]))
    if args.command == "contradictions":
        if args.id or args.state or args.reason or args.decision:
            if args.action != "review" or args.id not in records or not args.state:
                raise ValueError("Use review with an existing --id and --state")
            record = records[args.id]
            if record["state"] == args.state or (record["state"] != "under-review" and args.state != "under-review"):
                raise ValueError("Enter under-review before closing or reopening a conflict")
            if args.state != "under-review" and not args.reason.strip():
                raise ValueError("Provide a resolution --reason")
            record["state"] = args.state
            record["history"].append(dict(date=str(today), state=args.state,
                                          reason=args.reason, decision=args.decision))
        if args.action == "sync" or args.state:
            if not (root / "rules").is_dir():
                raise ValueError("Missing rules directory")
            replace_group(root, {REGISTER: json.dumps(records, indent=2, sort_keys=True) + "\n"},
                          expected={REGISTER: snapshot(data)})
    return [records[k] for k in sorted(records)]


def history(root, page, limit):
    if not 1 <= limit <= 500:
        raise ValueError("Use a limit between 1 and 500")
    if page and (not page.startswith(("wiki/", "inbox/", "raw/")) or ".." in page.split("/") or "\\" in page):
        raise ValueError("Expected a vault-relative wiki, inbox or raw path")
    if not (root / ".git").exists() or subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=root, capture_output=True
    ).returncode == 1:
        events = [line for line in prose((root / "wiki/log.md").read_text(encoding="utf-8"))
                  if line.startswith("- ") and "|" in line and (not page or page in line)]
        return dict(origin="ledger", events=events[-limit:][::-1])
    command = ["git", "--literal-pathspecs", "log", "--no-ext-diff", "--no-textconv",
               "--format=%h %aI %s", "--name-status", f"-{limit}"]
    command += ["--follow", "--", page] if page else ["--", "wiki", "raw", "inbox", "rules"]
    result = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError(result.stderr.strip())
    events = re.split(r"\n(?=[0-9a-f]+ \d{4}-)", result.stdout.strip()) if result.stdout else []
    return dict(origin="git", events=events)
