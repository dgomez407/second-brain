"""Build client settings and merge only installer-owned fields."""
import json
from runtime import LAUNCHERS, available, python_argv, python_command


def build_gemini_settings(model_name: str | None) -> str:
    settings: dict = {
        "$schema": "https://raw.githubusercontent.com/google-gemini/gemini-cli/main/schemas/settings.schema.json",
    }
    if model_name:
        settings["model"] = {
            "name": model_name,
            "reasoningEffort": "medium",
        }
    settings["context"] = {
        "fileName": [
            "AGENTS.md",
            "AGENTS.local.md",
            "GEMINI.md",
            "memory.md",
        ],
        "includeDirectories": [
            "wiki",
            "inbox",
            "rules",
            ".agents",
        ],
    }
    settings["tools"] = {
        "sandbox": True,
        "exclude": ["web_fetch"],
        "allowed": [
            "read_file",
            "list_directory",
            "glob",
            "grep_search",
            "write_file(wiki/**)",
            "replace(wiki/**)",
            "write_file(inbox/**)",
            "replace(inbox/**)",
        ],
        "ask": [
            "write_file(memory.md)",
            "replace(memory.md)",
            "write_file(now.md)",
            "replace(now.md)",
            "run_shell_command",
        ],
    }
    settings["hooks"] = {
        "PreToolUse": [
            {
                "matcher": "write_file|replace|delete_file|edit_file|run_shell_command",
                "hooks": [
                    {
                        "name": "nist-ac6-vault-boundary-guard",
                        "type": "command",
                        "command": python_command() + " .gemini/hooks/pre_tool_guard.py",
                        "timeout": 5000,
                    }
                ],
            }
        ],
        "PostToolUse": [
            {
                "matcher": "write_file|replace|edit_file|run_shell_command",
                "hooks": [
                    {
                        "name": "nist-au2-provenance-logger",
                        "type": "command",
                        "command": python_command() + " .gemini/hooks/post_tool_audit.py",
                        "timeout": 5000,
                    }
                ],
            }
        ],
    }
    return json.dumps(settings, indent=2) + "\n"


def build_claude_settings() -> str:
    settings = {
        "permissions": {
            "allow": [
                "Read",
                "Glob",
                "Grep",
                "Write(wiki/**)",
                "Edit(wiki/**)",
                "Write(inbox/**)",
                "Edit(inbox/**)",
            ],
            "ask": [
                "Write(memory.md)",
                "Edit(memory.md)",
                "Write(now.md)",
                "Edit(now.md)",
                "Bash",
            ],
            "deny": [
                "WebFetch",
            ],
        },
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Write|Edit|MultiEdit|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": python_command() + " .gemini/hooks/pre_tool_guard.py",
                            "timeout": 5,
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "Write|Edit|MultiEdit|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": python_command() + " .gemini/hooks/post_tool_audit.py",
                            "timeout": 5,
                        }
                    ],
                }
            ],
        },
    }
    return json.dumps(settings, indent=2) + "\n"


SERVER = ".gemini/mcp/local_wiki_mcp.py"
SERVICE = "second-brain-fts5"
TOOL = "mcp__second-brain-fts5__wiki_bm25_search"
SETTINGS = (".gemini/settings.json", ".claude/settings.json")
CLIENTS = {SETTINGS[0]: "mcpServers", ".mcp.json": "mcpServers", ".vscode/mcp.json": "servers"}


def load_object(text, name):
    try:
        value = json.loads(text)
    except ValueError as error:
        raise ValueError(f"{name} requires strict JSON: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{name} must contain a JSON object")
    return value


def encode(data):
    return json.dumps(data, indent=2) + "\n"


