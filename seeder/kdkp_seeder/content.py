"""Shared CONTENT_ROOT scanner, frontmatter parser, and resource-id builders for seeder and janitor.

Standard library only.
"""

import base64
import glob
import json
import os
import re
from typing import Any

CONTENT_ROOT = os.environ.get("CONTENT_ROOT", "/content")

# mode: how to read the source file.
#   python   -> *.py, frontmatter in a """...""" docstring, content = whole file
#   markdown -> *.md, '---' YAML frontmatter, content = body after frontmatter
# activate: type supports an /id/{id}/toggle endpoint we use to ensure active.
# globalize: type has an is_global flag (`global: true` / `global: false`).
# valves: type stores admin settings (`valves: {...}` frontmatter line).
# ext: only files with this extension are seeded.
RESOURCES: list[dict[str, Any]] = [
    {
        "name": "functions",
        "mode": "python",
        "ext": ".py",
        "api": "functions",
        "activate": True,
        "globalize": True,
        "valves": True,
    },
    {"name": "tools", "mode": "python", "ext": ".py", "api": "tools", "activate": False, "valves": True},
    {"name": "skills", "mode": "markdown", "ext": ".md", "api": "skills", "activate": True},
    {"name": "prompts", "mode": "markdown", "ext": ".md", "api": "prompts", "activate": True},
]

# Word separator used in generated ids, per type. Open WebUI rejects function and
# tool ids that aren't valid Python identifiers, so those two keep '_'.
ID_SEP = {"functions": "_", "tools": "_", "skills": "-", "prompts": "-"}

PUBLIC_READ_GRANT = {"principal_type": "user", "principal_id": "*", "permission": "read"}
GRANT_FIELDS = ("principal_type", "principal_id", "permission")
SHARED_APIS = {"tools", "skills", "prompts", "models"}
MODEL_FIELDS = ("id", "base_model_id", "name", "meta", "params", "is_active")

# A valve value that is exactly "${NAME}" comes from the seeder Job's environment.
ENV_PLACEHOLDER = re.compile(r"^\$\{([A-Z_][A-Z0-9_]*)\}$")


def clean_grants(grants):
    """Strip server-owned fields from a grant list, keeping GRANT_FIELDS only."""
    return [{k: g[k] for k in GRANT_FIELDS if k in g} for g in (grants or []) if g]


def grant_set(grants):
    """Normalize access_grants to a comparable set of (type, principal, permission)."""
    return frozenset((g.get("principal_type"), g.get("principal_id"), g.get("permission")) for g in (grants or []) if g)


def ensure_public(grants):
    """Return `grants`, cleaned, with the public read grant guaranteed present."""
    out = clean_grants(grants)
    if PUBLIC_READ_GRANT not in out:
        out.append(dict(PUBLIC_READ_GRANT))
    return out


def parse(src, mode):
    """Split a source file into (frontmatter_fields, content)."""
    if mode == "python":
        m = re.search(r'^\s*("""|\'\'\')(.*?)(\1)', src, re.S)
        block, content = (m.group(2) if m else ""), src
    else:
        m = re.match(r"^\s*---\s*\n(.*?)\n---\s*\n?(.*)$", src, re.S)
        block, content = (m.group(1), m.group(2)) if m else ("", src)
    fields = {}
    for line in block.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            fields[k.strip().lower()] = v.strip()
    return fields, content


def sid(stem, sep="-"):
    """Slugify a filename stem into a safe resource id."""
    s = re.sub(rf"[^a-z0-9{re.escape(sep)}]", sep, stem.lower())
    if sep == "_" and (not s or s[0].isdigit()):
        s = "_" + s
    return s


def declared_shared(fields):
    """False when the source file says `shared: false` (or `no`, `0`), else True. Pure."""
    return fields.get("shared", "").strip().lower() not in ("false", "no", "0")


def declared_global(fields):
    """The source file's `global:` declaration: True, False, or None when absent. Pure."""
    value = fields.get("global", "").strip().lower()
    if value in ("true", "yes", "1"):
        return True
    if value in ("false", "no", "0"):
        return False
    return None


