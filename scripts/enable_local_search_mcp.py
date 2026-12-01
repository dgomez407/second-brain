#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# ///
"""Install and wire a zero-egress local SQLite FTS5 (BM25) MCP server.

Materializes ``.gemini/mcp/local_wiki_mcp.py`` inside the target vault and
registers the ``second-brain-fts5`` stdio server across:

    - ``.gemini/settings.json`` (Gemini CLI & Antigravity)
    - ``.claude/settings.json`` (Claude Code tool allow-list)
    - ``.mcp.json`` (Claude Code & universal CLI MCP clients)
    - ``.vscode/mcp.json`` (VS Code & GitHub Copilot)
    - ``AGENTS.local.md`` / ``GEMINI.local.md`` (status line sync)

Aligns with NIST SP 800-53 ``SC-7`` by performing ranked full-text BM25 search
strictly inside an in-memory SQLite FTS5 index with zero cloud egress.

Example:
    ::

        uv run scripts/enable_local_search_mcp.py --target ./brain
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _clean_host_path() -> str:
    """Return host ``PATH`` without ``uv run``'s ephemeral Python injection."""
    raw_path = os.environ.get("PATH", "")
    if not os.environ.get("UV_RUN_RECURSION_DEPTH"):
        return raw_path
    exe_dirs = {Path(sys.executable).parent, Path(sys.executable).resolve().parent}
    injected = {
        os.path.normcase(os.path.normpath(str(candidate)))
        for base in exe_dirs
        for candidate in (base, base / "Scripts", base / "bin")
    }
    kept = [
        entry
        for entry in raw_path.split(os.pathsep)
        if entry and os.path.normcase(os.path.normpath(entry)) not in injected
    ]
    return os.pathsep.join(kept)