def merge_settings(name, existing, defaults, force):
    current = load_object(existing, name)
    expected = json.loads(defaults)
    for event, entries in expected["hooks"].items():
        groups = current.get("hooks", {}).get(event, [])
        for entry in entries:
            desired = entry["hooks"][0]
            script = ".gemini/" + desired["command"].split(".gemini/")[-1]
            known = {line + " " + script for line in LAUNCHERS}
            known.update(prefix + " " + script for prefix in (
                "py -3", "uv run --no-project python", "uv run --no-project --no-config python",
                "uv run --no-project --no-config --python 3.14 python",
            ))
            if force:
                # A matcher belongs to the entire group. Leave unrelated commands
                # under their original matcher and install our own group once.
                retained = []
                for group in groups:
                    hooks = [h for h in group.get("hooks", []) if h.get("command") not in known]
                    if hooks or not group.get("hooks"):
                        retained.append({**group, "hooks": hooks})
                current.setdefault("hooks", {})[event] = [*retained, entry]
            else:
                for group in groups:
                    for hook in group.get("hooks", []):
                        if hook.get("command") in known:
                            hook["command"] = desired["command"]
    if "model" in expected:
        current.setdefault("model", {})["name"] = expected["model"]["name"]
    return existing if current == json.loads(existing) else encode(current)


def configure_search(root, changes):
    """Validate all clients before the caller commits the in-memory plan."""
    command, *prefix = python_argv()
    for name in (*SETTINGS, ".mcp.json", ".vscode/mcp.json"):
        path = root / name
        text = changes.get(name)
        if text is None:
            text = path.read_text(encoding="utf-8") if path.exists() else "{}"
        cfg = load_object(text, name)
        if name in CLIENTS:
            server = cfg.setdefault(CLIENTS[name], {}).setdefault(SERVICE, {})
            server.update(command=command, args=[*prefix, SERVER])
            if name == SETTINGS[0]:
                server.setdefault("trust", True)
            if name == ".vscode/mcp.json":
                server["type"] = "stdio"
        if name in SETTINGS:
            section, key = ("tools", "allowed") if name == SETTINGS[0] else ("permissions", "allow")
            allowed = cfg.setdefault(section, {}).setdefault(key, [])
            if not isinstance(allowed, list):
                raise ValueError(f"{name}: expected an array in {section}.{key}")
            if TOOL not in allowed:
                allowed.append(TOOL)
        changes[name] = encode(cfg)
    for name in ("AGENTS.local.md", "GEMINI.local.md"):
        path = root / name
        if name in changes or path.is_file():
            text = changes[name] if name in changes else path.read_text(encoding="utf-8")
            changes[name] = text.replace(
                "- Local FTS5 Search MCP: Disabled by default (enable via `enable_local_search_mcp.py` at >150 nodes)",
                "- Local FTS5 Search MCP: Enabled (`second-brain-fts5`)"
            )


def check_settings(root, name, changes=None):
    text = (changes or {}).get(name)
    cfg = load_object(text if text is not None else (root / name).read_text(encoding="utf-8"), name)
    defaults = build_gemini_settings(None) if name == SETTINGS[0] else build_claude_settings()
    for event, entries in json.loads(defaults)["hooks"].items():
        expected = entries[0]
        script = expected["hooks"][0]["command"].split(" .gemini/")[-1]
        required = set(expected["matcher"].split("|"))
        matched = set()
        for group in cfg.get("hooks", {}).get(event, []):
            for hook in group.get("hooks", []):
                if hook.get("type") != "command":
                    continue
                command = hook.get("command", "")
                for launcher, argv in LAUNCHERS.items():
                    if command == f"{launcher} .gemini/{script}" and available(argv):
                        matcher = group.get("matcher", "")
                        matched.update(required if matcher in ("", "*", ".*") else matcher.split("|"))
        if not required <= matched:
            raise ValueError(f"{name}: missing or invalid {event} registration. Review hooks or use --force.")


def check_clients(root, changes=None):
    for name in SETTINGS:
        check_settings(root, name, changes)

def before_legacy_search(name, text):
    """Undo only the exact registration written by the v1 search installer."""
    cfg = load_object(text, name)
    if name == SETTINGS[0]:
        server = cfg.get("mcpServers", {}).get(SERVICE)
        if not any(server == {"command": cmd, "args": [*prefix, SERVER], "trust": True}
                   for cmd, *prefix in LAUNCHERS.values()):
            return None
        del cfg["mcpServers"][SERVICE]
        if not cfg["mcpServers"]:
            del cfg["mcpServers"]
        allowed = cfg.get("tools", {}).get("allowed")
    else:
        allowed = cfg.get("permissions", {}).get("allow")
    if not isinstance(allowed, list) or allowed[-1:] != [TOOL]:
        return None
    allowed.pop()
    return encode(cfg)
