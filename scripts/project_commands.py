"""Owner-only project management. Every mutation is bound to a separate reviewed preview."""
from copy import deepcopy
from pathlib import Path
import json
import re

from assistant_core import distinct_fields, label, read_state, scoped_pages
from project_registry import (backup_path, check_separate, digest, find_binding, folder_path, identify,
                              now, read_registry, regular, save_registry, slug, validate_associations, vault_identity, vault_root)
from project_clients import CLIENTS, connection_config, external_preview, helper_text, integration_path, managed_plan
from project_knowledge import dashboard, markdown_report, profile, profile_summary, profile_status, shared_lessons, transfer


def configure(cmd):
    cmd.add_argument("--workspace", type=Path, default=Path.cwd())
    cmd.add_argument("--request", required=True)
    cmd.add_argument("--vault", type=label)
    cmd.add_argument("--project", type=label)
    cmd.add_argument("--binding")
    cmd.add_argument("--remap", action="append", nargs=2, metavar=("OLD", "NEW"), default=[])
    cmd.add_argument("--name")
    cmd.add_argument("--alias", action="append", default=[])
    cmd.add_argument("--domain", type=label)
    cmd.add_argument("--type", choices=("software", "research", "writing", "general"))
    cmd.add_argument("--document", action="append", default=[])
    cmd.add_argument("--client", choices=CLIENTS)
    cmd.add_argument("--settings", type=Path)
    cmd.add_argument("--lesson")
    cmd.add_argument("--text", default="")
    cmd.add_argument("--recipient", type=label)
    cmd.add_argument("--scope", choices=("global", "domain", "project"), default="project")
    cmd.add_argument("--approve", help="Review ID from a separate local preview")


REQUESTS = {
    "register": r"register (?:this|my) (?:second brain|vault)",
    "clients": r"(?:show|list|check) (?:my |available )?clients",
    "vaults": r"(?:show me|list) (?:my |available )?vaults",
    "default": r"(?:set|make) (?:this |my )?(?:the |my )?default vault",
    "relocate": r"(?:relocate|reconnect) (?:this |my )?vault",
    "helper": r"(?:install|update|remove|recover) (?:the )?(?:second brain |project )?helper",
    "attach": r"(?:connect|attach|link) this (?:project|repository|repo|folder|workspace)(?: to (?:my |the )?(?:second brain|vault))?",
    "status": r"(?:is this (?:project|workspace|repository|folder) (?:connected|attached)|check (?:my |this )?connection)",
    "list": r"(?:show me|list) (?:all )?(?:my )?(?:connected |attached |registered )?projects",
    "detach": r"(?:disconnect|detach|unlink) this project(?: from my second brain)?",
    "archive": r"archive this project",
    "forget": r"forget this project(?: attachment)?",
    "reconnect": r"(?:reconnect|reattach) this project",
    "move": r"(?:move|relocate) this project",
    "switch": r"switch this project to (?:my |the )?(?:[a-z0-9-]+ )?vault",
    "profile": r"(?:review|refresh|update|build) (?:this |my |the )?project(?: profile)?",
    "clear_profile": r"(?:remove|clear|forget) (?:this |my |the )?project profile",
    "show_profile": r"(?:show (?:me )?(?:this |my |the )?project profile|bring me up to speed on this project)",
    "dashboard": r"(?:show (?:me )?(?:my |the )?project dashboard|what am i working on across (?:all )?my projects|which projects are blocked|what have i neglected|what (?:have i learned|did i learn) this month|show (?:my )?monthly review|show (?:my )?duplicate research|show (?:my )?project report)",
    "enable": r"(?:enable|authorize) (?:this )?client",
    "disable": r"(?:disable|revoke) (?:this )?client",
    "settings": r"(?:show|install|update|remove|recover) (?:the )?(?:client |connection )?settings",
    "transfer": r"(?:share|transfer) this (?:lesson|procedure|preference)",
    "revoke": r"(?:revoke|withdraw) this (?:lesson|procedure|preference)",
    "lessons": r"(?:show (?:me )?(?:my )?shared lessons|have i solved something like this before)",
    "backup": r"back up (?:my |the )?project registry",
    "restore": r"restore (?:my |the )?project registry",
}


def intent(request):
    phrase = " ".join(request.lower().split()).removeprefix("please ").rstrip(".!?")
    for action, pattern in REQUESTS.items():
        if re.fullmatch(pattern, phrase):
            return action, phrase
    return None, phrase


