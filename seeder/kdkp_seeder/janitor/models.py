"""Model policy for user-created workspace models."""

import urllib.error
from typing import Any

from kdkp_seeder.content import (
    CONTENT_ROOT,
    MODEL_FIELDS,
    seeded_model_ids as _seeded_model_ids,
)
from kdkp_seeder.janitor import config
from kdkp_seeder.janitor.config import _dry
from kdkp_seeder.owui_api import call, get_json

# Open WebUI treats a missing key as enabled (utils/tools.py, utils/middleware.py:
# `.get(name, True)`), so a denied key has to be written as an explicit False.
# Keys as of Open WebUI 0.13.5 (0.13.5 added the builtin category `users`; 0.13.4 added the capability `video_generation` and the builtin categories
# `visualizations` and `video_generation`; 0.13.0 added `tools`; model editor: Fähigkeiten / Eingebaute Werkzeuge).
# A category added by a later release is enabled by default until it is listed here;
# tests/seeder/janitor/test_models.py fails when BUILTIN_TOOL_CATEGORIES and the upstream tool list
# in tests/data/builtin_tools.txt disagree, which is the prompt to extend this block.
ALLOWED_CAPABILITIES = frozenset({
    "vision",  # Bilderkennung
    "status_updates",  # Statusaktualisierungen
    "file_upload",  # Dateiupload
    "usage",  # Nutzung
    "memory",  # Erinnerungen
    "file_context",  # Datei-Kontext
    "code_interpreter",  # Code-Interpreter
    "citations",  # Zitate
    "builtin_tools",  # Eingebaute Werkzeuge
    # Websuche: the switch in the chat input and the web_search feature. Our web_search_rewrite_tool
    # (seeded `web-suche` models) runs on that feature; Open WebUI's own search_web/fetch_url also need
    # the builtin tool category `web_search`, which stays denied below.
    "web_search",
})
# video_generation (0.13.4): generate_video needs get_model_capability('video_generation') (utils/tools.py);
# ENABLE_VIDEO_GENERATION and the permission are off, so this only keeps a later switch-on from reaching user models.
DENIED_CAPABILITIES = frozenset({"image_generation", "terminal", "video_generation"})

# defaultFeatureIds: features switched on in a new chat. web_search for the web-suche models,
# code_interpreter so calculations run in a tool (Feedback #348).
ALLOWED_DEFAULT_FEATURES = frozenset({"web_search", "code_interpreter"})

ALLOWED_BUILTIN_TOOLS = frozenset({
    "time",  # Zeit & Berechnung
    "files",  # Dateien
    "tasks",  # Aufgabenverwaltung
    "subagents",  # Sub-Agents
    "user_input",  # Benutzer fragen
    "knowledge",  # Wissensspeicher
    "code_interpreter",  # Code-Interpreter
    "memory",  # Erinnerungen
    # Skills: view_skill, read_skill_file, grep_skill_files list and load the skills the user can read.
    # update_skill_files needs write access to the skill (tools/builtin.py authorized_skill), create_skill
    # the workspace.skills permission (utils/tools.py), which only knowledge admins have (groups/permissions.json).
    "skills",
})
DENIED_BUILTIN_TOOLS = frozenset({
    "web_search",  # Open WebUI's own search_web/fetch_url; web search goes through web_search_rewrite_tool
    "image_generation",
    "notes",
    "channels",
    "automations",
    "calendar",
    "notifications",
    # create_tool (0.13.0): writes Python tool code the server then runs. Offered only to admins and users
    # with workspace.tools, which users do not have (configs/permissions.json), but the category is enabled
    # by default, so it is denied explicitly in case that permission is ever granted.
    "tools",
    # Decision 2026-11-20 (0.13.4): 0.13.4 added search_users to `chats` (name and email of every user), so the
    # whole category is denied for user-made models: they lose search_chats and view_chat too.
    "chats",
    # search_users (0.13.5 moved it out of `chats` into its own category `users`, utils/tools.py): name and email
    # of every user. Decision 2026-12-04: denied, as `chats` was in 0.13.4.
    "users",
    # render_visualization (0.13.4): renders model-written HTML/JS in the chat (CSP is report-only). Off by
    # default upstream (`is_builtin_tool_enabled('visualizations', False)`), denied explicitly. Decision 2026-11-20.
    "visualizations",
    # generate_video (0.13.4): ENABLE_VIDEO_GENERATION is off; denied explicitly with the capability above.
    "video_generation",
})

