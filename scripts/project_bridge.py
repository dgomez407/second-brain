"""Scoped stdio entry point. Run with the trusted installer's isolated Python."""
import importlib.util
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from project_registry import resolve


def connection(workspace, key, generation, client):
    root, binding = resolve(workspace)
    if resolve(Path.cwd())[1]["id"] != binding["id"]:
        raise ValueError("Start the client in the registered workspace")
    if (binding["id"] != key or binding.get("grants", {}).get(client, binding["generation"]) != generation or client not in binding["clients"]):
        raise ValueError("This client attachment is not active")
    return root, binding["project"]


def serve(workspace, key, generation, client):
    initial = connection(workspace, key, generation, client)
    os.environ.update(SECOND_BRAIN_PROJECT=initial[1], SECOND_BRAIN_CLIENT=client,
                      SECOND_BRAIN_REASON_MODEL="", SECOND_BRAIN_EMBED_MODEL="")

    def allowed():
        try:
            return connection(workspace, key, generation, client) == initial
        except (ValueError, KeyError, OSError, TypeError):
            return False

    spec = importlib.util.spec_from_file_location("attached_server", HERE.parent / "templates/local_wiki_mcp.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    server.main(initial[0], allowed)


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit("Use a reviewed project connection")
    try:
        serve(*sys.argv[1:])
    except (ValueError, KeyError, OSError):
        raise SystemExit("Project attachment unavailable. Review the project and client.")
