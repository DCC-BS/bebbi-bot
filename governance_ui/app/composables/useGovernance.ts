import {
    createGovernanceApi,
    type GovernanceApi,
} from "~/services/governanceApi";

/** The governance API client, configured from the runtime config. A 401 on any call marks the session
 * as expired (`useSessionExpired`), so the app can offer a new login without losing the page; the next
 * successful call clears it. */
export function useGovernance(): GovernanceApi {
    const expired = useSessionExpired();
    return createGovernanceApi(
        useRuntimeConfig().public.apiBase as string,
        () => {
            expired.value = true;
        },
        () => {
            expired.value = false;
        },
    );
}

export function useSessionExpired() {
    return useState<boolean>("session-expired", () => false);
}
