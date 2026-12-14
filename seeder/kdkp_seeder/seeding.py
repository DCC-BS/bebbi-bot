"""Sync Open WebUI workspace resources (functions, tools, skills, prompts, models,
tool servers, admin config) from CONTENT_ROOT into Open WebUI through its REST API.

Idempotent: creates missing resources, updates existing ones, activates where
supported, and deletes only what content/removed.json lists. Ships with the content in the seeder image (seeder/Dockerfile) and runs
once per ArgoCD sync as a PostSync Job. Standard library only, no third-party
dependencies.
"""

import json
import os
import urllib.error
import urllib.parse

from kdkp_seeder.content import (
    CONTENT_ROOT,
    ENV_PLACEHOLDER,
    GRANT_FIELDS,
    ID_SEP,
    MODEL_FIELDS,
    PUBLIC_READ_GRANT,
    RESOURCES,
    SHARED_APIS,
    build,
    clean_grants,
    declared_global,
    declared_ids,
    declared_shared,
    declared_valves,
    encode_skill_file,
    ensure_public,
    grant_set,
    iter_files,
    load,
    missing_env,
    parse,
    sid,
)
from kdkp_seeder.owui_api import KEY, call, get_json, wait_health
from kdkp_seeder.seed_pure import (
    ABSENT_CODES,
    CONFIG_ENDPOINTS,
    CONFIG_WRITE_EXCLUDE,
    NULL_SIGNIFICANT,
    REMOVE_ENDPOINTS,
    REMOVED_FILE,
    SLIM_HINT,
    TOOL_SERVER_DEFAULTS,
    TOOL_SERVERS_PATH,
    UI_VISIBILITY_READ,
    UI_VISIBILITY_WRITE,
    _canon,
    _strip_nulls,
    config_error_hint,
    config_namespace,
    config_paths,
    deep_merge,
    get_desc,
    grants_endpoint,
    grants_missing,
    load_removed,
    merge_server,
    merge_source,
    merge_tool_servers,
    model_content_differs,
    model_grants_differ,
    model_needs_update,
    model_payload,
    needs_update,
    server_key,
    skill_file_sizes_differ,
    skill_files_differ,
    tool_server_payload,
)

__all__ = [
    "ABSENT_CODES",
    "CONFIG_ENDPOINTS",
    "CONFIG_WRITE_EXCLUDE",
    "CONTENT_ROOT",
    "ENV_PLACEHOLDER",
    "GRANT_FIELDS",
    "ID_SEP",
    "KEY",
    "MODEL_FIELDS",
    "NULL_SIGNIFICANT",
    "PUBLIC_READ_GRANT",
    "REMOVED_FILE",
    "REMOVE_ENDPOINTS",
    "RESOURCES",
    "SHARED_APIS",
    "SLIM_HINT",
    "TOOL_SERVERS_PATH",
    "TOOL_SERVER_DEFAULTS",
    "UI_VISIBILITY_READ",
    "UI_VISIBILITY_WRITE",
    "WriteDenied",
    "_canon",
    "_strip_nulls",
    "build",
    "call",
    "clean_grants",
    "config_error_hint",
    "config_namespace",
    "config_paths",
    "create",
    "declared_global",
    "declared_ids",
    "declared_shared",
    "declared_valves",
    "deep_merge",
    "ensure_active",
    "ensure_global",
    "ensure_grants",
    "ensure_public",
    "ensure_valves",
    "fetch_existing",
    "find_prompt",
    "find_skill_by_name",
    "get_desc",
    "get_json",
    "grant_set",
    "grants_endpoint",
    "grants_missing",
    "load",
    "load_removed",
    "main",
    "merge_server",
    "merge_source",
    "merge_tool_servers",
    "missing_env",
    "model_content_differs",
    "model_grants_differ",
    "model_needs_update",
    "model_payload",
    "needs_update",
    "parse",
    "process",
    "process_model",
    "remove_resources",
    "seed_configs",
    "seed_group",
    "seed_groups",
    "seed_models",
    "seed_resources",
    "seed_tool_servers",
    "seed_ui_visibility",
    "server_key",
    "sharing_denied_message",
    "sid",
    "skill_denied_message",
    "tool_server_payload",
    "update",
    "wait_health",
    "write_grants",
]


