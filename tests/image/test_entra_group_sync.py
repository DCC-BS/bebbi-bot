"""Tests for Entra ID transitive group sync client and OAuth hook."""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from entra_group_sync import (
    EntraGroupSyncClient,
    GraphIncomplete,
    entra_client,
    install_entra_group_sync_hook,
)


class MockAiohttpResponse:
    """Mock aiohttp response with async context manager support."""

    def __init__(self, status=200, json_data=None, text_data=""):
        self.status = status
        self._json_data = json_data or {}
        self._text_data = text_data

    async def json(self):
        return self._json_data

    async def text(self):
        return self._text_data

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None


class TestEntraGroupSyncClient(unittest.IsolatedAsyncioTestCase):
    """Tests for EntraGroupSyncClient."""

    async def test_get_service_principal_id_success(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()

        sp_response = MockAiohttpResponse(
            status=200,
            json_data={"value": [{"id": "sp-uuid-12345", "appId": "client-abc"}]},
        )
        mock_session.get.return_value = sp_response

        sp_id = await client.get_service_principal_id(mock_session, "fake_token", "client-abc")
        self.assertEqual(sp_id, "sp-uuid-12345")
        self.assertEqual(client._sp_id_cache, "sp-uuid-12345")

        # Second call returns cached value without making HTTP requests.
        mock_session.get.reset_mock()
        cached_sp_id = await client.get_service_principal_id(mock_session, "fake_token", "client-abc")
        self.assertEqual(cached_sp_id, "sp-uuid-12345")
        mock_session.get.assert_not_called()

    async def test_get_service_principal_id_not_found(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()
        mock_session.get.return_value = MockAiohttpResponse(status=200, json_data={"value": []})

        sp_id = await client.get_service_principal_id(mock_session, "fake_token", "non-existent-app")
        self.assertIsNone(sp_id)

    async def test_get_enterprise_app_groups_discovery_and_caching(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0", cache_ttl_seconds=300)
        mock_session = MagicMock()

        sp_resp = MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-999"}]})
        assign_resp = MockAiohttpResponse(
            status=200,
            json_data={
                "value": [
                    {"principalType": "Group", "principalId": "grp-1", "principalDisplayName": "Dept Finance"},
                    {"principalType": "Group", "principalId": "grp-2", "principalDisplayName": "KIW Team"},
                    {"principalType": "User", "principalId": "usr-1", "principalDisplayName": "Single User"},
                ]
            },
        )

        mock_session.get.side_effect = [sp_resp, assign_resp]

        groups = await client.get_enterprise_app_groups(mock_session, "fake_token", "client-abc")
        self.assertEqual(groups, {"grp-1": "Dept Finance", "grp-2": "KIW Team"})

        # Second call returns cached groups without making HTTP requests.
        mock_session.get.reset_mock()
        cached_groups = await client.get_enterprise_app_groups(mock_session, "fake_token", "client-abc")
        self.assertEqual(cached_groups, {"grp-1": "Dept Finance", "grp-2": "KIW Team"})
        mock_session.get.assert_not_called()

    async def test_group_names_are_stripped_and_blank_ones_dropped(self):
        """Open WebUI 0.13.4 (GroupForm.validate_name) strips names and rejects blank ones."""
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()
        sp_resp = MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-999"}]})
        assign_resp = MockAiohttpResponse(
            status=200,
            json_data={
                "value": [
                    {"principalType": "Group", "principalId": "g-1", "principalDisplayName": " KIW Team "},
                    {"principalType": "Group", "principalId": "g-2", "principalDisplayName": "   "},
                    {"principalType": "Group", "principalId": "g-3", "principalDisplayName": None},
                ]
            },
        )
        mock_session.get.side_effect = [sp_resp, assign_resp]
        groups = await client.get_enterprise_app_groups(mock_session, "fake_token", "client-abc")
        self.assertEqual(groups, {"g-1": "KIW Team"})

    async def test_get_enterprise_app_groups_pagination(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()

        sp_resp = MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-999"}]})
        page1_resp = MockAiohttpResponse(
            status=200,
            json_data={
                "value": [{"principalType": "Group", "principalId": "g-1", "principalDisplayName": "Group 1"}],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/servicePrincipals/sp-999/appRoleAssignedTo?skip=1",
            },
        )
        page2_resp = MockAiohttpResponse(
            status=200,
            json_data={
                "value": [{"principalType": "Group", "principalId": "g-2", "principalDisplayName": "Group 2"}],
            },
        )

        mock_session.get.side_effect = [sp_resp, page1_resp, page2_resp]

        groups = await client.get_enterprise_app_groups(mock_session, "fake_token", "client-abc")
        self.assertEqual(groups, {"g-1": "Group 1", "g-2": "Group 2"})

    async def test_a_failed_page_is_not_a_shorter_group_list(self):
        """Review A7: a partial list made Open WebUI remove the user from every group missing from it."""
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0", cache_ttl_seconds=300)
        mock_session = MagicMock()
        sp_resp = MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-999"}]})
        page1 = MockAiohttpResponse(
            status=200,
            json_data={
                "value": [{"principalType": "Group", "principalId": "g-1", "principalDisplayName": "Group 1"}],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/next",
            },
        )
        mock_session.get.side_effect = [sp_resp, page1, MockAiohttpResponse(status=503, text_data="busy")]
        with self.assertRaises(GraphIncomplete):
            await client.get_enterprise_app_groups(mock_session, "fake_token", "client-abc")
        self.assertEqual(client._app_groups_cache, {})  # nothing partial is cached

    async def test_concurrent_logins_share_one_refresh(self):
        """Review A14: logins with an expired cache waited one after another behind a lock held across Graph calls."""
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0", cache_ttl_seconds=300)
        mock_session = MagicMock()
        release = asyncio.Event()

        class SlowResponse(MockAiohttpResponse):
            async def json(self):
                await release.wait()
                return await super().json()

        assign = {"value": [{"principalType": "Group", "principalId": "g-1", "principalDisplayName": "Group 1"}]}
        mock_session.get.side_effect = [
            MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-999"}]}),
            SlowResponse(status=200, json_data=assign),
        ]
        logins = [
            asyncio.create_task(client.get_enterprise_app_groups(mock_session, "token", "client-abc")) for _ in range(5)
        ]
        await asyncio.sleep(0.01)
        logins[0].cancel()  # the login that started the refresh times out: the others still get its result
        release.set()
        results = await asyncio.gather(*logins, return_exceptions=True)
        self.assertIsInstance(results[0], asyncio.CancelledError)
        self.assertEqual(results[1:], [{"g-1": "Group 1"}] * 4)
        self.assertEqual(mock_session.get.call_count, 2)  # one service principal lookup, one page

    async def test_a_failed_shared_refresh_fails_every_waiting_login(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0", cache_ttl_seconds=300)
        mock_session = MagicMock()
        mock_session.get.side_effect = [MockAiohttpResponse(status=503, text_data="busy")]
        results = await asyncio.gather(
            *(client.get_enterprise_app_groups(mock_session, "token", "client-abc") for _ in range(3)),
            return_exceptions=True,
        )
        self.assertTrue(all(isinstance(r, GraphIncomplete) for r in results))
        self.assertEqual(mock_session.get.call_count, 1)

    async def test_a_failed_membership_check_is_not_a_shorter_list(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()
        mock_session.post.side_effect = [
            MockAiohttpResponse(status=200, json_data={"value": ["grp-2"]}),
            MockAiohttpResponse(status=429, text_data="throttled"),
        ]
        with self.assertRaises(GraphIncomplete):
            await client.check_user_transitive_memberships(mock_session, "t", [f"grp-{i}" for i in range(25)])

    async def test_check_user_transitive_memberships_chunking(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        mock_session = MagicMock()

        # Batch 25 group IDs into two chunks (20 and 5).
        all_ids = [f"grp-{i}" for i in range(25)]

        resp_chunk1 = MockAiohttpResponse(status=200, json_data={"value": ["grp-2", "grp-15"]})
        resp_chunk2 = MockAiohttpResponse(status=200, json_data={"value": ["grp-22"]})

        mock_session.post.side_effect = [resp_chunk1, resp_chunk2]

        matched = await client.check_user_transitive_memberships(mock_session, "fake_token", all_ids)
        self.assertEqual(matched, ["grp-2", "grp-15", "grp-22"])
        self.assertEqual(mock_session.post.call_count, 2)

    async def test_resolve_user_assigned_groups_end_to_end(self):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0", cache_ttl_seconds=300)

        with patch("aiohttp.ClientSession") as mock_session_cls:
            mock_session = MagicMock()
            mock_session_cls.return_value.__aenter__.return_value = mock_session

            sp_resp = MockAiohttpResponse(status=200, json_data={"value": [{"id": "sp-111"}]})
            assign_resp = MockAiohttpResponse(
                status=200,
                json_data={
                    "value": [
                        {"principalType": "Group", "principalId": "gid-a", "principalDisplayName": "Engineering"},
                        {"principalType": "Group", "principalId": "gid-b", "principalDisplayName": "Marketing"},
                    ]
                },
            )
            mock_session.get.side_effect = [sp_resp, assign_resp]

            check_resp = MockAiohttpResponse(status=200, json_data={"value": ["gid-a"]})
            mock_session.post.return_value = check_resp

            resolved = await client.resolve_user_assigned_groups("fake_token", "client-123")
            self.assertEqual(resolved, ["Engineering"])


class TestUserOrg(unittest.IsolatedAsyncioTestCase):
    """The org unit read for the governance manager."""

    async def _org(self, response):
        client = EntraGroupSyncClient(graph_base_url="https://graph.microsoft.com/v1.0")
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)
        session.get.return_value = response
        with patch("entra_group_sync.aiohttp.ClientSession", return_value=session):
            return await client.get_user_org("tok"), session

    async def test_reads_org_unit_and_name(self):
        org, session = await self._org(
            MockAiohttpResponse(
                json_data={
                    "id": "0f6e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b",
                    "companyName": "Präsidialdepartement",
                    "department": "Statistisches Amt",
                    "givenName": "Anna",
                    "surname": "Muster",
                }
            )
        )

        self.assertEqual(
            org,
            {
                "company": "Präsidialdepartement",
                "department": "Statistisches Amt",
                "given_name": "Anna",
                "surname": "Muster",
                "entra_id": "0f6e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b",
            },
        )
        url = session.get.call_args[0][0]
        self.assertTrue(url.endswith("/me?$select=id,companyName,department,givenName,surname"))

    async def test_missing_attributes_are_empty_strings(self):
        org, _ = await self._org(MockAiohttpResponse(json_data={"companyName": None}))

        self.assertEqual(org, {"company": "", "department": "", "given_name": "", "surname": "", "entra_id": ""})

    async def test_an_http_error_gives_none(self):
        org, _ = await self._org(MockAiohttpResponse(status=403))

        self.assertIsNone(org)

    async def test_an_answer_that_is_not_an_object_gives_none(self):
        org, _ = await self._org(MockAiohttpResponse(json_data=["unexpected"]))

        self.assertIsNone(org)


class MockOAuthClient:
    """Mock OAuth provider client."""

    async def authorize_access_token(self, request=None, **kwargs):
        return {
            "access_token": "valid_token_xyz",
            "userinfo": {"sub": "user_123", "email": "alice@bs.ch"},
        }


class TestEntraGroupSyncHook(unittest.IsolatedAsyncioTestCase):
    """Tests for OAuthManager hook."""

    async def test_hook_enriches_userinfo_groups(self):
        with patch.dict(
            "os.environ",
            {
                "DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC": "True",
                "MICROSOFT_CLIENT_ID": "client-123",
            },
        ):
            client_inst = MockOAuthClient()

            class MockOAuthManager:
                def get_client(self, provider):
                    if provider == "microsoft":
                        return client_inst
                    return None

            with (
                patch.object(entra_client, "resolve_user_assigned_groups", new_callable=AsyncMock) as mock_resolve,
                patch.object(entra_client, "get_user_org", new_callable=AsyncMock) as mock_org,
            ):
                mock_resolve.return_value = ["Dept AI", "Team Alpha"]
                mock_org.return_value = {"company": "Präsidialdepartement", "department": "Statistisches Amt\\DCC"}

                install_entra_group_sync_hook(target_class=MockOAuthManager)

                manager = MockOAuthManager()
                client = manager.get_client("microsoft")
                token = await client.authorize_access_token(None)

                self.assertIn("userinfo", token)
                self.assertEqual(token["userinfo"]["groups"], ["Dept AI", "Team Alpha"])
                mock_resolve.assert_called_once_with("valid_token_xyz", "client-123")
                self.assertEqual(
                    token["userinfo"]["bebbi_bot_org"],
                    {"company": "Präsidialdepartement", "department": "Statistisches Amt\\DCC"},
                )

    async def test_hook_keeps_the_groups_when_the_org_unit_cannot_be_read(self):
        with patch.dict(
            "os.environ", {"DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC": "True", "MICROSOFT_CLIENT_ID": "client-123"}
        ):
            client_inst = MockOAuthClient()

            class MockOAuthManager:
                def get_client(self, provider):
                    return client_inst

            with (
                patch.object(entra_client, "resolve_user_assigned_groups", new_callable=AsyncMock) as mock_resolve,
                patch.object(entra_client, "get_user_org", new_callable=AsyncMock) as mock_org,
            ):
                mock_resolve.return_value = ["Dept AI"]
                mock_org.return_value = None
                install_entra_group_sync_hook(target_class=MockOAuthManager)

                token = await MockOAuthManager().get_client("microsoft").authorize_access_token(None)

                self.assertEqual(token["userinfo"]["groups"], ["Dept AI"])
                self.assertNotIn("bebbi_bot_org", token["userinfo"])

    async def test_hook_keeps_the_org_unit_when_the_group_lookup_fails(self):
        with patch.dict(
            "os.environ", {"DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC": "True", "MICROSOFT_CLIENT_ID": "client-123"}
        ):
            client_inst = MockOAuthClient()

            class MockOAuthManager:
                def get_client(self, provider):
                    return client_inst

            with (
                patch.object(entra_client, "resolve_user_assigned_groups", new_callable=AsyncMock) as mock_resolve,
                patch.object(entra_client, "get_user_org", new_callable=AsyncMock) as mock_org,
            ):
                mock_resolve.side_effect = KeyError("value")
                mock_org.return_value = {"company": "Finanzdepartement", "department": "Steuerverwaltung"}
                install_entra_group_sync_hook(target_class=MockOAuthManager)

                token = await MockOAuthManager().get_client("microsoft").authorize_access_token(None)

                self.assertEqual(token["userinfo"]["bebbi_bot_org"]["company"], "Finanzdepartement")
                self.assertEqual(token["userinfo"]["groups"], [])  # [] keeps the current groups in Open WebUI

    async def test_a_slow_group_lookup_keeps_the_org_unit(self):
        async def slow(*_a):
            await asyncio.sleep(1)
            return ["late"]

        with patch.dict(
            "os.environ", {"DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC": "True", "MICROSOFT_CLIENT_ID": "client-123"}
        ):
            client_inst = MockOAuthClient()

            class MockOAuthManager:
                def get_client(self, provider):
                    return client_inst

            with (
                patch.object(entra_client, "resolve_user_assigned_groups", side_effect=slow),
                patch.object(entra_client, "get_user_org", new_callable=AsyncMock) as mock_org,
                patch("entra_group_sync.LOGIN_TIMEOUT_S", 0.05),
            ):
                mock_org.return_value = {"company": "Finanzdepartement", "department": "Steuerverwaltung"}
                install_entra_group_sync_hook(target_class=MockOAuthManager)

                token = await MockOAuthManager().get_client("microsoft").authorize_access_token(None)

                self.assertEqual(token["userinfo"]["bebbi_bot_org"]["company"], "Finanzdepartement")
                self.assertEqual(token["userinfo"]["groups"], [])  # [] keeps the current groups in Open WebUI


if __name__ == "__main__":
    unittest.main()
