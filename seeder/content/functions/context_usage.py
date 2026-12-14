"""
title: Kontextverbrauch
author: Yanick Schraner
version: 0.2.1
description: Zeigt zu jeder Antwort den Token-Verbrauch und die Auslastung des Kontextfensters.
required_open_webui_version: 0.11.0
global: true
valves: {"context_sizes": {"Gemma/Gemma-4-31B": 256000, "Qwen/Qwen3.5-4B": 32768}}
"""

# Emits the usage line as a `status` event. Notes, each one load-bearing:
#   * Persisted: get_event_emitter (socket/main.py) stores status events on the
#     message as statusHistory, so the line survives a reload.
#   * Never reaches the model: load_messages_from_db (utils/middleware.py) keeps
#     only id/role/content/output/files/contextSummary/usage.
#   * `description` renders as plain text (StatusItem.svelte), so no markdown.
#   * `done: True` is required, or the row shimmers forever as if still running.
#   * StatusHistory.svelte collapses to the *last* entry, and this runs in the
#     outlet, so on web-suche the usage line hides the search steps behind the
#     expander.
#   * Needs `meta.capabilities.usage: true` on the model: Chat.svelte only sends
#     stream_options.include_usage for those, and without it vLLM reports no
#     usage at all and this filter stays silent. Every content/models/ entry sets it.

from pydantic import BaseModel, Field

from kdkp_web_utils import BACKGROUND_TASKS


def _fmt(n: int) -> str:
    """1234 -> '1.2k', 256000 -> '256k', 512 -> '512'."""
    if n < 1000:
        return str(n)
    return f"{n / 1000:.1f}".removesuffix(".0") + "k"


class Filter:
    class Valves(BaseModel):
        context_sizes: dict[str, int] = Field(
            default_factory=dict,
            description=(
                "Context window in tokens per base model id, matching the vLLM "
                "deployment's --max-model-len. Seeder-owned: edit the `valves:` "
                "frontmatter line, as the next sync overwrites changes made here. "
                "A model missing here shows token counts without the percentage."
            ),
        )
        priority: int = Field(
            default=0,
            description="Filter execution order. Lower runs first.",
        )

    def __init__(self) -> None:
        self.valves = self.Valves()

    def _context_size(self, model: dict | None) -> int | None:
        """Context window for the request's model, or None if not configured.

        Workspace models carry their own id, so resolve through base_model_id to
        reach the vLLM model the sizes are keyed on.
        """
        if not isinstance(model, dict):
            return None
        model_id = (model.get("info") or {}).get("base_model_id") or model.get("id")
        size = self.valves.context_sizes.get(model_id)
        return size if isinstance(size, int) and size > 0 else None

    def _line(self, usage: dict, model: dict | None) -> str:
        # normalize_usage (utils/response.py) maps vLLM's prompt_tokens/
        # completion_tokens onto this triple on every saved usage.
        total = int(usage.get("total_tokens") or 0)
        size = self._context_size(model)
        parts = [
            f"Kontext {_fmt(total)} / {_fmt(size)} ({total / size * 100:.0f}%)" if size else f"Kontext {_fmt(total)}"
        ]
        parts.append(f"Eingabe {_fmt(int(usage.get('input_tokens') or 0))}")
        parts.append(f"Ausgabe {_fmt(int(usage.get('output_tokens') or 0))}")
        return " · ".join(parts)

    async def outlet(
        self,
        body: dict,
        __event_emitter__=None,
        __metadata__: dict | None = None,
        __model__: dict | None = None,
    ) -> dict:
        if not __event_emitter__:
            return body
        if (__metadata__ or {}).get("task") in BACKGROUND_TASKS:
            return body

        message = next(
            (m for m in reversed(body.get("messages") or []) if m.get("role") == "assistant"),
            None,
        )
        usage = (message or {}).get("usage")
        if not isinstance(usage, dict) or not usage:
            return body
        # 0.12.5 saves {"incomplete": True} when a reply is cut off before the
        # provider reported usage; there is nothing to show.
        if not any(usage.get(k) is not None for k in ("total_tokens", "input_tokens", "output_tokens")):
            return body

        await __event_emitter__({
            "type": "status",
            "data": {"description": self._line(usage, __model__), "done": True},
        })
        return body
