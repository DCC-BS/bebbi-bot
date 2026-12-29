"""Pure diffing, merging, payload normalization, and endpoint mapping for ``kdkp_seeder.seeding``.

Standard library only, no network I/O.
"""

import base64
import json
import os
import re
import urllib.parse

from kdkp_seeder.content import ENV_PLACEHOLDER, MODEL_FIELDS, ensure_public, grant_set

# GET /api/v1/functions/id/<id> answers a missing function with 401, not 404.
ABSENT_CODES = {"functions": (404, 401)}

# Open WebUI's ToolServerConnection requires these keys.
TOOL_SERVERS_PATH = "/api/v1/configs/tool_servers"
TOOL_SERVER_DEFAULTS = {"type": "openapi", "path": "", "auth_type": "none", "key": ""}

NULL_SIGNIFICANT = frozenset({"capabilities", "builtinTools"})

# Not every admin config namespace sits under /api/v1/configs/<ns> with the same
# path for read and write. Anything listed here uses its own (GET, POST) pair.
CONFIG_ENDPOINTS = {
    "tasks": ("/api/v1/tasks/config", "/api/v1/tasks/config/update"),
    "chats": ("/api/v1/chats/config", "/api/v1/chats/config"),
    "permissions": ("/api/v1/users/default/permissions", "/api/v1/users/default/permissions"),
    "admin": ("/api/v1/auths/admin/config", "/api/v1/auths/admin/config"),
    "audio": ("/api/v1/audio/config", "/api/v1/audio/config/update"),
    "retrieval": ("/api/v1/retrieval/config", "/api/v1/retrieval/config/update"),
    "embedding": ("/api/v1/retrieval/embedding", "/api/v1/retrieval/embedding/update"),
}

# Keys returned on GET that must stay out of POST (human admin session required since 0.12).
CONFIG_WRITE_EXCLUDE = {
    "admin": frozenset({"ENABLE_MFA", "MFA_ALLOW_OAUTH_BYPASS", "MFA_ALLOW_TRUSTED_HEADER_BYPASS"}),
}

SLIM_HINT = (
    "The slim image has no local embedding or reranking model, and the seeder writes the live value back "
    "(it cannot supply one). Set RAG_EMBEDDING_ENGINE (openai, ollama or azure_openai; with RAG_OPENAI_API_BASE_URL "
    "and RAG_OPENAI_API_KEY) in the Open WebUI deployment, and RAG_RERANKING_ENGINE=external or an empty "
    "RAG_RERANKING_MODEL, then sync again. Seen with 0.12.4-slim when RAG_EMBEDDING_ENGINE is unset."
)

UI_VISIBILITY_READ = "/api/v1/configs/namespace/ui"
UI_VISIBILITY_WRITE = "/api/v1/configs/interface/visibility"

REMOVED_FILE = "removed.json"
REMOVE_ENDPOINTS = {
    "functions": ("DELETE", "/api/v1/functions/id/{id}/delete"),
    "tools": ("DELETE", "/api/v1/tools/id/{id}/delete"),
    "skills": ("DELETE", "/api/v1/skills/id/{id}/delete"),
    "prompts": ("DELETE", "/api/v1/prompts/id/{id}/delete"),
    "models": ("POST", "/api/v1/models/model/delete"),
}


def get_desc(obj):
    """Read a resource's description regardless of where the type stores it."""
    if obj.get("description") is not None:
        return obj["description"]
    meta = obj.get("meta")
    if isinstance(meta, dict):
        return meta.get("description")
    return None


def needs_update(existing, payload):
    """True if the source's content, name, or description differs from live."""
    if (existing.get("content") or "") != (payload.get("content") or ""):
        return True
    if payload.get("name") and existing.get("name") != payload["name"]:
        return True
    new_desc = get_desc(payload)
    return new_desc is not None and get_desc(existing) != new_desc


