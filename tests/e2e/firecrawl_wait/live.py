"""Open WebUI's own Firecrawl loader against a running Firecrawl, for a page that fills in its text after the load
event (docs/image.md, "Pages that fill in their text late").

Run by hand inside an Open WebUI image of the pinned version, with the hooks of the working tree and the stack of
compose.yml next to this file:

    docker compose -f tests/e2e/firecrawl_wait/compose.yml up -d
    docker run --rm --network firecrawl-wait_default --entrypoint python3 -w /app/backend \
        -e PYTHONPATH=/hooks:/app/backend -e WEBUI_SECRET_KEY=local -e NO_PROXY=api \
        [-e DCC_ENABLE_FIRECRAWL_WAIT=False] [-e DCC_FIRECRAWL_WAIT_FOR_MS=3000] \
        -v "$PWD/image/site-packages:/hooks:ro" -v "$PWD/tests/e2e/firecrawl_wait/live.py:/tmp/live.py:ro" \
        ghcr.io/open-webui/open-webui:v0.13.5-slim /tmp/live.py [url ...]

(The plain upstream image logs a failed pyodide_prompt hook: its prompt file comes from our image build.)

Prints per page the characters loaded, the time and the ``waitFor`` of every scrape request, then asserts: with the
hook on, the law page arrives with two requests (the second with the wait) and the ordinary page with one; with the
hook off, the law page is requested three times and stays empty. FIRECRAWL_URL moves the API off http://api:3002.
"""

import asyncio
import os
import sys
import time

from open_webui.retrieval.web import firecrawl
from open_webui.retrieval.web.utils import SafeFireCrawlLoader

from dcc_hooks import switch

LATE = "https://www.gesetzessammlung.bs.ch/app/de/texts_of_law/772.110"
ORDINARY = "https://www.bs.ch/"
hook_on = switch("DCC_ENABLE_FIRECRAWL_WAIT", True)

real = getattr(firecrawl.requests, "_real", firecrawl.requests)
send, waits = real.request, []


def counting(method, url, **kwargs):
    waits.append((kwargs.get("json") or {}).get("waitFor"))
    return send(method, url, **kwargs)


real.request = counting


async def load(url: str) -> tuple[int, list]:
    waits.clear()
    loader = SafeFireCrawlLoader(
        [url], api_url=os.environ.get("FIRECRAWL_URL", "http://api:3002"), api_key="local", timeout=45
    )
    started = time.monotonic()
    docs = [doc async for doc in loader.alazy_load()]
    chars = len(docs[0].page_content) if docs else 0
    title = docs[0].metadata.get("title") if docs else None
    print(
        f"{url}: {chars} characters in {time.monotonic() - started:.1f} s, waitFor of the requests {waits}, {title!r}"
    )
    return chars, list(waits)


async def main() -> None:
    for url in sys.argv[1:]:
        await load(url)
    chars, sent = await load(LATE)
    if hook_on:
        assert chars > 10_000, "the law page has its text"
        assert len(sent) == 2 and sent[0] is None and sent[1], "one plain scrape, one with the wait"
    else:
        assert chars == 0 and sent == [None, None, None], "upstream alone: three identical scrapes, no text"
    chars, sent = await load(ORDINARY)
    assert chars > 1000 and sent == [None], "an ordinary page is one scrape without a wait"
    print("ok")


asyncio.run(main())
