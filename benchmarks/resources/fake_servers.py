"""Stand-ins for docling-serve and Microsoft Graph, run as their own process so the code under test is measured alone.

    python -m benchmarks.resources.fake_servers docling <pages> <md_kb> <json_kb> ok|hang
    python -m benchmarks.resources.fake_servers graph <groups> <pages> <latency_ms> <user_groups>

Prints "PORT <n>" once it listens, then serves until killed.
"""

import asyncio
import json
import sys

from aiohttp import web


def docling(pages: int, md_kb: int, json_kb: int, mode: str) -> web.Application:
    per_page = max(1, md_kb * 1000 // max(pages, 1))
    page_md = ("Seite mit Text und einer Tabelle. " * (per_page // 34 + 1))[:per_page]
    markdown = "\f".join(page_md for _ in range(pages))
    body = json.dumps({
        "status": "success",
        "document": {
            "md_content": markdown,
            "json_content": {
                "texts": [
                    {
                        "content_layer": "body",
                        "prov": [{"page_no": p + 1}],
                        "text": "x" * (json_kb * 1000 // max(pages, 1)),
                    }
                    for p in range(pages)
                ]
            },
        },
        "errors": [],
    }).encode()

    async def submit(request: web.Request) -> web.Response:
        await request.read()
        return web.json_response({"task_id": "t1", "task_status": "pending"})

    async def poll(_request: web.Request) -> web.Response:
        return web.json_response({"task_status": "started" if mode == "hang" else "success"})

    async def result(_request: web.Request) -> web.Response:
        return web.Response(body=body, content_type="application/json")

    app = web.Application(client_max_size=1024**3)
    app.router.add_post("/v1/convert/file/async", submit)
    app.router.add_get("/v1/status/poll/{id}", poll)
    app.router.add_get("/v1/result/{id}", result)
    return app


def graph(groups: int, pages: int, latency_ms: int, user_groups: int) -> web.Application:
    ids = [f"g{i}" for i in range(groups)]
    per_page = max(1, -(-groups // pages))

    async def delay() -> None:
        if latency_ms:
            await asyncio.sleep(latency_ms / 1000)

    async def principals(_request: web.Request) -> web.Response:
        await delay()
        return web.json_response({"value": [{"id": "sp1", "appId": "app-id"}]})

    async def assigned(request: web.Request) -> web.Response:
        await delay()
        page = int(request.query.get("page", "0"))
        chunk = ids[page * per_page : (page + 1) * per_page]
        body = {
            "value": [
                {"principalType": "Group", "principalId": g, "principalDisplayName": f"Gruppe {g}"} for g in chunk
            ]
        }
        if (page + 1) * per_page < groups:
            body["@odata.nextLink"] = f"{request.url.scheme}://{request.host}{request.path}?page={page + 1}"
        return web.json_response(body)

    async def check(request: web.Request) -> web.Response:
        await delay()
        asked = (await request.json())["ids"]
        mine = [g for g in asked if int(g[1:]) < user_groups]
        return web.json_response({"value": mine})

    app = web.Application()
    app.router.add_get("/servicePrincipals", principals)
    app.router.add_get("/servicePrincipals/{sp}/appRoleAssignedTo", assigned)
    app.router.add_post("/me/checkMemberObjects", check)
    return app


async def main() -> None:
    kind, args = sys.argv[1], sys.argv[2:]
    app = (
        docling(int(args[0]), int(args[1]), int(args[2]), args[3])
        if kind == "docling"
        else graph(*(int(a) for a in args))
    )
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    print(f"PORT {port}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