# Every builtin tool of Open WebUI 0.13.5 (0.13.5 added send_message under `subagents` and moved search_users to the new category `users`, 0.13.4 added generate_video and render_visualization, 0.13.0 create_tool, 0.12.5 display_file, none removed since 0.12.3) by the model-editor category that switches it
# (utils/tools.py: get_builtin_tools; tools/builtin.py). The category is the unit the
# policy works in, this table is what makes the policy name each tool: the test compares
# it with the upstream list. `view_file` and `view_note` are also offered under `knowledge` when the
# model has attached knowledge with file or note items (utils/tools.py), so `knowledge` allows them
# next to `files` and `notes` (the user's own access to each file or note still applies).
# `display_file` (0.12.5) is offered with the `files` tools and in all three `knowledge` branches
# (utils/tools.py get_builtin_tools), so both categories name it; allowed on purpose (decision 2026-10-29). Which of the
# tools a request really gets also depends on
# global settings and user permissions; those only ever narrow what a category allows.
BUILTIN_TOOL_CATEGORIES: dict[str, tuple[str, ...]] = {
    "time": ("get_current_timestamp", "calculate_timestamp"),
    "user_input": ("ask_user",),
    "files": ("list_chat_files", "query_chat_files", "grep_chat_files", "view_file", "display_file"),
    "knowledge": (
        "kb_exec",  # only with ENABLE_KB_EXEC, which the k8s app sets
        "list_knowledge",
        "list_knowledge_bases",
        "search_knowledge_bases",
        "query_knowledge_bases",
        "search_knowledge_files",
        "grep_knowledge_files",
        "query_knowledge_files",
        "view_knowledge_file",
        "display_file",  # also under files
    ),
    "chats": ("search_chats", "view_chat"),
    "users": ("search_users",),
    # send_message (0.13.5): offered with the category in saved chats; delegate_task and timer need a main agent
    "subagents": ("delegate_task", "timer", "send_message"),
    "memory": (
        "search_memories",
        "list_memory_paths",
        "read_memory_path",
        "list_memories",
        "update_memory",
        "add_memory",
        "replace_memory_content",
        "delete_memory",
    ),
    "web_search": ("search_web", "fetch_url"),
    "image_generation": ("generate_image", "edit_image"),
    "code_interpreter": ("execute_code",),
    "notes": ("search_notes", "view_note", "write_note", "replace_note_content"),
    "channels": ("search_channels", "search_channel_messages", "view_channel_thread", "view_channel_message"),
    "skills": ("view_skill", "read_skill_file", "grep_skill_files", "update_skill_files", "create_skill"),
    "tasks": ("create_tasks", "update_task"),
    "automations": (
        "create_automation",
        "update_automation",
        "list_automations",
        "toggle_automation",
        "delete_automation",
    ),
    "calendar": ("search_calendar_events", "create_calendar_event", "update_calendar_event", "delete_calendar_event"),
    "notifications": ("notify",),
    # utils/tools.py: ENABLE_TOOLS and the category `tools` and workspace.tools (or admin)
    "tools": ("create_tool",),
    # tools/visualizations.py (not in tools/builtin.py): utils/tools.py appends it when the category is on (default off)
    "visualizations": ("render_visualization",),
    "video_generation": ("generate_video",),
}
# Builtin tools no model setting switches. Allowed or not is decided elsewhere.
BUILTIN_TOOLS_OUTSIDE_MODEL_POLICY: dict[str, str] = {
    # Admin setting chat.tool_search.enable (ENABLE_TOOL_SEARCH, off by default); applies to
    # every model alike. seeder/content/configs/chats.json pins it off.
    "search_tools": "forbidden: tool search is switched off in configs/chats.json",
    "call_tool": "forbidden: tool search is switched off in configs/chats.json",
    # Only for a model with meta.voice_avatar gestures (uploaded animation files), in a voice
    # call by a user with chat.call; plays an avatar animation, reads and writes nothing.
    "play_animation": "allowed: avatar animation in voice calls, nothing to restrict",
}


def _deny(settings: dict[str, Any] | None, allowed: frozenset[str], denied: frozenset[str]) -> tuple[dict, list[str]]:
    """Return `settings` with every key outside `allowed` set to False, plus the keys changed."""
    out = dict(settings or {})
    changed = []
    for key in sorted(denied | (out.keys() - allowed)):
        if out.get(key, True) is not False:
            out[key] = False
            changed.append(key)
    return out, changed


