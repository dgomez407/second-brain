"""Run each schema conversion exactly once without modifying the input."""
from . import v1_to_v2

VERSION = 2
STEPS = {1: v1_to_v2.migrate}


def migrate(state):
    version = state.get("schema")
    if type(version) is not int or not 1 <= version <= VERSION:
        raise ValueError("Unsupported vault manifest version. Check the installer version.")
    while version < VERSION:
        state = STEPS[version](state)
        version += 1
        if state["schema"] != version:
            raise ValueError("Manifest migration returned an unexpected version")
    return state
