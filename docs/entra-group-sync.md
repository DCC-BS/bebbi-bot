# Entra ID transitive group sync

When Azure tenant policy restricts authentication to delegated permissions, user tokens do not contain nested group memberships. This repository uses a Python `sitecustomize` hook to intercept Microsoft OAuth logins, fetch group assignments for Open WebUI's Enterprise Application, and evaluate nested user memberships via Microsoft Graph API.

## Architecture and sequence flow

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Tenant Admin
    actor User as User Browser
    participant OWUI as Open WebUI (FastAPI)
    participant Hook as sitecustomize Hook
    participant Graph as Microsoft Graph API
    participant DB as Open WebUI DB

    Note over Admin,Graph: Admin assigns group(s) to Enterprise App in Azure Portal
    User->>OWUI: 1. Click "Sign in with Microsoft"
    OWUI->>User: 2. Redirect to Entra ID (delegated scopes: openid email profile User.Read)
    User->>Graph: 3. Authenticate with Entra ID
    Graph->>OWUI: 4. Callback with Authorization Code
    OWUI->>Graph: 5. Exchange code for delegated access_token & id_token
    OWUI->>Hook: 6. Intercept OAuth client token callback
    Hook->>Graph: 7. GET /servicePrincipals(appId='{MICROSOFT_CLIENT_ID}')/appRoleAssignedTo (Cached 5 min)
    Graph-->>Hook: 8. Return assigned Enterprise App group IDs & displayNames
    Hook->>Graph: 9. POST /me/checkMemberObjects {"ids": [assigned_group_ids]}
    Graph-->>Hook: 10. Return subset of IDs user belongs to (transitive/nested)
    Hook->>OWUI: 11. Populate user_data['groups'] = [matched_group_displayNames]
    OWUI->>DB: 12. Native update_user_groups() creates & assigns groups in DB
    OWUI->>User: 13. Login complete (JWT cookie set)
```

## Key points and security

* **Strict app scope.** Syncs only groups assigned to Open WebUI's Enterprise Application under "Users and groups" in Azure Entra ID. Ignores unassigned tenant groups.
* **No core modifications.** Open WebUI application files under `/app` remain unmodified. The hook runs through `sitecustomize.py` in `site-packages`.
* **Delegated permissions.** Uses standard `User.Read` delegated scope. Requires no application-level Graph permissions or tenant admin consent.
* **Cached discovery.** Caches Enterprise Application group assignments for 5 minutes. Portal changes sync without restarting pods. When the cache has expired, logins arriving at the same time share one refresh: the first starts it, the others wait for its result instead of fetching again one after another. A login that times out stops waiting, and the refresh goes on for the others. If the refresh fails, the last complete list is used; without one, every waiting login keeps its current groups.
* **Graph failures keep the current groups.** Open WebUI removes a user from every group that is missing from the list it gets at login. So when Graph answers only in part (a failed page, a failed membership check, a timeout), the hook passes an empty list, and Open WebUI then leaves the user's groups as they are until the next login. A partial group list is never cached.
* **Proxy and certificate support.** Respects `HTTP_PROXY`, `HTTPS_PROXY`, `REQUESTS_CA_BUNDLE`, and `SSL_CERT_FILE`.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `DCC_ENABLE_ENTRA_TRANSITIVE_GROUP_SYNC` | `"False"` | Set to `"True"` to enable delegated transitive group synchronization. |
| `DCC_ENTRA_APP_GROUPS_CACHE_TTL` | `"300"` | Cache lifetime in seconds for Enterprise Application group assignments. |
| `DCC_ENTRA_GRAPH_API_URL` | `"https://graph.microsoft.com/v1.0"` | Base URL for Microsoft Graph API. |
| `MICROSOFT_OAUTH_SCOPE` | `"openid email profile User.Read"` | OAuth scopes requested from Microsoft Entra ID. |