def describe(binding):
    return {key: binding[key] for key in ("id", "name", "project", "type", "aliases", "vault", "domain",
                                         "state", "clients", "updated", "location")}


def summary(rows):
    return "\n".join(f'{r["vault"]} / {r.get("project", "unavailable")} — ' +
                     (f'{r["due"]} due, {r["questions"]} open questions, {r["profile_alerts"]} changed or missing '
                      f'documents, {r["unavailable"]} unavailable workspaces, {r["disputed_decisions"]} disputed '
                      f'decisions, {r["pending"]} pending items, {r["lessons"]} lessons. Latest active record {r["latest"]}.'
                      if "due" in r else "Check the vault location.") for r in rows) or "No attached projects."


def manage(args):
    action, phrase = intent(args.request)
    if not action:
        raise ValueError("Ask to connect this project to my Second Brain, check the connection or show my projects.")
    before = read_registry()
    state = deepcopy(before)
    bindings, vaults = state["bindings"], state["vaults"]
    # Stable across one preview and its confirmation, distinct after any committed change.
    token = digest([before, action, str(args.workspace), args.vault, args.project])
    updated = None

    def show(message, **details):
        if args.approve:
            raise ValueError("This is a read-only request")
        return dict(action=action, saved=False, message=message, **details)

    def review(message, **details):
        review_id = digest([action, before, state, details, phrase])
        if args.approve:
            if args.approve != review_id:
                raise ValueError("Preview no longer matches. Review the current changes before approval.")
            if updated:
                updated["updated"] = now()
            save_registry(before, state)
        return dict(action=action, saved=bool(args.approve), message=message, review_id=review_id, **details)

    if action == "clients":
        from shutil import which
        commands = {"copilot": "code", "cursor": "cursor"}
        return show("Local launcher hints only. Confirm MCP support, permissions and startup folder in the client.",
                    clients=[dict(client=c, on_path=bool(which(commands.get(c, c))) if c != "mcp" else None,
                                  format="toml" if c == "codex" else "json") for c in CLIENTS])
    if action == "vaults":
        available = []
        for alias, info in vaults.items():
            try:
                vault_root(state, alias)
                status = "available"
            except (OSError, ValueError):
                status = "unavailable"
            available.append(dict(vault=alias, path=info["path"], health=status, default=alias == state["default"]))
        return show("Registered local vaults." if vaults else "No registered vaults. Ask to register this vault.",
                    vaults=available)
    if action == "list":
        return show("Local project registry, including inactive entries.", projects=[describe(b) for b in bindings.values()])
    if action == "dashboard":
        rows = dashboard(state)
        if "duplicate research" in phrase:
            rows = [row for row in rows if row.get("status") or row["similar_projects"]]
            if not rows:
                return show("No matching question terms across active projects.", projects=[])
        if "month" in phrase or "report" in phrase or "duplicate research" in phrase:
            report = markdown_report(rows)
            if args.settings:
                path = integration_path(args.settings, state)
                if path.exists() or path.suffix != ".md":
                    raise ValueError("Choose a new private Markdown file")
                return external_preview(state, path, None, report, dict(action=action, markdown=report,
                                        message="Write this private project review."), args.approve)
            return show(report, projects=rows, markdown=report)
        if phrase == "which projects are blocked":
            rows = [r for r in rows if r.get("status") or r["unavailable"] or r["profile_alerts"]
                    or r["questions"] or r["disputed_decisions"]]
            return show("Possible blockers only. " + (summary(rows) if rows else "No visible signals."), projects=rows)
        if phrase == "what have i neglected":
            rows.sort(key=lambda r: r.get("latest", "unknown"))
            return show("Oldest recorded activity first. " + summary(rows), projects=rows)
        return show(summary(rows), projects=rows)
    if action == "helper":
        if args.client not in (None, "codex"):
            raise ValueError("Use the shared user helper or select the Codex skills folder")
        directory = ".codex" if args.client == "codex" else ".agents"
        path = Path.home().resolve() / directory / "skills/second-brain/SKILL.md"
        if args.settings:
            path = args.settings
            if not path.is_absolute() or path.parts[-3:] != ("skills", "second-brain", "SKILL.md"):
                raise ValueError("Choose the full user helper path ending in skills/second-brain/SKILL.md")
        operation = phrase.split()[0]
        helper = dict(action=action, instructions=None if operation in ("remove", "recover") else helper_text())
        return managed_plan(state, integration_path(path, state, create=True), operation, helper, args.approve)
    if action == "backup":
        if not args.settings:
            raise ValueError("Choose a new private backup file in your home folder")
        path = integration_path(args.settings, state)
        if path.exists():
            raise ValueError("Choose a new backup file")
        backup = dict(version=1, vaults=vaults, default=state["default"],
                      default_chosen=state.get("default_chosen", False), bindings={})
        for key, item in bindings.items():
            backup["bindings"][key] = describe(item) | dict(clients=[], state="disconnected")
        return external_preview(state, path, None, json.dumps(backup, indent=2) + "\n",
                                dict(action=action, message="Back up private paths and associations without grants, excerpts or lessons."), args.approve)
    if action == "restore":
        if not args.settings or bindings or vaults:
            raise ValueError("Restore into an empty registry from a trusted associations backup")
        path = integration_path(args.settings, state)
        if not regular(path) or path.stat().st_size > 2**20:
            raise ValueError("Choose a regular registry backup under one MiB")
        backup = json.loads(path.read_bytes(), object_pairs_hook=distinct_fields)
        if not isinstance(backup, dict) or backup.get("version") != 1:
            raise ValueError("Unknown backup format")
        validate_associations(backup, backup=True)
        mappings = [(backup_path(old), Path(new)) for old, new in args.remap]
        if any(not new.is_absolute() or ".." in new.parts for _, new in mappings):
            raise ValueError("Use absolute paths for remapping")

        def relocated(old):
            path = backup_path(old)
            matches = []
            for previous, new in mappings:
                if type(path) is type(previous) and path.is_relative_to(previous):
                    parts = path.relative_to(previous).parts
                    if any(len(Path(part).parts) != 1 or Path(part).name != part or ":" in part for part in parts):
                        raise ValueError("Remap incompatible path names individually")
                    matches.append(new.joinpath(*parts))
            if len(matches) > 1:
                raise ValueError("Ambiguous path remapping")
            if matches:
                return matches[0]
            if not Path(old).is_absolute():
                raise ValueError("Remap paths from the original machine")
            return old

        for alias, data in backup["vaults"].items():
            info = vault_identity(relocated(data["path"]))
            if info in vaults.values():
                raise ValueError("Duplicate destination vault")
            vaults[label(alias)] = info
        if backup["default"] not in vaults:
            raise ValueError("Missing default vault")
        state["default"] = backup["default"]
        state["default_chosen"] = backup.get("default_chosen") is True
        for key, row in backup["bindings"].items():
            if not re.fullmatch("[a-f0-9]{32}", key) or row["vault"] not in vaults:
                raise ValueError("Invalid backup association")
            location = identify(relocated(row["location"]["path"]))
            check_separate(state, location)
            if find_binding(state, location["path"], exact=True):
                raise ValueError("Duplicate backup association")
            bindings[key] = dict(id=key, location=location, project=label(row["project"]), vault=row["vault"],
                                 name=row["name"], aliases=row["aliases"], type=row["type"], domain=row["domain"],
                                 state="disconnected", clients=[], generation=token, updated=row["updated"])
        return review("Restore disconnected associations only. Review every path before reconnecting.",
                      projects=[describe(b) for b in bindings.values()], vaults=vaults, backup_digest=digest(backup))
    if action in ("register", "relocate", "default"):
        alias = args.vault
        if not alias:
            raise ValueError("Choose a short vault alias")
        if action == "default":
            vault_root(state, alias)
            state["default"] = alias
            state["default_chosen"] = True
            return review("Change the default vault for new connections only.", vault=alias)
        info = vault_identity(args.target)
        if action == "register" and alias in vaults:
            raise ValueError("This alias already exists. Review a relocation instead.")
        if action == "relocate" and alias not in vaults:
            raise ValueError("Unknown vault")
        if any(v["identity"] == info["identity"] for a, v in vaults.items() if a != alias):
            raise ValueError("This vault is already registered")
        vaults[alias] = info
        state["default"] = state["default"] or alias
        if action == "relocate":
            state["transfers"] = [s for s in state["transfers"] if s["vault"] != alias]
        for b in bindings.values():
            check_separate(state, b["location"])
            if b["vault"] == alias:
                b.update(state="disconnected", clients=[], grants={}, generation=token, profile=[])
        return review("Register this local vault." if action == "register" else
                      "Replace the vault location. Disconnect workspaces and clear profile excerpts, lesson transfers and client access.",
                      vault=alias, location=info, default=state["default"])

    def check_scope(alias, project):
        root = vault_root(state, alias)
        existing = bool(any(b["project"] == project and b["vault"] == alias for b in bindings.values())
                        or any(r["project"] == project for r in read_state(root)[1]["items"])
                        or scoped_pages(root, project) or scoped_pages(root, project, historical=True))
        if existing and args.project != project:
            raise ValueError("This name already has knowledge. Explicitly choose that project to join or supply a new name.")
        return existing

    workspace = folder_path(args.workspace)
    if action == "attach":
        if find_binding(state, workspace, exact=True):
            raise ValueError("Already registered. Check status, reconnect or switch vaults.")
        if not vaults:
            return show("Register an installed vault first. Provide its folder and a short alias.", vaults=[])
        if not args.vault and len(vaults) > 1 and not state.get("default_chosen"):
            return show("Which vault should hold this project?", choices=sorted(vaults))
        alias = args.vault or state["default"]
        root = vault_root(state, alias)
        location = identify(workspace)
        check_separate(state, location)
        if any(b["location"]["identity"] == location["identity"] for b in bindings.values()):
            raise ValueError("Known folder at a different path. Review a move with its binding ID.")
        project = args.project or slug(args.name or workspace.name)
        existing = check_scope(alias, project)
        key = token[:32]
        updated = bindings[key] = dict(id=key, state="attached", generation=token, updated=None,
                                       vault=alias, project=project, location=location, clients=[],
                                       name=args.name or workspace.name, aliases=args.alias, domain=args.domain,
                                       type=args.type or ("software" if location["repository"] else "general"))
        validate_associations(state)
        return review("Join an existing knowledge scope." if existing else "Connect a new project without editing its files.",
                      attachment=describe(updated), vault_path=str(root), existing_scope=existing,
                      policy="Local access only. No automatic capture or sharing. Review documents separately.")
    if args.binding:
        binding = bindings.get(args.binding)
        if action not in ("move", "forget", "detach", "archive") and not (
                action == "settings" and phrase.startswith(("remove", "recover"))):
            raise ValueError("Use the current workspace for this operation")
    else:
        binding = find_binding(state, workspace)
    if not binding:
        if action == "status":
            return show("This workspace is not connected.", connected=False)
        raise ValueError("No matching attachment. Check your project list.")
    if args.project and binding["project"] != args.project:
        raise ValueError("The workspace belongs to another project")
    if action == "status":
        connected = binding["state"] == "attached"
        if connected:
            vault_root(state, binding["vault"])
        return show(f'{binding["name"]} is {binding["state"]} in {binding["vault"]} / {binding["project"]}.',
                    connected=connected, attachment=describe(binding), profile=profile_status(binding) if connected else {})
    updated = binding
    if action in ("forget", "switch", "move"):
        for share in state["transfers"]:
            if binding["id"] in share["destinations"]:
                share["destinations"].remove(binding["id"])
        state["transfers"] = [s for s in state["transfers"] if s["destinations"]]
    if action == "forget":
        del bindings[binding["id"]]
        state["transfers"] = [s for s in state["transfers"] if s["source"] != binding["id"]]
        return review("Remove this association, profile and outgoing transfers. Vault notes, records, backups and client settings remain.",
                      removed=describe(binding))
    if action in ("detach", "archive", "reconnect", "switch", "move"):
        previous = describe(binding)
        existing = False
        if action == "reconnect" and binding["state"] == "attached":
            return show("Already connected.", attachment=describe(binding))
        if action == "switch":
            name = re.fullmatch(r"switch this project to (?:my |the )?([a-z0-9-]+) vault", phrase)
            alias = args.vault or (name and name[1])
            if not alias or (name and alias != name[1]):
                raise ValueError("Choose the destination vault explicitly")
            if alias == binding["vault"]:
                raise ValueError("Already using this vault")
            existing = check_scope(alias, binding["project"])
            binding.update(vault=alias, profile=[])
        if action == "move":
            location = identify(workspace)
            check_separate(state, location)
            if location["identity"] != binding["location"]["identity"] or find_binding(state, workspace, exact=True):
                raise ValueError("Move only the same folder. Attach a clone separately with the intended project name.")
            binding.update(location=location, profile=[])
        if action in ("move", "reconnect"):
            vault_root(state, binding["vault"])
        status = {"detach": "disconnected", "archive": "archived"}.get(action, "attached")
        if action == "move":
            status = binding["state"]
        binding.update(state=status, clients=[], grants={}, generation=token)
        if action in ("move", "switch"):
            state["transfers"] = [s for s in state["transfers"] if s["source"] != binding["id"]]
        return review(("Join existing knowledge. " if existing else "") +
                      ("Clear profile and related transfers. " if action in ("move", "switch") else "") +
                      "Invalidate client connections. Vault knowledge stays in place.", existing_scope=existing,
                      previous=previous, attachment=describe(binding))
    maintenance = action == "settings" and phrase.startswith(("remove", "recover"))
    if binding["state"] != "attached" and not maintenance:
        raise ValueError("Reconnect before using this project")
    if not maintenance:
        vault_root(state, binding["vault"])
    if action == "clear_profile":
        removed = [s["name"] for s in binding.get("profile", [])]
        binding["profile"] = []
        return review("Remove selected excerpts from this binding only. Original files and vault notes remain.",
                      removed=removed, project=binding["project"])
    if action == "profile":
        old = {s["name"]: s["sha256"] for s in binding.get("profile", [])}
        sources = profile(binding, args.document or list(old))
        prior = {s["name"]: s["evidence"] for s in binding.get("profile", [])}
        changes = []
        for source in sources:
            previous = prior.get(source["name"], [])
            current = source["evidence"]
            if previous != current:
                changes.append(dict(document=source["name"],
                                    added=[r["line"] for r in current if r not in previous],
                                    removed=[r["line"] for r in previous if r not in current]))
        binding["profile"] = sources
        return review("Review these untrusted excerpts. Save only in the private local registry. No document instructions will run.",
                      sources=sources, analysis=profile_summary(sources), excerpt_changes=changes,
                      changed=[s["name"] for s in sources if old.get(s["name"]) != s["sha256"]],
                      removed=sorted(set(old) - {s["name"] for s in sources}), project=binding["project"])
    if action == "show_profile":
        status = profile_status(binding)
        current = [s for s in binding.get("profile", []) if status[s["name"]] == "current"]
        return show("Current source excerpts only. Categories are suggestions. Verify the originals." if status
                    else "Ask to review this project and select the documents you want to include.",
                    project=binding["project"], health=status,
                    sources=current, analysis=profile_summary(current))
    if action == "lessons":
        from session_work import words
        terms = words(args.text)
        matches = [(len(terms & words(text)), text) for text in shared_lessons(state, binding)]
        return show("Approved generalizations ranked by shared words. Check applicability.",
                    lessons=[text for score, text in sorted(matches, reverse=True) if score or not terms][:10])
    if action == "transfer":
        share = transfer(state, binding, args.recipient, args.lesson, args.text, args.scope)
        if share["kind"] != phrase.split()[-1]:
            raise ValueError("Review the record type before sharing")
        if share in state["transfers"]:
            raise ValueError("Already shared")
        state["transfers"].append(share)
        return review("Review the exact wording and recipients. The original and its history stay private.",
                      transfer=share, audience=[describe(bindings[k]) for k in share["destinations"]])
    if action == "revoke":
        matches = [s for s in state["transfers"] if s["source"] == binding["id"]
                   and s["lesson"] == args.lesson and s.get("kind", "lesson") == phrase.split()[-1]]
        if not matches:
            raise ValueError("Choose a transferred lesson from this workspace")
        state["transfers"] = [s for s in state["transfers"] if s not in matches]
        return review("Withdraw every local transfer of this lesson.", removed=matches)
    if action in ("enable", "disable", "settings"):
        client = args.client
        if action == "enable" and client not in binding["clients"]:
            binding.setdefault("grants", {})[client] = token
        snippet = connection_config(binding, client)
        if action == "enable":
            if client in binding["clients"]:
                return show("Already authorized. Review the client settings.", **snippet)
            binding["clients"].append(client)
            return review("Allow this client to use the project bridge. Visible pages and separately shared records only.",
                          **snippet)
        if client not in binding["clients"] and not maintenance:
            raise ValueError("Authorize this client first")
        if action == "disable":
            binding["clients"].remove(client)
            return review("Revoke client access. Remove any installed entry separately.", **snippet)
        if phrase.startswith("show"):
            return show("Review these client settings before installing.", **snippet)
        if not args.settings:
            raise ValueError("Choose a trusted local settings file")
        return managed_plan(state, integration_path(args.settings, state), phrase.split()[0],
                            dict(action=action, **snippet), args.approve, client=client)
    raise ValueError("Unknown attachment operation")