class WriteDenied(Exception):
    """The API key's user may not write this resource; the message says what to do."""


def _send(method, path, body=None):
    """Send an authenticated write through `call` and close the response cleanly."""
    resp = call(method, path, body) if body is not None else call(method, path)
    if resp is not None:
        resp.close()


def _run_logged(section, label, fn, *, hint_fn=None) -> int:
    """Run `fn()`; log HTTP/value/I/O errors under `section`/`label` and return 0 on success or 1 on failure."""
    try:
        fn()
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if label:
            print("ERROR", section, label, e.code, body, flush=True)
        else:
            print("ERROR", section, e.code, body, flush=True)
        if hint_fn is not None and (hint := hint_fn(body)):
            print("ERROR", section, label, "hint:", hint, flush=True)
        return 1
    except (WriteDenied, ValueError, OSError) as e:
        if label:
            print("ERROR", section, label, e, flush=True)
        else:
            print("ERROR", section, e, flush=True)
        return 1
    return 0


# Lists fetched during one run (main() turns this on): prompts and skills are found by listing all of them, so
# without it every prompt file would fetch the whole list again. A write to a type drops its list.
_listings: dict[str, list] | None = None


def _listing(path):
    """GET a list endpoint (a list, or {"items": [...]}) once per run while main() caches."""
    if _listings is not None and path in _listings:
        return _listings[path]
    items = get_json(path) or []
    if isinstance(items, dict):
        items = items.get("items", [])
    if _listings is not None:
        _listings[path] = items
    return items


def _forget_listing(api):
    """Drop the cached list of `api` after a write that changes it."""
    if _listings is not None:
        _listings.pop(f"/api/v1/{api}/", None)


def find_prompt(command):
    """Return the existing prompt object with this `command`, or None."""
    for p in _listing("/api/v1/prompts/"):
        if p.get("command") == command:
            return p
    return None


def find_skill_by_name(name):
    """Return the existing skill object with this `name`, or None."""
    for s in _listing("/api/v1/skills/"):
        if s.get("name") == name:
            return get_json("/api/v1/skills/id/" + urllib.parse.quote(s["id"], safe="")) or s
    return None


def fetch_existing(res, rid):
    """Return the live resource object for `rid`, or None if it doesn't exist."""
    api = res["api"]
    if api == "prompts":
        return find_prompt(rid)
    return get_json(f"/api/v1/{api}/id/{rid}", ABSENT_CODES.get(api, (404,)))


def write_grants(api, resource, grants, name=None):
    """Replace the grants of a resource through its access endpoint. Server-owned fields are stripped."""
    body = {"access_grants": clean_grants(grants)}
    if api == "models":
        body["id"] = resource
        if name:
            body["name"] = name
    _send("POST", grants_endpoint(api, resource), body)


def skill_denied_message(skill_id, existing):
    """Explain a refused skill update."""
    owner_id = existing.get("user_id") or "?"
    owner = (existing.get("user") or {}).get("name")
    if not owner and owner_id != "?":
        try:
            owner = (get_json("/api/v1/users/" + urllib.parse.quote(owner_id, safe="")) or {}).get("name")
        except urllib.error.HTTPError:
            owner = None
    return (
        f"skill {skill_id!r} is owned by user {owner_id}{f' ({owner})' if owner else ''} and the API key's user "
        "may not write it (BYPASS_ADMIN_ACCESS_CONTROL is off, so an admin is no exception). Fix without "
        "touching the seeder: use the API key of the owning admin, or let the owner share the skill with "
        "write access to the key's user (Workspace > Skills > Access), or delete the skill so the "
        "seeder recreates it under the key's user."
    )


def sharing_denied_message(api, resource_id, live):
    """Explain a refused sharing write (401/403 from an access endpoint)."""
    if api == "skills":
        return skill_denied_message(resource_id, live)
    owner_id = live.get("user_id") or "?"
    return (
        f"sharing of {api[:-1]} {resource_id!r} was refused: it is owned by user {owner_id} and the API key's user "
        "may not write it (BYPASS_ADMIN_ACCESS_CONTROL is off, so an admin is no exception, or the key's user may not "
        "give that audience). Use the API key of the owning admin, or let the owner share it with write access to the "
        "key's user, or delete the resource so the seeder recreates it."
    )


