from file_state import ownership, vault_names


def migrate(state):
    if not all(isinstance(state.get(key), dict) for key in ("created", "managed")):
        raise ValueError("Invalid v1 ownership data")
    created, installed = state["created"], state["managed"]
    allowed = vault_names()
    migrated = {k: v for k, v in state.items() if k not in ("created", "managed")}
    migrated["files"] = {
        name: dict(ownership=ownership(name), original_sha256=created.get(name),
                   installed_sha256=installed.get(name, created.get(name)),
                   baseline_eligible=name in created)
        for name in sorted(created.keys() | installed.keys()) if name in allowed
    }
    migrated["schema"] = 2
    return migrated
