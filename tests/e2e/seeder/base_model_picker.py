"""End-to-end check that knowledge admins can pick hidden base models, in a real browser.

Open WebUI 0.12.4 allows it through the group permission workspace.models_hidden, which
seeder/content/groups/permissions.json grants.

Knowledge admins (members of the group the seeder creates, no global admin) must see the hidden base model
"Gemma 4 (Base)" when they create or edit a model; nobody but a global admin may see it in the chat dropdown.

    docker build -t kdkp-owui:e2e .                                  # the Dockerfile builds our image
    export OWUI_IMAGE=kdkp-owui:e2e
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml up -d db minio llm
    uv run python tests/e2e/seeder/e2e.py bucket
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml up -d owui
    uv run --group e2e playwright install chromium                               # once
    uv run --group e2e python tests/e2e/seeder/base_model_picker.py
    docker compose -p owui-seeder -f tests/e2e/seeder/compose.yml down -v

With the stock image (no OWUI_IMAGE) the editor checks fail, which is the bug.
"""

import re
import sys

from e2e import BASE, SEEDER, add_user, admin_token, api_key, check, finish, req, run
from playwright.sync_api import Page, sync_playwright

HIDDEN = "Gemma 4 (Base)"
HIDDEN_ID = "Gemma/Gemma-4-31B"
CURATED = "Bebbi Bot"
GROUP = "AP_PD-StatA_OpenWebUi-KnowledgeAdmin"  # created by the seeder, not by this test


def setup():
    admin = admin_token()
    out = run("seed.py", {"OWUI_API_KEY": api_key(admin), "CONTENT_ROOT": str(SEEDER / "content")})[1]
    check("ERROR" not in out, "seeded the real content (hidden base models, curated models)")
    again = run("seed.py", {"OWUI_API_KEY": api_key(admin), "CONTENT_ROOT": str(SEEDER / "content")})[1]
    check("group unchanged" in again and "group synced" not in again, "second seed run leaves the group alone")
    group = next(g for g in req("GET", "/api/v1/groups/", token=admin) if g["name"] == GROUP)
    check(
        group["permissions"]["workspace"]["models"] is True
        and group["permissions"]["workspace"]["models_hidden"] is True,
        "the seeder created the knowledge admin group with its rights",
    )
    knowledge_admin, _ = add_user(admin, "wissen")
    add_user(admin, "plain")
    req("POST", f"/api/v1/groups/id/{group['id']}/users/add", {"user_ids": [knowledge_admin]}, token=admin)


def login(page: Page, name: str):
    page.goto(BASE + "/auth")
    page.fill("input#email", f"{name}@test.local")
    page.fill("input[type=password]", f"testpass-{name}")
    page.click("button[type=submit]")
    page.wait_for_url(BASE + "/")
    ok = page.get_by_role("button", name=re.compile("Let.s Go"))
    if ok.count():
        ok.click()


def base_model_options(page: Page, current: str = "Select a base model") -> list[str]:
    """Entries of the model editor's Base Model dropdown."""
    page.click(f"text={current}")
    page.wait_for_selector("input[placeholder='Search a model']")
    page.wait_for_timeout(500)
    return page.locator("[role=option]").all_inner_texts()


def main():
    setup()
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # Acceptance 1: knowledge admin sees the hidden base model when creating and editing.
        page = browser.new_page()
        login(page, "wissen")
        page.goto(BASE + "/workspace/models/create")
        page.wait_for_selector("text=Select a base model")
        opts = base_model_options(page)
        check(
            any(HIDDEN in o for o in opts),
            f"knowledge admin: hidden base model listed when creating a model ({opts!r})",
        )
        if any(HIDDEN in o for o in opts):
            page.locator("[role=option]", has_text=HIDDEN).click()
            page.fill("input[placeholder='Model Name']", "E2E Wissensmodell")
            page.click("text=Save & Create")
            page.wait_for_url(re.compile(r"/workspace/models$"))
        mine = [
            m
            for m in req("GET", "/api/v1/models/list?page=1", token=_token("wissen"))["items"]
            if m["name"] == "E2E Wissensmodell"
        ]
        check(
            bool(mine) and mine[0]["base_model_id"] == HIDDEN_ID,
            "knowledge admin: custom model saved on the hidden base model",
        )
        if not mine:
            # Stock image: no model could be created through the UI; save one through the API to test the editor.
            created = req(
                "POST",
                "/api/v1/models/create",
                {
                    "id": "e2e-wissensmodell",
                    "name": "E2E Wissensmodell",
                    "base_model_id": HIDDEN_ID,
                    "meta": {},
                    "params": {},
                },
                token=_token("wissen"),
            )
            mine = [created]
        page.goto(f"{BASE}/workspace/models/edit?id={mine[0]['id']}")
        page.wait_for_selector("text=" + HIDDEN)
        opts = base_model_options(page, HIDDEN)
        check(any(HIDDEN in o for o in opts), f"knowledge admin: hidden base model listed when editing ({opts!r})")
        page.close()

        # Acceptance 2: regular users (and knowledge admins) do not see it in the chat dropdown.
        for who in ("plain", "wissen"):
            page = browser.new_page()
            login(page, who)
            page.wait_for_selector("#model-selector-model-button")
            page.click("#model-selector-model-button")
            page.wait_for_selector("[role=option]")
            text = page.locator("body").inner_text()
            check(CURATED in text and HIDDEN not in text, f"{who}: chat dropdown lists {CURATED}, hides {HIDDEN}")
            page.close()
        browser.close()
    return finish()


def _token(name):
    return req("POST", "/api/v1/auths/signin", {"email": f"{name}@test.local", "password": f"testpass-{name}"})["token"]


if __name__ == "__main__":
    sys.exit(main())