def ensure_grants(res, live, payload, rid):
    """Make the live object carry the grants the file wants; one request, only on a difference."""
    if not live or not grants_missing(live, payload):
        return
    api = res["api"]
    resource = live.get("id", rid)
    try:
        write_grants(api, resource, ensure_public(live.get("access_grants")))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise WriteDenied(sharing_denied_message(api, resource, live)) from e
        raise
    _forget_listing(api)
    print(f"{api} sharing set {rid}", flush=True)


def ensure_active(res, rid):
    """Toggle the resource active if it's currently inactive (create-time only)."""
    cur = fetch_existing(res, rid)
    if cur and not cur.get("is_active", False):
        _send("POST", f"/api/v1/{res['api']}/id/{cur.get('id', rid)}/toggle")
        _forget_listing(res["api"])
        print(f"{res['api']} activated {rid}", flush=True)


def ensure_global(res, rid, existing=None, want=True):
    """Make the plugin's is_global flag equal `want`, if it isn't already."""
    cur = existing if existing is not None else fetch_existing(res, rid)
    if cur and bool(cur.get("is_global", False)) != want:
        _send("POST", f"/api/v1/{res['api']}/id/{cur.get('id', rid)}/toggle/global")
        print(f"{res['api']} set {'global' if want else 'not global'} {rid}", flush=True)


def ensure_valves(res, rid, declared):
    """Overlay the declared valves onto the live ones, writing only on a change."""
    if not declared:
        return
    api = res["api"]
    live = get_json(f"/api/v1/{api}/id/{rid}/valves", ABSENT_CODES.get(api, (404,))) or {}
    merged = {**live, **declared}
    if merged == live:
        return
    _send("POST", f"/api/v1/{api}/id/{rid}/valves/update", merged)
    print(f"{api} valves updated {rid}", flush=True)


def create(res, rid, payload):
    """Create the resource, then activate it if the type supports activation."""
    api = res["api"]
    _send("POST", f"/api/v1/{api}/create", payload)
    _forget_listing(api)
    print(f"{api} created {rid}", flush=True)
    if res["activate"]:
        ensure_active(res, rid)


def live_skill_files(skill_id, summaries, version_id):
    """The live files of a skill as {path, content[, encoding]}, read one by one at `version_id`."""
    files = []
    sid_q = urllib.parse.quote(skill_id, safe="")
    for f in summaries:
        query = urllib.parse.urlencode({"path": f["path"], "version_id": version_id})
        with call("GET", f"/api/v1/skills/id/{sid_q}/files/content?{query}") as r:
            files.append(encode_skill_file(f["path"], r.read()))
    return files


def skill_files_changed(existing, payload):
    """True if the declared skill files differ from the live ones (Open WebUI 0.12 and later keep files per skill).

    Compares paths and sizes first and reads the contents only when those match. False on an Open WebUI without
    skill files (the endpoint is missing), where the seeder keeps syncing SKILL.md as content only.
    """
    declared = payload.get("files")
    skill_id = existing.get("id")
    if not declared or not skill_id or not existing.get("version_id"):
        return False
    listing = get_json(f"/api/v1/skills/id/{urllib.parse.quote(skill_id, safe='')}/files", (404, 405))
    if listing is None:
        return False
    summaries = listing.get("files") or []
    if skill_file_sizes_differ(summaries, declared):
        return True
    return skill_files_differ(live_skill_files(skill_id, summaries, existing["version_id"]), declared)


