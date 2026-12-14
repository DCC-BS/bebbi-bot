"""
title: Web Search Tool (Rewrite)
description: Human-in-the-loop web search for native function calling. Shows the model's search query in an editable dialog; the user can rewrite it before the search runs. Empty input or cancel denies the search and returns a refusal to the model. The tool scrapes the results through the configured WEB_LOADER_ENGINE (Firecrawl), so the model sees full page text instead of search-engine snippets.
author: Yanick Schraner
version: 0.7.0
required_open_webui_version: 0.9.6
"""

import asyncio
import json
import logging
from typing import Any

from open_webui.tools.builtin import search_web as builtin_search_web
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
    # Same helper the builtin fetch_url tool uses (tools/builtin.py: fetch_url).
    # Routes through WEB_LOADER_ENGINE, firecrawl in this deployment, so the
    # loader config in values.yaml applies without extra wiring here.
    from open_webui.retrieval.utils import get_content_from_url
except ImportError:  # pragma: no cover - older Open WebUI
    get_content_from_url = None

try:
    # Open WebUI gates its own builtin search_web/fetch_url on
    # features.web_search (utils/tools.py). Calling builtin_search_web from a
    # custom tool skips that gate, so re-apply it here.
    from open_webui.models.config import Config
    from open_webui.utils.access_control import has_permission
except ImportError:  # pragma: no cover - older Open WebUI
    Config = None
    has_permission = None

log = logging.getLogger(__name__)


