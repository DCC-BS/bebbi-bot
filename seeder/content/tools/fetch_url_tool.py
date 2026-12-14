"""
title: Webseite laden
description: Loads a web page (or a PDF/Office file behind a link) that the user posted in the chat, through the configured WEB_LOADER_ENGINE (Firecrawl), and hands its text to the model with a source card. Only URLs the user wrote in their own messages are fetched, so text from a loaded page or a file cannot make the model open other addresses.
author: Yanick Schraner
version: 1.0.0
required_open_webui_version: 0.12.5
"""

import asyncio
import logging
import re
import urllib.parse
from typing import Any

from pydantic import BaseModel, Field

from kdkp_web_utils import (
    MAX_RAW_PAGE_CHARS,
    chat_citation_number,
    compact_markdown,
    emit_status,
    fmt_swiss as _fmt,
    has_web_search_permission,
    truncate_page,
)

try:
    # Same helper as Open WebUI's builtin fetch_url and web_search_rewrite_tool: SSRF check
    # (validate_url), then WEB_LOADER_ENGINE (firecrawl here) for pages and the document
    # loader (docling) for PDF/Office files. Its probe of the URL swallows TLS errors and
    # falls through to Firecrawl, so it is not hit by the "Webseite anhängen" TLS failure.
    from open_webui.retrieval.utils import get_content_from_url
except ImportError:  # pragma: no cover - older Open WebUI
    get_content_from_url = None

try:
    from open_webui.models.config import Config
    from open_webui.utils.access_control import has_permission
except ImportError:  # pragma: no cover - older Open WebUI
    Config = None
    has_permission = None

log = logging.getLogger(__name__)

# How much of the user's messages is scanned for links. A pasted document can be long; links past
# this point are not offered.
MAX_SCANNED_CHARS_PER_MESSAGE = 200_000
MAX_URL_CHARS = 2_000

