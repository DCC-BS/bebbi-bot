"""
title: Bilder pro Anfrage begrenzen
author: Yanick Schraner
version: 0.1.0
description: Sendet höchstens so viele Bilder an das Modell, wie es pro Anfrage annimmt; ältere Bilder aus dem Verlauf werden ausgelassen und die Nutzerin oder der Nutzer sieht das.
required_open_webui_version: 0.11.2
global: true
"""

# vLLM serves Gemma 4 with --limit-mm-per-prompt {"image": 4} (kdkp-kis-k8s-config apps/vllm-gemma4) and answers a
# request with more images with a 400. Open WebUI rebuilds the whole history for every turn (utils/middleware.py,
# process_chat_payload) and sends every earlier image again, so a chat breaks after a few screenshots with the raw
# English "At most 4 image(s) may be provided in one prompt" (23 times on 2026-11-18). Raising the limit costs KV cache
# on the GPU, so the limit stays and this filter keeps the request under it:
#   * The newest `max_images` images go to the model. Older ones become a short text note in their place, so the model
#     knows an image was there. The chat keeps every image: only the request changes.
#   * The user sees a status line under the answer ("2 ältere Bilder ... nicht mitgesendet") and, the first time per
#     answer, a toast.
#   * A new message that alone has more images than allowed is refused with a German message in the chat's error box
#     (the exception text, main.py process_chat), before the request reaches vLLM. Dropping some of the images the user
#     just sent would answer a different question than the one asked.
#
# Load-bearing details:
#   * `request`, not `inlet`: it runs right before every call to the model (first call, resume, every step of a tool
#     loop), after Open WebUI has added the history's images and the tool results' images. inlet runs once, before.
#   * Highest priority, so it runs after every filter that could add content.
#   * Counts `image_url` parts (user messages, flattened tool images) and `input_image` parts (tool messages,
#     utils/misc.py process_messages_with_output). Text-only content is left untouched.
#   * Sub-agent requests (metadata "internal") are trimmed the same way, without events: nobody watches them.
#   * One pass over the messages, no I/O, no regex: linear in the size of the request.

from collections import OrderedDict

from pydantic import BaseModel, Field

IMAGE_TYPES = {"image_url": "text", "input_image": "input_text"}
# Open WebUI's own text for the images of tool results (utils/misc.py, flatten_tool_images); never refused.
TOOL_IMAGES_TEXT = "Here are the images from the tool results above."
# Status events already sent, per assistant message: the tool loop calls the filter again for every step.
SEEN_MAX = 2048


class TooManyImagesError(Exception):
    """Its text is what the user reads in the chat's error box."""


def _is_image(part) -> bool:
    return isinstance(part, dict) and part.get("type") in IMAGE_TYPES


def _images(message) -> int:
    content = message.get("content") if isinstance(message, dict) else None
    return sum(1 for part in content if _is_image(part)) if isinstance(content, list) else 0


def _is_tool_images(message: dict) -> bool:
    content = message.get("content")
    return isinstance(content, list) and any(
        isinstance(p, dict) and p.get("type") == "text" and str(p.get("text") or "").startswith(TOOL_IMAGES_TEXT)
        for p in content
    )


def latest_user_images(messages: list) -> int:
    """Images in the message the user just sent: the last message, if it is the user's own (not tool images)."""
    if not messages:
        return 0
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "user" or _is_tool_images(last):
        return 0
    return _images(last)


def trim(messages: list, keep: int, note: str) -> int:
    """Replace all but the newest `keep` images with `note`, in place. Returns how many were replaced."""
    total = sum(_images(m) for m in messages)
    drop = total - keep
    if drop <= 0:
        return 0
    dropped = 0
    for message in messages:
        if dropped >= drop:
            break
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        new_content = []
        for part in content:
            if dropped < drop and _is_image(part):
                text_type = IMAGE_TYPES[part["type"]]
                new_content.append({"type": text_type, "text": note})
                dropped += 1
            else:
                new_content.append(part)
        message["content"] = new_content
    return dropped


class Filter:
    class Valves(BaseModel):
        max_images: int = Field(
            default=4,
            description="Höchstens so viele Bilder pro Anfrage, wie vLLM annimmt (--limit-mm-per-prompt image).",
        )
        priority: int = Field(
            default=1000,
            description="Filter execution order. Lower runs first; this one must run last.",
        )

    def __init__(self) -> None:
        self.valves = self.Valves()
        self._seen: OrderedDict[str, int] = OrderedDict()

    def _first_time(self, message_id: str | None, dropped: int) -> bool:
        """True when this answer has not yet been told about this many (or more) left-out images."""
        if not message_id:
            return True
        if self._seen.get(message_id, 0) >= dropped:
            return False
        self._seen[message_id] = dropped
        self._seen.move_to_end(message_id)
        while len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)
        return True

    async def request(self, body: dict, __event_emitter__=None, __metadata__: dict | None = None) -> dict:
        keep = self.valves.max_images
        messages = body.get("messages")
        if not isinstance(keep, int) or keep < 1 or not isinstance(messages, list):
            return body
        metadata = __metadata__ or {}
        internal = bool(metadata.get("internal"))

        own = latest_user_images(messages)
        if own > keep and not internal:
            raise TooManyImagesError(
                f"Diese Nachricht enthält {own} Bilder, das Modell verarbeitet höchstens {keep} pro Anfrage. "
                f"Bitte die Nachricht bearbeiten und höchstens {keep} Bilder anhängen, oder die Bilder auf "
                "mehrere Nachrichten verteilen."
            )

        note = f"[Bild aus dem früheren Verlauf nicht mitgesendet: höchstens {keep} Bilder pro Anfrage]"
        dropped = trim(messages, keep, note)
        if not dropped or internal or not __event_emitter__:
            return body
        if not self._first_time(metadata.get("message_id"), dropped):
            return body

        older, was = ("1 älteres Bild", "wurde") if dropped == 1 else (f"{dropped} ältere Bilder", "wurden")
        await __event_emitter__({
            "type": "status",
            "data": {
                "description": f"{older} aus dem Verlauf nicht mitgesendet (höchstens {keep} pro Anfrage)",
                "done": True,
            },
        })
        await __event_emitter__({
            "type": "notification",
            "data": {
                "type": "info",
                "content": (
                    f"Das Modell sieht höchstens {keep} Bilder pro Anfrage. {older} aus dem Verlauf "
                    f"{was} für diese Antwort weggelassen. Für Fragen zu einem älteren Bild dieses erneut anhängen "
                    "oder einen neuen Chat beginnen."
                ),
            },
        })
        return body