class Tools:
    class Valves(BaseModel):
        dialog_title: str = Field(
            default="Websuche prüfen & anpassen",
            description="Title of the input dialog.",
        )
        dialog_message: str = Field(
            default=(
                "Das Sprachmodell möchte eine Websuche durchführen. Prüfe die "
                "Suchanfrage, entferne sensible Informationen oder formuliere "
                "sie um. Leer lassen oder abbrechen, um die Suche zu verbieten."
            ),
            description="Body of the input dialog.",
        )
        denial_tool_response: str = Field(
            default=(
                "The user denied this web search because the query may contain "
                "sensitive data. Do not retry the search. Answer from your own "
                "knowledge and tell the user the search was not performed."
            ),
            description="Tool result returned to the model when the user denies the search.",
        )
        no_permission_tool_response: str = Field(
            default=(
                "This user is not allowed to use web search. Do not retry the "
                "search. Answer from your own knowledge and tell the user that "
                "web search is not available for their account."
            ),
            description="Tool result returned to the model when the user lacks the web search permission.",
        )
        citation_instruction: str = Field(
            default=(
                "When you use information from a source above, add an inline "
                "citation in the format [id] (e.g. [1]) matching the source's "
                "id attribute. Do not use XML tags in your response."
            ),
            description="Instruction appended to the search results so the model writes inline [id] citations.",
        )
        enforce_web_search_permission: bool = Field(
            default=True,
            description=(
                "Honour the features.web_search user permission "
                "(USER_PERMISSIONS_FEATURES_WEB_SEARCH / Admin → Users → "
                "Permissions). Admins always pass. Disable only if this tool "
                "should be reachable regardless of that setting."
            ),
        )
        fetch_page_content: bool = Field(
            default=True,
            description=(
                "Scrape the result pages through WEB_LOADER_ENGINE (Firecrawl) "
                "instead of passing only the search-engine snippets to the "
                "model. Disable to fall back to snippet-only behaviour."
            ),
        )
        fetch_count: int = Field(
            default=3,
            description=("How many of the top results to scrape. Every page costs context, so keep this low."),
        )
        max_chars_per_page: int = Field(
            default=20000,
            description=(
                "Hard cap on the scraped text per page, applied after "
                "compact_content. fetch_count * max_chars_per_page is roughly "
                "the worst-case context spend (~4 chars per token). A cut page "
                "is flagged to the user and the model."
            ),
        )
        compact_content: bool = Field(
            default=True,
            description=(
                "Shrink the scraped Markdown before the size cap: drop images, "
                "keep only the text of links (not their URLs), collapse blank "
                "lines. Navigation-heavy pages lose a large share of their "
                "characters this way, so more of the actual text fits."
            ),
        )
        truncation_toast: bool = Field(
            default=True,
            description=(
                "Show a warning pop-up when a page was cut by the size limit. "
                "The status line on the message and the note to the model "
                "are always there; this only controls the pop-up."
            ),
        )
        truncation_notice: str = Field(
            default=(
                "{count} of the pages above exceeded the size limit of {limit} "
                "characters and were cut off; see the truncation markers. In "
                "your answer, tell the user plainly that these sources were "
                "only partially read because of the size limit, and do not "
                "claim anything about the parts you did not see."
            ),
            description=("Appended to the tool result when at least one page was cut. Placeholders: {count}, {limit}."),
        )
        fetch_timeout: int = Field(
            default=45,
            description="Per-page scrape timeout in seconds. On timeout the snippet is used instead.",
        )
        full_content_citations: bool = Field(
            default=True,
            description=(
                "Put the scraped page text into the citation cards, so the "
                "sources panel shows what the model actually read. Disable to "
                "send only the search-engine snippet. Smaller chat payload, "
                "but the card no longer matches the model's context."
            ),
        )
        max_citation_chars: int = Field(
            default=0,
            description=(
                "Optional extra cap on the text per citation card. 0 = no "
                "extra cap (max_chars_per_page still applies). The chat message "
                "stores the sources, so a higher cap grows what is saved with it."
            ),
        )

    def __init__(self):
        self.valves = self.Valves()

    async def search_web(
        self,
        query: str,
        count: int | None = None,
        __request__=None,
        __user__=None,
        __event_emitter__=None,
        __event_call__=None,
        __metadata__=None,
    ) -> str:
        """
        Search the public web. Use this tool by default for any factual question about people, offices and officeholders (e.g. "Who is the president of ..."), organisations, authorities, laws, numbers, prices, dates, opening hours, addresses or recent events, including short or vague questions. Facts change and training data is outdated, so do not answer such questions from memory, even if you think you know the answer. Do not ask the user to clarify first: search with the most likely reading and state that assumption in the answer. Do not use it for pure writing, translation, summarising or calculation on text or data already in the conversation.

        :param query: A self-contained search query, with place and year where they help, e.g. "Regierungsratspräsident Kanton Basel-Stadt 2026".
        :param count: Maximum number of results to return.
        """
        # Fail closed: no confirmation channel means no search.
        if __event_call__ is None:
            return self.valves.denial_tool_response

        if not await self._may_search(__user__):
            await self._emit_status(
                __event_emitter__,
                "Websuche für dieses Konto nicht freigegeben",
                done=True,
                error=True,
            )
            return self.valves.no_permission_tool_response

        response = await __event_call__({
            "type": "input",
            "data": {
                "title": self.valves.dialog_title,
                "message": self.valves.dialog_message,
                "placeholder": "Suchanfrage…",
                "value": query,
            },
        })
        # The frontend may return the raw value or {"value": ...}.
        if isinstance(response, dict):
            response = response.get("value")
        original_query = query
        query = (response or "").strip()

        if not query:
            await self._emit_status(
                __event_emitter__,
                "Websuche vom Benutzer abgelehnt (Schutz sensibler Daten)",
                done=True,
                error=True,
            )
            return self.valves.denial_tool_response

        await self._emit_status(__event_emitter__, f"Websuche wird ausgeführt: {query}", done=False)

        try:
            # The human's wording wins verbatim.
            results = await builtin_search_web(
                query=query,
                count=count,
                __request__=__request__,
                __user__=__user__,
            )
        except Exception as e:
            log.exception("Web search failed")
            await self._emit_status(__event_emitter__, "Websuche fehlgeschlagen", done=True, error=True)
            return f"Web search failed: {e}"

        note = ""
        if query != original_query:
            # Let the model know the human's wording won, so it frames the
            # results against the executed query, not its original one.
            note = (
                f'Note: the user rewrote the search query to "{query}" '
                f"(possibly to remove sensitive data). Results below are for "
                f"the rewritten query.\n\n"
            )

        # The formatted result is no longer the verbatim JSON list, so the
        # middleware skips its automatic source handling (that extraction needs
        # exactly that JSON): no sources on the message, and no RAG template
        # teaching the model to cite. We replicate both here, emitting the
        # sources as a citation event and handing the model <source id> tags
        # plus the [id] citation instruction.
        parsed = self._parse_results(results)
        if not parsed:
            # Unparseable result (e.g. {"error": ...}), so pass it through as-is.
            await self._emit_status(__event_emitter__, f"Websuche abgeschlossen: {query}", done=True)
            return note + results

        # builtin_search_web returns title/link/snippet only and never touches
        # WEB_LOADER_ENGINE (tools/builtin.py: search_web). Scrape the pages
        # ourselves so the model gets the article instead of a two-line snippet.
        await self._fetch_contents(parsed, __request__, __event_emitter__)

        numbers = self._source_numbers(parsed, __metadata__)
        await self._emit_sources(parsed, __event_emitter__, numbers)

        truncated = [r for r in parsed if r.get("truncated")]
        if truncated:
            limit = _fmt(self.valves.max_chars_per_page)
            warning = (
                f"{len(truncated)} von {len(parsed)} Quellen wegen Grössenlimit "
                f"({limit} Zeichen) gekürzt – die Antwort basiert nur auf einem "
                f"Teil dieser Seiten"
            )
            # The status line stays on the message; the toast makes sure the
            # user notices it while the answer streams.
            await self._emit_status(
                __event_emitter__,
                f"Websuche abgeschlossen: {query} · {warning}",
                done=True,
            )
            if self.valves.truncation_toast:
                await self._emit_notification(__event_emitter__, warning + ".")
        else:
            await self._emit_status(__event_emitter__, f"Websuche abgeschlossen: {query}", done=True)
        return note + self._format_results_for_model(parsed, numbers)

    async def _may_search(self, __user__) -> bool:
        return await has_web_search_permission(
            __user__,
            self.valves.enforce_web_search_permission,
            has_permission_fn=has_permission,
            config_cls=Config,
            logger=log,
            label="web search",
        )

    async def _fetch_contents(self, parsed: list, __request__, __event_emitter__):
        """Scrapes the top results through get_content_from_url, the same
        helper the builtin fetch_url tool uses, so the deployment's
        WEB_LOADER_ENGINE (firecrawl) does the extraction. A failure is
        non-fatal and the result keeps its snippet."""
        if not self.valves.fetch_page_content:
            return
        fetch_page = get_content_from_url
        if fetch_page is None:
            log.warning("get_content_from_url unavailable; falling back to snippets only")
            return
        if __request__ is None:
            log.warning("No request context; falling back to snippets only")
            return

        targets = [r for r in parsed[: max(0, self.valves.fetch_count)] if r.get("link")]
        if not targets:
            return

        await self._emit_status(
            __event_emitter__,
            f"Inhalte werden geladen ({len(targets)} Seiten)…",
            done=False,
        )

        async def fetch_one(result: dict):
            url = result["link"]
            try:
                content, _ = await asyncio.wait_for(
                    fetch_page(__request__, url),
                    timeout=self.valves.fetch_timeout,
                )
            except TimeoutError:
                log.warning(f"Timeout fetching {url}")
                return
            except Exception as e:
                log.warning(f"Failed to fetch {url}: {e}")
                return
            if not content:
                return
            raw_cut = len(content) > MAX_RAW_PAGE_CHARS
            content = content[:MAX_RAW_PAGE_CHARS]
            if self.valves.compact_content:
                content = await asyncio.to_thread(self._compact, content)
            content, cut = self._truncate(content, self.valves.max_chars_per_page)
            result["content"] = content
            result["truncated"] = cut or raw_cut

        await asyncio.gather(*(fetch_one(r) for r in targets))

    @staticmethod
    def _compact(text: str) -> str:
        return compact_markdown(text)

    @staticmethod
    def _truncate(text: str, limit: int) -> tuple[str, bool]:
        return truncate_page(text, limit)

    @staticmethod
    async def _emit_notification(__event_emitter__, content: str):
        if __event_emitter__ is None:
            return
        await __event_emitter__({"type": "notification", "data": {"type": "warning", "content": content}})

    @staticmethod
    async def _emit_status(__event_emitter__, description: str, done: bool, error: bool = False):
        await emit_status(__event_emitter__, description, done, error=error)

    @staticmethod
    def _parse_results(results: str) -> list:
        try:
            parsed = json.loads(results)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(parsed, list):
            # builtin_search_web returns {"error": ...} on failure.
            return []
        return [r for r in parsed if isinstance(r, dict)]

    @staticmethod
    def _body(result: dict) -> str:
        """The text a result contributes: scraped page when the loader
        succeeded, search-engine snippet otherwise."""
        return result.get("content") or result.get("snippet", "")

    def _citation_body(self, result: dict) -> str:
        """The text shown in the source card. Same body the model gets, so the
        sources panel reflects what the answer was based on. With the snippet
        alone, the card looked like nothing had been scraped."""
        if not self.valves.full_content_citations:
            return result.get("snippet", "")
        body, _ = self._truncate(self._body(result), self.valves.max_citation_chars)
        return body

    async def _emit_sources(self, parsed: list, __event_emitter__, numbers: list | None = None):
        """Replicates the middleware's search_web citation extraction
        (get_citation_source_from_tool_result) for results the middleware can
        no longer parse itself. These sources are stored on the chat message,
        so the documents here are what the UI renders in the sources panel. `citation_ids` is the number of each
        document in the whole chat (0.13.5: a saved number is the badge, else the position in the message)."""
        if __event_emitter__ is None:
            return
        source: dict[str, Any] = {
            "type": "citation",
            "data": {
                "source": {"name": "search_web", "id": "search_web"},
                "document": [f"{r.get('title', '')}\n{self._citation_body(r)}" for r in parsed],
                "metadata": [
                    {
                        "source": r.get("link", ""),
                        "name": r.get("title", ""),
                        "url": r.get("link", ""),
                    }
                    for r in parsed
                ],
            },
        }
        if numbers:
            source["data"]["citation_ids"] = list(numbers)
        await __event_emitter__(source)

    @staticmethod
    def _source_numbers(parsed: list, __metadata__) -> list:
        """The number of each result in the whole chat (0.13.5 numbers sources over all turns: `citation_ids`, the
        chat's next free number for a page not seen before)."""
        metadata = __metadata__ if __metadata__ is not None else {}  # no chat: number this call's results from 1
        return [chat_citation_number(metadata, result.get("link", "")) for result in parsed]

    def _format_results_for_model(self, parsed: list, numbers: list | None = None) -> str:
        """Formats results as <source id="N"> tags (mirroring the RAG
        template's context format) so the model can write inline [id]
        citations. N is the number the UI shows for that result
        (_source_numbers); without numbers, 1-based in order."""
        blocks = []
        numbers = numbers or list(range(1, len(parsed) + 1))
        for i, r in zip(numbers, parsed, strict=False):
            title = r.get("title", "")
            blocks.append(
                f'<source id="{i}" name="{title}">{title}\n{self._body(r)}\nURL: {r.get("link", "")}</source>'
            )
        out = "\n".join(blocks) + "\n\n" + self.valves.citation_instruction
        cut = sum(1 for r in parsed if r.get("truncated"))
        if cut:
            out += "\n\n" + self.valves.truncation_notice.format(count=cut, limit=_fmt(self.valves.max_chars_per_page))
        return out