def skill_file_key(file):
    """(path, bytes) of a skill file, base64 decoded: the same file compares equal however it was encoded."""
    data = file.get("content") or ""
    raw = base64.b64decode(data) if file.get("encoding") == "base64" else data.encode("utf-8")
    return file["path"], raw


def skill_files_differ(live, declared):
    """True if the live skill files (list of {path, content[, encoding]}) are not exactly the declared ones."""
    return sorted(map(skill_file_key, live)) != sorted(map(skill_file_key, declared))


def skill_file_sizes_differ(summaries, declared):
    """True if the live file list ({path, size} from GET /files) already shows a change: paths or sizes."""
    live = sorted((f["path"], f.get("size")) for f in summaries)
    want = sorted((path, len(raw)) for path, raw in map(skill_file_key, declared))
    return live != want


def grants_missing(existing, payload):
    """True if the public read grant (or any grant the file declares) is not on the live object."""
    return bool(
        payload.get("access_grants") is not None
        and "access_grants" in existing
        and not grant_set(payload["access_grants"]) <= grant_set(existing["access_grants"])
    )


def grants_endpoint(api, resource):
    """Path of the dedicated sharing endpoint (same in 0.12.3 and 0.12.4). Pure."""
    if api == "models":
        return "/api/v1/models/model/access/update"
    return f"/api/v1/{api}/id/{urllib.parse.quote(str(resource), safe='')}/access/update"


def merge_source(existing, payload):
    """Overlay source-owned fields onto the live object, return the merged dict."""
    merged = dict(existing)
    merged["content"] = payload["content"]
    # Grants are not written by a save any more (0.12.4): see ensure_grants.
    merged.pop("access_grants", None)
    if payload.get("name"):
        merged["name"] = payload["name"]
    new_desc = get_desc(payload)
    if new_desc is not None:
        if "description" in payload:  # skills: top-level
            merged["description"] = new_desc
        else:  # functions/tools: under meta
            meta = dict(merged.get("meta") or {})
            meta["description"] = new_desc  # keep meta.manifest etc. intact
            merged["meta"] = meta
    return merged


def _canon(obj):
    """Order-independent JSON string for deep-equality of meta/params."""
    return json.dumps(obj, sort_keys=True)