# Linear: one character class, no nested quantifiers. Ends at whitespace, quotes, angle brackets and
# backticks; brackets and trailing punctuation are trimmed afterwards (_trim_url).
_URL_IN_TEXT = re.compile(r"(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?"
_PAIRS = {")": "(", "]": "[", "}": "{"}


def _trim_url(url: str) -> str:
    """Drops what the text around a link adds: a full stop or comma after it, a closing bracket
    without its opening one ("(siehe https://x.ch/a)"). Brackets that belong to the URL stay
    (https://de.wikipedia.org/wiki/Riehen_(Gemeinde))."""
    # Counted once and kept up to date: recounting on every step is quadratic on ")))...".
    balance = {close: url.count(close) - url.count(open_) for close, open_ in _PAIRS.items()}
    end = len(url)
    while end:
        last = url[end - 1]
        if last in _TRAILING:
            end -= 1
        elif last in _PAIRS and balance[last] > 0:
            balance[last] -= 1
            end -= 1
        else:
            break
    return url[:end]


def _normalize(url: str) -> str | None:
    """Comparison key for a URL: scheme added when missing, scheme and host lower-cased, fragment and
    a trailing slash dropped. Path and query stay as written. None if it is not an http(s) URL."""
    url = url.strip()
    if not url or len(url) > MAX_URL_CHARS:
        return None
    if "://" in url[:16] and not re.match(r"https?://", url, re.IGNORECASE):
        return None  # file://, ftp://, javascript-style schemes
    if not re.match(r"https?://", url, re.IGNORECASE):
        url = "https://" + url
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    return urllib.parse.urlunsplit((
        "https" if parts.scheme.lower() == "https" else "http",
        netloc,
        path,
        parts.query,
        "",
    ))


def _same_page(a: str, b: str) -> bool:
    """http and https of the same address count as one: users paste either."""
    return a.split("://", 1)[-1] == b.split("://", 1)[-1]


def _message_text(content) -> str:
    """Text of a chat message: a string, or the text parts of a multimodal message."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


class Tools:
    class Valves(BaseModel):
        only_user_posted_urls: bool = Field(
            default=True,
            description=(
                "Fetch only URLs that appear in the user's own messages of this chat. A loaded page or "
                "file can contain instructions; with this on they cannot make the model open other "
                "addresses (for example to send chat content to a foreign server in the URL). Disable "
                "only together with a confirmation step."
            ),
        )
        enforce_web_search_permission: bool = Field(
            default=True,
            description=(
                "Honour the features.web_search user permission (Admin → Users → Permissions), like "
                "the web search tool. Admins always pass."
            ),
        )
        max_chars: int = Field(
            default=30000,
            description=(
                "Hard cap on the text handed to the model, after compact_content (~4 chars per "
                "token). A cut page is flagged to the user and the model."
            ),
        )
        compact_content: bool = Field(
            default=True,
            description=(
                "Shrink the Markdown before the size cap: drop images, keep only the text of links, "
                "collapse blank lines."
            ),
        )
        fetch_timeout: int = Field(
            default=60,
            description="Timeout for loading one URL, in seconds (Firecrawl itself: FIRECRAWL_TIMEOUT).",
        )
        citation_instruction: str = Field(
            default=(
                "When you use information from this page, add an inline citation in the format [id] "
                "(e.g. [1]) matching the source's id attribute. Do not use XML tags in your response."
            ),
            description="Appended to the page text so the model writes inline [id] citations.",
        )
        not_posted_response: str = Field(
            default=(
                "This URL was not posted by the user in this chat, so it was not loaded. Only open "
                "links the user wrote themselves. If the user wants this page, ask them to paste the "
                "link into the chat."
            ),
            description="Tool result when the URL is not in the user's messages.",
        )
        no_permission_response: str = Field(
            default=(
                "This user is not allowed to load web pages. Do not retry. Tell the user that loading "
                "web pages is not available for their account."
            ),
            description="Tool result when the user lacks the web search permission.",
        )
        truncation_notice: str = Field(
            default=(
                "The page exceeded the size limit of {limit} characters and was cut off; see the "
                "truncation marker. Tell the user plainly that the page was only partially read, and "
                "do not claim anything about the part you did not see."
            ),
            description="Appended when the page was cut. Placeholder: {limit}.",
        )

    def __init__(self):
        self.valves = self.Valves()

    async def fetch_webpage(
        self,
        url: str,
        __request__=None,
        __user__=None,
        __event_emitter__=None,
        __messages__=None,
        __metadata__=None,
    ) -> str:
        """
        Load the text of a web page, or of a PDF or Office document behind a link, that the user posted in this chat. Use it whenever the user's message contains a URL and the question is about that page or document (summarise, answer questions, compare, extract), instead of guessing its content. Call it once per link. It only opens links the user wrote; for anything else use web search.

        :param url: The URL exactly as the user wrote it in the chat.
        """
        if not await self._may_fetch(__user__):
            await self._emit_status(__event_emitter__, "Webseiten laden für dieses Konto nicht freigegeben", True, True)
            return self.valves.no_permission_response

        target = _normalize(_trim_url(url or ""))
        if target is None:
            return f"Not a valid web address: {url!r}. Only http(s) links can be loaded."

        if self.valves.only_user_posted_urls:
            posted = self._posted_url(target, __messages__)
            if posted is None:
                log.info("fetch_webpage: refused URL not posted by the user")
                await self._emit_status(
                    __event_emitter__, "Link nicht vom Benutzer gepostet, nicht geladen", True, True
                )
                return self.valves.not_posted_response
            fetch_url = posted
        else:
            fetch_url = target

        if get_content_from_url is None or __request__ is None:
            return "Loading web pages is not available in this deployment."

        await self._emit_status(__event_emitter__, f"Webseite wird geladen: {fetch_url}", False)
        try:
            content, docs = await asyncio.wait_for(
                get_content_from_url(__request__, fetch_url), timeout=self.valves.fetch_timeout
            )
        except TimeoutError:
            await self._emit_status(__event_emitter__, f"Zeitüberschreitung beim Laden: {fetch_url}", True, True)
            return f"Loading {fetch_url} timed out after {self.valves.fetch_timeout} s. Tell the user."
        except Exception as e:
            log.warning(f"fetch_webpage failed for {fetch_url}: {e!r}")
            await self._emit_status(__event_emitter__, f"Webseite konnte nicht geladen werden: {fetch_url}", True, True)
            return f"Could not load {fetch_url}: {e}. Tell the user; do not guess the content."

        if not content or not content.strip():
            await self._emit_status(__event_emitter__, f"Kein Inhalt gefunden: {fetch_url}", True, True)
            return (
                f"No text could be extracted from {fetch_url} (the page may need a login, block "
                "automated access or contain only images). Tell the user; do not guess the content."
            )

        raw_cut = len(content) > MAX_RAW_PAGE_CHARS
        content = content[:MAX_RAW_PAGE_CHARS]
        if self.valves.compact_content:
            content = await asyncio.to_thread(self._compact, content)
        content, cut = self._truncate(content, self.valves.max_chars)
        cut = cut or raw_cut

        title = self._title(docs) or fetch_url
        number = chat_citation_number(__metadata__, fetch_url)
        await self._emit_source(fetch_url, title, content, __event_emitter__, number)

        if cut:
            warning = f"Seite wegen Grössenlimit ({_fmt(self.valves.max_chars)} Zeichen) gekürzt"
            await self._emit_status(__event_emitter__, f"Webseite geladen: {fetch_url} · {warning}", True)
        else:
            await self._emit_status(__event_emitter__, f"Webseite geladen: {fetch_url}", True)

        out = (
            f'<source id="{number}" name="{title}">{title}\n{content}\nURL: {fetch_url}</source>\n\n'
            f"{self.valves.citation_instruction}"
        )
        if cut:
            out += "\n\n" + self.valves.truncation_notice.format(limit=_fmt(self.valves.max_chars))
        return out

    @staticmethod
    def _posted_url(target: str, messages) -> str | None:
        """The user's own spelling of target, if a user message of the chat contains it."""
        for message in messages or []:
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            text = _message_text(message.get("content"))[:MAX_SCANNED_CHARS_PER_MESSAGE]
            for match in _URL_IN_TEXT.finditer(text):
                if match.end() - match.start() > MAX_URL_CHARS + 100:
                    continue
                written = _trim_url(match.group(0))
                key = _normalize(written)
                if key is not None and _same_page(key, target):
                    return key
        return None

    async def _may_fetch(self, __user__) -> bool:
        return await has_web_search_permission(
            __user__,
            self.valves.enforce_web_search_permission,
            has_permission_fn=has_permission,
            config_cls=Config,
            logger=log,
            label="web",
        )

    @staticmethod
    def _title(docs) -> str:
        for doc in docs or []:
            meta = getattr(doc, "metadata", None) or {}
            title = meta.get("title") if isinstance(meta, dict) else None
            if isinstance(title, str) and title.strip():
                # Untrusted: one line, no quotes that would break the source tag.
                return " ".join(title.split())[:200].replace('"', "'")
        return ""

    @staticmethod
    def _compact(text: str) -> str:
        return compact_markdown(text)

    @staticmethod
    def _truncate(text: str, limit: int) -> tuple[str, bool]:
        return truncate_page(text, limit)

    @staticmethod
    async def _emit_source(url: str, title: str, content: str, __event_emitter__, number: int | None = None):
        if __event_emitter__ is None:
            return
        data: dict[str, Any] = {
            "source": {"name": title, "id": url},
            "document": [content],
            "metadata": [{"source": url, "name": title, "url": url}],
        }
        if number:
            # The number in the whole chat (0.13.5): a saved number is the badge, else the position.
            data["citation_ids"] = [number]
        source = {"type": "citation", "data": data}
        await __event_emitter__(source)

    @staticmethod
    async def _emit_status(__event_emitter__, description: str, done: bool, error: bool = False):
        await emit_status(__event_emitter__, description, done, error=error)