def update(res, existing, rid, payload, files_changed=False):
    """Update source-owned fields, preserving the element's own settings.

    `files_changed` (skills): send the declared files as well. Open WebUI then needs the live version id
    (`expected_version_id`), so a skill edited in the UI since the read is refused instead of overwritten.
    """
    api = res["api"]
    merged = merge_source(existing, payload)
    if files_changed:
        merged["files"] = payload["files"]
        merged["expected_version_id"] = existing["version_id"]
        merged.pop("content", None)  # SKILL.md in `files` is the content; sending both would set it twice
    update_id = existing.get("id", rid)
    try:
        _send("POST", f"/api/v1/{api}/id/{update_id}/update", merged)
        _forget_listing(api)
    except urllib.error.HTTPError as e:
        if api == "skills" and e.code in (401, 403):
            raise WriteDenied(skill_denied_message(update_id, existing)) from e
        raise
    print(f"{api} updated {rid}", flush=True)


def process(res, path):
    """Sync one source file into Open WebUI: create, update, or skip."""
    rid, payload, fields = load(res, path)
    if missing := missing_env(fields.get("requires_env")):
        print(f"{res['api']} skipped {rid} ({', '.join(missing)} not set)", flush=True)
        return
    existing = fetch_existing(res, rid)
    if existing is None and res["api"] == "skills" and payload.get("name"):
        existing = find_skill_by_name(payload["name"])
    live = existing
    if existing is None:
        create(res, rid, payload)
        live = fetch_existing(res, rid) if res["api"] in SHARED_APIS else None
    elif (files_changed := res["api"] == "skills" and skill_files_changed(existing, payload)) or needs_update(
        existing, payload
    ):
        update(res, existing, rid, payload, files_changed)
    else:
        print(f"{res['api']} unchanged {rid}", flush=True)
    if res["api"] in SHARED_APIS:
        ensure_grants(res, live, payload, rid)
    want_global = declared_global(fields) if res.get("globalize") else None
    if want_global is not None:
        ensure_global(res, rid, existing, want_global)
    if res.get("valves"):
        ensure_valves(res, rid, declared_valves(fields))


def _write_model_grants(mid, payload, live):
    """Write a model's declared grants; a refusal becomes WriteDenied with the explanation."""
    try:
        write_grants("models", mid, payload["access_grants"], payload["name"])
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise WriteDenied(sharing_denied_message("models", mid, live)) from e
        raise
    print(f"models sharing set {mid}", flush=True)


def process_model(cfg):
    """Create or update one model so the live object matches `cfg`."""
    payload = model_payload(cfg)
    mid = payload["id"]
    if missing := missing_env(cfg.get("requires_env")):
        print(f"models skipped {mid} ({', '.join(missing)} not set)", flush=True)
        return
    q = urllib.parse.quote(mid, safe="")
    existing = get_json("/api/v1/models/model?id=" + q)
    if existing is None:
        _send("POST", "/api/v1/models/create", payload)
        print(f"models created {mid}", flush=True)
        live = get_json("/api/v1/models/model?id=" + q) or {}
        if model_grants_differ(live, payload):
            _write_model_grants(mid, payload, live)
        return
    content_changed = model_content_differs(existing, payload)
    if content_changed:
        body = {k: v for k, v in payload.items() if k != "access_grants"}
        _send("POST", "/api/v1/models/model/update?id=" + q, body)
        print(f"models updated {mid}", flush=True)
    grants_changed = model_grants_differ(existing, payload)
    if grants_changed:
        _write_model_grants(mid, payload, existing)
    if not content_changed and not grants_changed:
        print(f"models unchanged {mid}", flush=True)


def seed_models():
    """Sync every files/models/*.json into Open WebUI. Returns 1 on any failure."""
    files = iter_files(CONTENT_ROOT, "models", ".json")
    if not files:
        print("no models to seed", flush=True)
        return 0
    rc = 0
    for f in files:

        def _sync_file(path=f):
            with open(path) as fh:
                doc = json.load(fh)
            for cfg in doc if isinstance(doc, list) else [doc]:
                process_model(cfg)

        rc |= _run_logged("models", os.path.basename(f), _sync_file)
    return rc