def declared_valves(fields):
    """Parse the `valves: {...}` frontmatter line into a dict."""
    raw = fields.get("valves")
    if raw is None or not raw.strip():
        return None
    valves = json.loads(raw)
    if not isinstance(valves, dict):
        raise ValueError(f"valves frontmatter must be a JSON object, got {type(valves).__name__}")  # noqa: TRY004
    out = {}
    for key, value in valves.items():
        m = ENV_PLACEHOLDER.match(value) if isinstance(value, str) else None
        if m is None:
            out[key] = value
        elif os.environ.get(m.group(1)):
            out[key] = os.environ[m.group(1)]
    return out


def missing_env(names):
    """Return the names of `requires_env` (comma-separated string or list) that are unset or empty."""
    if isinstance(names, str):
        names = names.split(",")
    return [n.strip() for n in names or [] if n.strip() and not os.environ.get(n.strip())]


def build(api, stem, fields, content):
    """Build the (resource_id, payload) for one resource of type `api`."""
    name = fields.get("name") or fields.get("title") or stem
    desc = fields.get("description", "")
    sep = ID_SEP.get(api, "-")
    if api == "prompts":
        rid = fields.get("command") or ("/" + sid(stem, sep))
        payload = {"command": rid, "name": name, "content": content}
    else:
        rid = sid(stem, sep)
        if api == "skills":
            payload = {"id": rid, "name": name, "description": desc, "content": content, "meta": {}}
        else:
            payload = {"id": rid, "name": name, "content": content, "meta": {"description": desc, "manifest": {}}}
    if api in SHARED_APIS:
        payload["access_grants"] = ensure_public(None) if declared_shared(fields) else []
    return rid, payload


def skill_files(skill_path, content):
    """The files of a skill: SKILL.md (the body of `<id>.md`) plus every file under the folder `<id>/` next to it.

    Paths are relative to that folder, with '/' as separator, sorted. UTF-8 text is sent as is, anything else
    base64-encoded, as Open WebUI's own import does. A skill without a folder has only SKILL.md.
    """
    files = [{"path": "SKILL.md", "content": content}]
    folder = os.path.splitext(skill_path)[0]
    if not os.path.isdir(folder):
        return files
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            if rel == "SKILL.md":
                raise ValueError(f"{folder}/SKILL.md: the skill text belongs in {os.path.basename(skill_path)}")
            with open(full, "rb") as fh:
                files.append(encode_skill_file(rel, fh.read()))
    return sorted(files, key=lambda f: f["path"])


def encode_skill_file(path, data):
    """{path, content} for UTF-8 text, {path, content, encoding: base64} otherwise (Open WebUI's encode_file)."""
    try:
        text = data.decode("utf-8")
        if "\x00" not in text:
            return {"path": path, "content": text}
    except UnicodeDecodeError:
        pass
    return {"path": path, "content": base64.b64encode(data).decode("ascii"), "encoding": "base64"}


def load(res, path):
    """Read, parse, and build one file into (resource_id, payload, fields)."""
    stem = os.path.splitext(os.path.basename(path))[0]
    with open(path) as fh:
        src = fh.read()
    fields, content = parse(src, res["mode"])
    rid, payload = build(res["api"], stem, fields, content)
    if res["api"] == "skills":
        payload["files"] = skill_files(path, content)
    return rid, payload, fields


def iter_files(content_root: str, subdir: str, ext: str = ".json") -> list[str]:
    """Sorted paths of regular files with `ext` under `<content_root>/<subdir>`."""
    directory = os.path.join(content_root, subdir)
    return sorted(f for f in glob.glob(os.path.join(directory, "*" + ext)) if os.path.isfile(f))


def seeded_model_ids(content_root: str = CONTENT_ROOT) -> set[str]:
    """Ids of the models declared under `<content_root>/models/*.json`."""
    ids: set[str] = set()
    for path in iter_files(content_root, "models", ".json"):
        with open(path) as fh:
            doc = json.load(fh)
        ids.update(m["id"] for m in (doc if isinstance(doc, list) else [doc]) if isinstance(m, dict) and m.get("id"))
    return ids


def declared_ids(content_root: str = CONTENT_ROOT) -> dict[str, set[str]]:
    """{type: ids} of everything content/ declares, as the seeder writes them (prompts: commands)."""
    ids: dict[str, set[str]] = {}
    for res in RESOURCES:
        for path in iter_files(content_root, res["name"], res["ext"]):
            ids.setdefault(res["name"], set()).add(load(res, path)[0])
    models = seeded_model_ids(content_root)
    if models:
        ids["models"] = models
    return ids