def detect_python_argv() -> list[str]:
    """Discover the portable Python 3.14+ command prefix available on host ``PATH``."""
    host_path = _clean_host_path()
    probe_env = os.environ.copy()
    probe_env["PATH"] = host_path
    probe_env.pop("MSYS_NO_PATHCONV", None)
    probe_env.pop("UV_RUN_RECURSION_DEPTH", None)
    py_check = "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)"

    candidates: list[list[str]] = [
        ["python"],
        ["python3"],
        ["python3.14"],
        ["py", "-3.14"],
        ["py", "-3"],
        ["uv", "run", "--no-project", "python"],
        ["uv", "run", "--no-project", "--python", "3.14", "python"],
        ["uv", "run", "--no-project", "--no-config", "python"],
        ["uv", "run", "--no-project", "--no-config", "--python", "3.14", "python"],
    ]

    for argv in candidates:
        if not shutil.which(argv[0], path=host_path):
            continue
        try:
            res = subprocess.run(
                [*argv, "-c", py_check],
                env=probe_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode == 0:
                return argv
        except OSError:
            continue

    return ["python"]

MCP_LINES = [
    "#!/usr/bin/env python3",
    "# /// script",
    '# requires-python = ">=3.14"',
    "# ///",
    '"""Zero-dependency Python 3.14+ stdlib SQLite FTS5 (BM25) MCP server over stdio.',
    "",
    "Exposes the ``wiki_bm25_search`` JSON-RPC 2.0 tool across compiled",
    "``wiki/**/*.md`` pages using an ephemeral in-memory FTS5 index with",
    "Porter stemming and zero network egress (NIST SP 800-53 SC-7).",
    '"""',
    "",
    "from contextlib import closing",
    "import json",
    "import sqlite3",
    "import sys",
    "from pathlib import Path",
    "",
    "def build_index(vault_root: Path) -> sqlite3.Connection:",
    '    """Build an ephemeral in-memory SQLite FTS5 index of ``wiki/**/*.md``.',
    "",
    "    Args:",
    "        vault_root: Resolved path to the Second Brain vault root.",
    "",
    "    Returns:",
    "        Open in-memory ``sqlite3.Connection`` populated with ``wiki_fts``.",
    '    """',
    '    conn = sqlite3.connect(":memory:")',
    '    conn.execute("CREATE VIRTUAL TABLE wiki_fts USING fts5(path, title, body, tokenize=\'porter unicode61\');")',
    '    wiki_dir = vault_root / "wiki"',
    "    if wiki_dir.exists():",
    '        for md_file in wiki_dir.rglob("*.md"):',
    "            rel = md_file.relative_to(vault_root).as_posix()",
    '            text = md_file.read_text(encoding="utf-8", errors="replace")',
    "            title = md_file.stem",
    "            for line in text.splitlines()[:15]:",
    '                if line.startswith("title:"):',
    '                    title = line.split(":", 1)[1].strip().strip(\'"\').strip("\\\'")',
    "                    break",
    '            conn.execute("INSERT INTO wiki_fts(path, title, body) VALUES (?, ?, ?)", (rel, title, text))',
    "    conn.commit()",
    "    return conn",
    "",
    "def search_wiki(vault_root: Path, query: str, limit: int = 8) -> list[dict]:",
    '    """Run a ranked BM25 full-text search over ``wiki/**/*.md``.',
    "",
    "    Args:",
    "        vault_root: Resolved path to the Second Brain vault root.",
    "        query: SQLite FTS5 ``MATCH`` query string.",
    "        limit: Maximum number of ranked hits to return.",
    "",
    "    Returns:",
    "        List of result dictionaries containing ``path``, ``title``,",
    "        ``excerpt``, and ``bm25_score``.",
    '    """',
    "    with closing(build_index(vault_root)) as conn:",
    "        rows = conn.execute(",
    '            "SELECT path, title, snippet(wiki_fts, 2, \'[\', \']\', \' ... \', 24), bm25(wiki_fts) AS r "',
    '            "FROM wiki_fts WHERE wiki_fts MATCH ? ORDER BY r LIMIT ?",',
    "            (query, limit),",
    "        ).fetchall()",
    '    return [{"path": r[0], "title": r[1], "excerpt": r[2], "bm25_score": round(r[3], 4)} for r in rows]',
    "",
    "def send(req_id, result=None, error=None) -> None:",
    '    """Serialize and flush a single JSON-RPC 2.0 response line to stdout.',
    "",
    "    Args:",
    "        req_id: Request identifier echoed back to the MCP client.",
    "        result: Success payload dictionary (mutually exclusive with ``error``).",
    "        error: JSON-RPC error dictionary when reporting a failure.",
    '    """',
    '    msg = {"jsonrpc": "2.0", "id": req_id}',
    "    if error is not None:",
    '        msg["error"] = error',
    "    else:",
    '        msg["result"] = result',
    '    sys.stdout.write(json.dumps(msg) + "\\n")',
    "    sys.stdout.flush()",
    "",
    "def main() -> None:",
    '    """Serve MCP ``initialize``, ``tools/list``, and ``tools/call`` over stdio."""',
    "    vault_root = Path.cwd().resolve()",
    "    for raw_line in sys.stdin:",
    "        line = raw_line.strip()",
    "        if not line:",
    "            continue",
    "        try:",
    "            req = json.loads(line)",
    "        except json.JSONDecodeError, RecursionError:",
    "            continue",
    "        if not isinstance(req, dict):",
    "            continue",
    '        method = req.get("method", "")',
    '        req_id = req.get("id")',
    '        if method == "initialize":',
    "            send(req_id, {",
    '                "protocolVersion": "2024-11-05",',
    '                "capabilities": {"tools": {}},',
    '                "serverInfo": {"name": "second-brain-local-fts5", "version": "1.0.0"},',
    "            })",
    '        elif method == "tools/list":',
    '            send(req_id, {"tools": [{',
    '                "name": "wiki_bm25_search",',
    '                "description": "Ranked BM25 full-text search across compiled wiki/**/*.md notes.",',
    '                "inputSchema": {',
    '                    "type": "object",',
    '                    "properties": {',
    '                        "query": {"type": "string"},',
    '                        "limit": {"type": "integer", "default": 8}',
    "                    },",
    '                    "required": ["query"]',
    "                }",
    "            }]})",
    '        elif method == "tools/call":',
    '            params = req.get("params")',
    '            args = params.get("arguments", {}) if isinstance(params, dict) else {}',
    "            if not isinstance(args, dict):",
    "                args = {}",
    "            try:",
    '                hits = search_wiki(vault_root, str(args.get("query", "")), int(args.get("limit", 8)))',
    '                send(req_id, {"content": [{"type": "text", "text": json.dumps(hits, indent=2)}]})',
    "            except Exception as exc:",
    '                send(req_id, {"content": [{"type": "text", "text": f"Search error: {exc}"}], "isError": True})',
    "        elif req_id is not None:",
    '            send(req_id, error={"code": -32601, "message": f"Unsupported method: {method}"})',
    "",
    'if __name__ == "__main__":',
    "    main()",
    "",
]


def main() -> None:
    """Parse CLI arguments, write the FTS5 MCP server, and wire client configs.

    Exits with status code ``1`` if ``<target>/.gemini/settings.json`` does not
    exist (``bootstrap_vault.py`` must be run first).
    """
    parser = argparse.ArgumentParser(
        description="Enable local SQLite FTS5 BM25 MCP server across LLM harnesses.",
        suggest_on_error=True,
    )
    parser.add_argument("--target", default="./brain", help="Path to vault root")
    args = parser.parse_args()

    vault_root = Path(args.target).resolve()
    settings_path = vault_root / ".gemini" / "settings.json"
    if not settings_path.is_file():
        print(f"[ERROR] {settings_path} not found. Run bootstrap_vault.py first.", file=sys.stderr)
        sys.exit(1)

    mcp_script = vault_root / ".gemini" / "mcp" / "local_wiki_mcp.py"
    mcp_script.parent.mkdir(parents=True, exist_ok=True)
    mcp_script.write_text("\n".join(MCP_LINES), encoding="utf-8", newline="\n")

    py_argv = detect_python_argv()
    mcp_cmd = py_argv[0]
    mcp_args = [*py_argv[1:], ".gemini/mcp/local_wiki_mcp.py"]

    # 1. Wire Gemini CLI / Antigravity settings
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    settings.setdefault("mcpServers", {})
    settings["mcpServers"]["second-brain-fts5"] = {
        "command": mcp_cmd,
        "args": mcp_args,
        "trust": True,
    }
    allowed = settings.setdefault("tools", {}).setdefault("allowed", [])
    if "mcp__second-brain-fts5__wiki_bm25_search" not in allowed:
        allowed.append("mcp__second-brain-fts5__wiki_bm25_search")
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

    # 2. Wire Claude Code permissions if present
    claude_settings_path = vault_root / ".claude" / "settings.json"
    if claude_settings_path.is_file():
        claude_cfg = json.loads(claude_settings_path.read_text(encoding="utf-8"))
        claude_allow = claude_cfg.setdefault("permissions", {}).setdefault("allow", [])
        if "mcp__second-brain-fts5__wiki_bm25_search" not in claude_allow:
            claude_allow.append("mcp__second-brain-fts5__wiki_bm25_search")
        claude_settings_path.write_text(json.dumps(claude_cfg, indent=2) + "\n", encoding="utf-8")

    # 3. Wire universal .mcp.json (Claude Code / CLI MCP clients)
    mcp_json_path = vault_root / ".mcp.json"
    mcp_cfg = json.loads(mcp_json_path.read_text(encoding="utf-8")) if mcp_json_path.is_file() else {}
    mcp_cfg.setdefault("mcpServers", {})
    mcp_cfg["mcpServers"]["second-brain-fts5"] = {
        "command": mcp_cmd,
        "args": mcp_args,
    }
    mcp_json_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")

    # 4. Wire .vscode/mcp.json (VS Code / GitHub Copilot)
    vscode_mcp_path = vault_root / ".vscode" / "mcp.json"
    vscode_mcp_path.parent.mkdir(parents=True, exist_ok=True)
    vscode_cfg = json.loads(vscode_mcp_path.read_text(encoding="utf-8")) if vscode_mcp_path.is_file() else {}
    vscode_cfg.setdefault("servers", {})
    vscode_cfg["servers"]["second-brain-fts5"] = {
        "type": "stdio",
        "command": mcp_cmd,
        "args": mcp_args,
    }
    vscode_mcp_path.write_text(json.dumps(vscode_cfg, indent=2) + "\n", encoding="utf-8")

    # 5. Keep AGENTS.local.md (and legacy GEMINI.local.md if present) status in sync to prevent lint drift
    old_line = "- Local FTS5 Search MCP: Disabled by default (enable via `enable_local_search_mcp.py` at >150 nodes)"
    new_line = "- Local FTS5 Search MCP: Enabled (`second-brain-fts5` via `.gemini/mcp/local_wiki_mcp.py` in `.gemini/settings.json`, `.mcp.json`, and `.vscode/mcp.json`)"
    for local_name in ("AGENTS.local.md", "GEMINI.local.md"):
        local_md = vault_root / local_name
        if local_md.is_file():
            text = local_md.read_text(encoding="utf-8")
            if old_line in text:
                local_md.write_text(text.replace(old_line, new_line), encoding="utf-8")

    print(f"[OK] Installed local SQLite FTS5 MCP server -> {mcp_script}")


if __name__ == "__main__":
    main()