def seed_tool_servers():
    """Sync every files/tool-servers/*.json into the admin tool server config. Returns 1 on failure."""
    files = iter_files(CONTENT_ROOT, "tool-servers", ".json")
    if not files:
        print("no tool servers to seed", flush=True)
        return 0
    desired = []
    for f in files:

        def _load_file(path=f):
            with open(path) as fh:
                doc = json.load(fh)
            for cfg in doc if isinstance(doc, list) else [doc]:
                if missing := missing_env(cfg.get("requires_env")):
                    server = (cfg.get("info") or {}).get("id", os.path.basename(path))
                    print(f"tool-servers skipped {server} ({', '.join(missing)} not set)", flush=True)
                    continue
                desired.append(tool_server_payload(cfg))

        if _run_logged("tool-servers", os.path.basename(f), _load_file):
            return 1

    def _sync():
        live = (get_json(TOOL_SERVERS_PATH) or {}).get("TOOL_SERVER_CONNECTIONS") or []
        connections, changed = merge_tool_servers(live, desired)
        if not changed:
            print(f"tool servers unchanged ({len(desired)})", flush=True)
            return
        _send("POST", TOOL_SERVERS_PATH, {"TOOL_SERVER_CONNECTIONS": connections})
        print(f"tool servers synced ({len(desired)} declared, {len(connections)} total)", flush=True)

    return _run_logged("tool-servers", "", _sync)


def _sync_config_file(f: str) -> None:
    ns = config_namespace(os.path.splitext(os.path.basename(f))[0])
    read_path, write_path = config_paths(ns)
    with open(f) as fh:
        want = json.load(fh)
    if not isinstance(want, dict):
        raise ValueError("config file must be a JSON object")
    excluded = CONFIG_WRITE_EXCLUDE.get(ns, frozenset())
    if want.keys() & excluded:
        raise ValueError(
            f"{', '.join(sorted(want.keys() & excluded))} cannot be set with an API key (human admin session required)"
        )
    live = get_json(read_path)
    if live is None:
        raise ValueError("no such config namespace: " + ns)
    merged = deep_merge(live, want)
    if _canon(merged) == _canon(live):
        print("config unchanged", ns, flush=True)
        return
    _send("POST", write_path, {k: v for k, v in merged.items() if k not in excluded})
    print(f"config synced {ns} ({', '.join(sorted(want))})", flush=True)


def seed_configs():
    """Sync every files/configs/*.json into its admin config namespace. Returns 1 on failure."""
    files = iter_files(CONTENT_ROOT, "configs", ".json")
    if not files:
        print("no configs to seed", flush=True)
        return 0
    rc = 0
    for f in files:
        rc |= _run_logged(
            "configs", os.path.basename(f), lambda path=f: _sync_config_file(path), hint_fn=config_error_hint
        )
    return rc


def seed_ui_visibility():
    """Sync ui/visibility.json into the hidden-controls map. Returns 1 on failure."""
    f = os.path.join(CONTENT_ROOT, "ui", "visibility.json")
    if not os.path.isfile(f):
        return 0
    try:
        with open(f) as fh:
            want = json.load(fh)
        if not isinstance(want, dict) or not all(isinstance(v, bool) for v in want.values()):
            raise ValueError("ui/visibility.json must map control ids to true/false")
        live = (get_json(UI_VISIBILITY_READ) or {}).get("ui.visibility") or {}
        merged = {**live, **want}
        if _canon(merged) == _canon(live):
            print("ui visibility unchanged", flush=True)
            return 0
        _send("POST", UI_VISIBILITY_WRITE, {"visibility": merged})
        print(f"ui visibility synced ({sum(not v for v in merged.values())} hidden)", flush=True)
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            print("ui visibility skipped: needs Open WebUI 0.12.4 or later", flush=True)
            return 0
        print("ERROR ui/visibility.json", e.code, e.read().decode(errors="replace"), flush=True)
        return 1
    except (ValueError, OSError) as e:
        print("ERROR ui/visibility.json", e, flush=True)
        return 1
    return 0


def seed_group(groups, name, perms):
    """Create the group `name` or merge `perms` into it; `groups` is the live group list."""
    found = [g for g in groups if g.get("name") == name]
    if len(found) > 1:
        raise ValueError(f"{len(found)} groups have this name; merge or rename them")
    if not found:
        description = f"Group '{name}' created automatically via OAuth."
        _send("POST", "/api/v1/groups/create", {"name": name, "description": description, "permissions": perms})
        print("group created", name, flush=True)
        return
    group = found[0]
    live = group.get("permissions") or {}
    merged = deep_merge(live, perms)
    if _canon(merged) == _canon(live):
        print("group unchanged", name, flush=True)
        return
    body = {"name": name, "description": group.get("description") or "", "permissions": merged}
    _send("POST", f"/api/v1/groups/id/{group['id']}/update", body)
    print("group synced", name, flush=True)


