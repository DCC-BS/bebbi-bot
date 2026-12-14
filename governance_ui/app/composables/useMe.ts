import { GovernanceApiError } from "~/services/governanceApi";
import type { Me } from "~/types/governance";

const FRESH_MS = 30_000;
let inflight: Promise<GovernanceApiError | null> | null = null;

/** The signed-in user, loaded once per page load and shared by every view. */
export function useMe() {
    const me = useState<Me | null>("me", () => null);
    const error = useState<GovernanceApiError | null>("me-error", () => null);
    // A refresh failed (not for a lapsed login: useSessionExpired covers that). The page keeps the last
    // known state and app.vue says it may be out of date.
    const stale = useState<boolean>("me-stale", () => false);
    const loadedAt = useState<number>("me-loaded-at", () => 0);
    const api = useGovernance();

    /** First load: an error replaces the page (app.vue). A later refresh keeps the page. Returns the
     * failure, or null when it worked. Concurrent calls share one in-flight request. */
    function load(): Promise<GovernanceApiError | null> {
        if (inflight) {
            return inflight;
        }
        inflight = (async () => {
            try {
                me.value = await api.me();
                loadedAt.value = Date.now();
                error.value = null;
                stale.value = false;
                return null;
            } catch (caught: unknown) {
                const failure =
                    caught instanceof GovernanceApiError
                        ? caught
                        : new GovernanceApiError(0, "Unbekannter Fehler");
                // A 403 (account not activated, or no access with this login) does not go away by itself either.
                if (!me.value || failure.status === 403) {
                    error.value = failure;
                } else if (failure.status !== 401) {
                    stale.value = true;
                }
                return failure;
            } finally {
                inflight = null;
            }
        })();
        return inflight;
    }

    /** Refresh unless loaded within the last half minute (the first page after opening the app). */
    async function refresh(): Promise<void> {
        if (Date.now() - loadedAt.value > FRESH_MS) {
            await load();
        }
    }

    /** The next page loads /me again (after a change the menu counts depend on). */
    function invalidate(): void {
        loadedAt.value = 0;
    }

    return { me, error, stale, load, refresh, invalidate };
}
