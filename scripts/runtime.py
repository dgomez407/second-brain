"""Runtime selection shared by setup and generated client configurations."""
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

if sys.version_info[:2] != (3, 14):
    raise SystemExit("Python 3.14.x is required.")


TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
CANDIDATES = Path(__file__).with_name("python-candidates.txt").read_text(encoding="utf-8").splitlines()


LAUNCHERS = {line: tuple(line.split()) for line in CANDIDATES}
LAUNCHERS[f'"{sys.executable}"'] = (sys.executable,)


@lru_cache
def available(argv):
    """Probe only installer-approved launchers, never arbitrary vault commands."""
    if argv not in LAUNCHERS.values() or not shutil.which(argv[0]):
        return False
    try:
        result = subprocess.run([*argv, "-I", "-B", "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 14))"],
                                capture_output=True, timeout=20)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@lru_cache
def python_argv():
    if os.environ.get("UV_RUN_RECURSION_DEPTH"):
        return next(argv for argv in LAUNCHERS.values() if argv[0] == "uv")
    return next(argv for argv in LAUNCHERS.values() if available(argv))


def python_command():
    return next(cmd for cmd, argv in LAUNCHERS.items() if argv == python_argv())


def standalone_source(template):
    """Inline the shared parser so isolated vault scripts need no sibling imports."""
    text = (TEMPLATES / template).read_text(encoding="utf-8")
    imports = [line for line in text.splitlines() if line.startswith("from wiki_references import ")]
    if len(imports) != 1:
        raise ValueError(f"Expected one shared parser import in {template}")
    parser = Path(__file__).with_name("wiki_references.py").read_text(encoding="utf-8")
    text = text.replace(imports[0], parser.rstrip())
    if template == "local_wiki_mcp.py":
        # Dependency order matters. Keep each helper self-contained and inline it once,
        # even when several modules reference it.
        for module in ("assistant_core", "session_work", "assistant_reasoning", "assistant_practice", "assistant_progress"):
            lines = [s for s in text.splitlines() if s.startswith(f"from {module} import ")]
            if not lines:
                raise ValueError(f"Missing shared {module} import")
            source = Path(__file__).with_name(module + ".py").read_text(encoding="utf-8")
            source = "\n".join(s for s in source.splitlines() if not s.startswith("from wiki_references import "))
            for i, line in enumerate(lines):
                text = text.replace(line, source if i == 0 else "", 1)
    return text