def seed_groups():
    """Merge content/groups/permissions.json (group name -> permissions) into the groups. Returns 1 on failure."""
    f = os.path.join(CONTENT_ROOT, "groups", "permissions.json")
    if not os.path.isfile(f):
        print("no group permissions to seed", flush=True)
        return 0
    want, groups = {}, []

    def _load():
        nonlocal want, groups
        with open(f) as fh:
            want = json.load(fh)
        if not isinstance(want, dict) or not all(isinstance(v, dict) for v in want.values()):
            raise ValueError("file must map group names to permission objects")
        groups = get_json("/api/v1/groups/") or []

    if _run_logged("groups", "", _load):
        return 1
    rc = 0
    for name, perms in sorted(want.items()):
        rc |= _run_logged("groups", name, lambda n=name, p=perms: seed_group(groups, n, p))
    return rc


def seed_resources():
    """Sync the frontmatter-based resources. Returns 1 if any file failed."""
    rc = 0
    for res in RESOURCES:
        files = iter_files(CONTENT_ROOT, res["name"], res["ext"])
        if not files:
            print("no", res["name"], "to seed", flush=True)
            continue
        for f in files:
            rc |= _run_logged(res["name"], os.path.basename(f), lambda r=res, path=f: process(r, path))
    return rc


def _live_id(kind, rid):
    """The id to delete `rid` of `kind` by, or None when it does not exist (prompts: looked up by command)."""
    if kind == "prompts":
        found = find_prompt(rid)
        return found.get("id") if found else None
    if kind == "models":
        found = get_json("/api/v1/models/model?id=" + urllib.parse.quote(rid, safe=""))
    else:
        found = get_json(f"/api/v1/{kind}/id/{urllib.parse.quote(rid, safe='')}", ABSENT_CODES.get(kind, (404,)))
    return (found.get("id") or rid) if found else None


def _remove_one(kind, rid) -> None:
    live_id = _live_id(kind, rid)
    if live_id is None:
        return
    method, route = REMOVE_ENDPOINTS[kind]
    if method == "POST":
        _send(method, route, {"id": live_id})
    else:
        _send(method, route.format(id=urllib.parse.quote(live_id, safe="")))
    _forget_listing(kind)
    print(f"{kind} removed {rid}", flush=True)


def remove_resources():
    """Delete the resources content/removed.json lists, if they exist. Returns 1 on any failure."""
    path = os.path.join(CONTENT_ROOT, REMOVED_FILE)
    if not os.path.isfile(path):
        return 0
    removed, declared = [], {}

    def _load():
        nonlocal removed, declared
        removed = load_removed(path)
        declared = declared_ids(CONTENT_ROOT)

    if _run_logged("removed", "", _load):
        return 1
    rc = 0
    for kind, rid in removed:
        if rid in declared.get(kind, ()):
            print(f"ERROR removed {kind} {rid}: still declared in content/, not deleted", flush=True)
            rc = 1
            continue
        rc |= _run_logged("removed", f"{kind} {rid}", lambda k=kind, i=rid: _remove_one(k, i))
    return rc


def main():
    """Entry point: wait for health, then seed every resource type."""
    if not KEY:
        print("OWUI_API_KEY empty; skipping seeding (set secrets.openwebuiAdminApiKey).", flush=True)
        return 0
    if not wait_health():
        print("ERROR: open-webui not healthy within timeout", flush=True)
        return 1
    global _listings
    _listings = {}
    try:
        rc = 0
        for step in (
            seed_resources,
            seed_models,
            seed_tool_servers,
            seed_configs,
            seed_groups,
            seed_ui_visibility,
            remove_resources,
        ):
            if step():
                rc = 1
    finally:
        _listings = None
    return rc