def _strip_nulls(obj):
    """Drop dict keys whose value is None, at every level. Pure."""
    if isinstance(obj, dict):
        return {k: v if k in NULL_SIGNIFICANT else _strip_nulls(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_nulls(v) for v in obj]
    return obj


def model_payload(cfg):
    """Reduce an exported model object to the ModelForm body Open WebUI accepts."""
    mid, name = cfg.get("id"), cfg.get("name")
    if not mid or not name:
        raise ValueError("model config needs 'id' and 'name'")
    payload = {k: cfg[k] for k in MODEL_FIELDS if k in cfg}
    payload.setdefault("meta", {})
    payload.setdefault("params", {})
    payload.setdefault("is_active", True)
    payload["access_grants"] = ensure_public(cfg.get("access_grants"))
    # Always off, whatever the file says: the notify (webhook) tool is not offered anywhere.
    payload["meta"] = {
        **payload["meta"],
        "builtinTools": {**payload["meta"].get("builtinTools", {}), "notifications": False},
    }
    return payload


def model_content_differs(existing, payload):
    """True if the live model's name, base, state, meta or params differ from the desired config."""
    for k in ("base_model_id", "name", "is_active"):
        if existing.get(k) != payload.get(k):
            return True
    for k in ("meta", "params"):
        if _canon(_strip_nulls(existing.get(k) or {})) != _canon(_strip_nulls(payload.get(k) or {})):
            return True
    return False


def model_grants_differ(existing, payload):
    """True if the live grants differ from the declared ones."""
    return bool(
        "access_grants" in existing
        and grant_set(existing.get("access_grants")) != grant_set(payload.get("access_grants"))
    )


def model_needs_update(existing, payload):
    """True if the live model differs from the desired config in content or sharing."""
    return model_content_differs(existing, payload) or model_grants_differ(existing, payload)


def tool_server_payload(cfg):
    """Normalize one declared tool server into a full connection object."""
    if not cfg.get("url"):
        raise ValueError("tool server config needs 'url'")
    if not (cfg.get("info") or {}).get("id"):
        raise ValueError("tool server config needs 'info.id'")
    payload = dict(cfg)
    payload.pop("requires_env", None)
    for k, v in TOOL_SERVER_DEFAULTS.items():
        payload.setdefault(k, v)
    # Secrets stay out of git: "${NAME}" as `key` or as a header value comes from the seeder Job's environment
    # (an unset one leaves the key empty and drops the header; `requires_env` skips the whole server instead).
    # The same goes for `url`, for servers whose address differs per stage (our own apps).
    payload["url"] = _from_env(payload["url"])
    if not payload["url"]:
        raise ValueError(f"tool server {payload['info']['id']}: the environment variable of 'url' is not set")
    payload["key"] = _from_env(payload["key"]) or ""
    if isinstance(payload.get("headers"), dict):
        headers = {k: _from_env(v) for k, v in payload["headers"].items()}
        payload["headers"] = {k: v for k, v in headers.items() if v is not None}
    conf = dict(payload.get("config") or {})
    conf.setdefault("enable", True)
    payload["config"] = conf
    return payload


def _from_env(value):
    """`value`, or the environment variable it names when it is exactly "${NAME}" (None when that is unset)."""
    m = ENV_PLACEHOLDER.match(value) if isinstance(value, str) else None
    if m is None:
        return value
    return os.environ.get(m.group(1)) or None


def server_key(conn):
    """Identity of a connection: info.id, falling back to type|url|path."""
    key = ((conn.get("info") or {}).get("id") or "").strip()
    return key or "|".join([conn.get("type") or "openapi", conn.get("url") or "", conn.get("path") or ""])


def deep_merge(existing, want):
    """Overlay `want` onto `existing`, recursing into nested dicts. Pure / no I/O."""
    out = dict(existing)
    for k, v in want.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def merge_server(existing, want):
    """Overlay a declared connection onto the live one, keeping server-added keys."""
    return deep_merge(existing, want)


def merge_tool_servers(existing, desired):
    """Return (connection_list, changed) for the declared servers."""
    out = [dict(c) for c in existing]
    index = {server_key(c): i for i, c in enumerate(out)}
    changed = False
    for want in desired:
        key = server_key(want)
        if key in index:
            merged = merge_server(out[index[key]], want)
            if _canon(merged) != _canon(out[index[key]]):
                out[index[key]] = merged
                changed = True
        else:
            index[key] = len(out)
            out.append(want)
            changed = True
    return out, changed


def config_namespace(stem):
    """Map a files/configs/<stem>.json filename onto its /api/v1/configs path."""
    return re.sub(r"[^a-z0-9_]", "_", stem.lower().replace("-", "_"))


def config_paths(ns):
    """Return the (read, write) endpoint pair for a config namespace. Pure."""
    if ns in CONFIG_ENDPOINTS:
        return CONFIG_ENDPOINTS[ns]
    path = "/api/v1/configs/" + ns
    return path, path


def config_error_hint(body):
    """Extra line for a refused config write that the slim image causes (empty string otherwise). Pure."""
    return SLIM_HINT if "Slim requires" in body else ""


def load_removed(path):
    """Parse removed.json into [(type, id)]. Raises ValueError on a malformed file."""
    with open(path) as fh:
        doc = json.load(fh)
    if not isinstance(doc, list):
        raise ValueError("removed.json must be a list of {type, id} objects")  # noqa: TRY004
    out = []
    for entry in doc:
        kind = entry.get("type") if isinstance(entry, dict) else None
        rid = entry.get("id") if isinstance(entry, dict) else None
        if kind not in REMOVE_ENDPOINTS or not isinstance(rid, str) or not rid:
            raise ValueError(f"bad entry {entry!r}: type must be one of {', '.join(REMOVE_ENDPOINTS)}, id a string")
        out.append((kind, rid))
    return out