def enforce_policy(
    meta: dict[str, Any] | None,
    inherited_default_features: list[str] | None = None,
    inherited_builtin_tools: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Apply the model policy to a model's meta. Pure.

    Returns the new meta and a list of human-readable changes (empty if compliant).

    `inherited_default_features` is `defaultFeatureIds` of the instance-wide
    DEFAULT_MODEL_METADATA. A model without the key inherits it (utils/models.py:
    `elif meta.get(key) is None`), and since 0.12.3 an empty list stored on the model
    is what switches the inherited features off, so with defaults present "none" means
    `[]` and not a missing key. Features outside ALLOWED_DEFAULT_FEATURES are dropped,
    from the model's own list or, for a model without one, from the inherited list.

    `inherited_builtin_tools` is `builtinTools` of the same defaults. Unlike capabilities (merged key
    by key) it is inherited as a whole and only by a model without the key, so writing a dict with
    just the denied keys would turn the defaults' `false` for allowed categories back on. The dict
    is therefore seeded from the defaults before the denials are applied.
    """
    meta = dict(meta or {})
    changes = []

    caps, changed = _deny(meta.get("capabilities"), ALLOWED_CAPABILITIES, DENIED_CAPABILITIES)
    if changed:
        meta["capabilities"] = caps
        changes += [f"capabilities.{k}=false" for k in changed]

    current_tools = meta.get("builtinTools")
    if current_tools is None and inherited_builtin_tools:
        current_tools = dict(inherited_builtin_tools)
    tools, changed = _deny(current_tools, ALLOWED_BUILTIN_TOOLS, DENIED_BUILTIN_TOOLS)
    if changed:
        meta["builtinTools"] = tools
        changes += [f"builtinTools.{k}=false" for k in changed]

    own = meta.get("defaultFeatureIds")
    if own:
        kept = [f for f in own if f in ALLOWED_DEFAULT_FEATURES]
        if kept != own:
            changes.append(f"defaultFeatureIds={own} -> {kept}")
            if kept or inherited_default_features:
                meta["defaultFeatureIds"] = kept
            else:
                # Same as the model editor: an empty list is stored by dropping the key.
                del meta["defaultFeatureIds"]
    elif own is None and inherited_default_features:
        kept = [f for f in inherited_default_features if f in ALLOWED_DEFAULT_FEATURES]
        if kept != list(inherited_default_features):
            changes.append(f"defaultFeatureIds={kept} (instance default {inherited_default_features} narrowed)")
            meta["defaultFeatureIds"] = kept

    return meta, changes


def seeded_model_ids(content_root: str = CONTENT_ROOT) -> set[str]:
    """Ids of the models the seeder declares; those are owned by git, not by this policy."""
    return _seeded_model_ids(content_root)


def enforce_models(_conn=None) -> int:
    """Enforce the policy on every workspace model the seeder does not own. Returns 1 on errors."""
    seeded = seeded_model_ids()
    rc = 0
    checked = 0
    # /api/v1/configs/models answers 200 with DEFAULT_MODEL_METADATA (null when unset).
    defaults = (get_json("/api/v1/configs/models") or {}).get("DEFAULT_MODEL_METADATA") or {}
    inherited = [f for f in defaults.get("defaultFeatureIds") or [] if isinstance(f, str)]
    inherited_tools = defaults.get("builtinTools") if isinstance(defaults.get("builtinTools"), dict) else None
    for model in get_json("/api/v1/models/all") or []:
        mid = model.get("id")
        # Base models (no base_model_id) are the provider connections, configured by admins.
        if not model.get("base_model_id") or mid in seeded:
            continue
        checked += 1
        meta, changes = enforce_policy(model.get("meta"), inherited, inherited_tools)
        if not changes:
            continue
        print(f"model {mid} owner {model.get('user_id')}: {', '.join(changes)}{_dry()}", flush=True)
        if config.DRY_RUN:
            continue
        # No access_grants in the body: the update endpoint then leaves sharing untouched.
        payload = {k: model[k] for k in MODEL_FIELDS if k in model}
        payload["meta"] = meta
        payload.setdefault("params", {})
        # Since 0.12 every effective model update is a history entry; this is its label.
        payload["commit_message"] = "janitor: model policy (" + ", ".join(changes) + ")"
        try:
            call("POST", "/api/v1/models/model/update", payload).close()
        except urllib.error.HTTPError as e:
            print(f"ERROR model {mid}: {e.code} {e.read().decode(errors='replace')}", flush=True)
            rc = 1
    print(f"model policy: {checked} user model(s) checked", flush=True)
    return rc
