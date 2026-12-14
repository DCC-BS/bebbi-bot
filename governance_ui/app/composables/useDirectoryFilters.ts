// URL-backed filters (?dep=&ds=&pd=1&q=) with debounced search sync for the Verzeichnis page.
import { isNavigationFailure, NavigationFailureType } from "vue-router";
import type { OrgTreeItem } from "~/utils/directoryTree";

export function useDirectoryFilters() {
    const route = useRoute();
    const router = useRouter();

    function param(name: string): string {
        const value = route.query[name];
        return typeof value === "string" ? value : "";
    }

    // Filters live only in the URL (?dep=&ds=&pd=1): choosing one replaces the URL at once, so Back/Forward,
    // bookmarks and the menu link (which clears them) need no syncing.
    function setQuery(change: Record<string, string | undefined>): void {
        const next: Record<string, string> = {};
        for (const [key, value] of Object.entries({
            ...route.query,
            ...change,
        })) {
            if (typeof value === "string" && value) {
                next[key] = value;
            }
        }
        router.replace({ query: next });
    }

    const departement = computed({
        get: () => param("dep") || DIRECTORY_ALL,
        set: (value: string) =>
            setQuery({
                dep: value === DIRECTORY_ALL ? undefined : value,
                ds: undefined,
            }),
    });
    // A Dienststelle only within its Departement: on its own it would filter invisibly.
    const dienststelle = computed({
        get: () =>
            param("dep") ? param("ds") || DIRECTORY_ALL : DIRECTORY_ALL,
        set: (value: string) =>
            setQuery({ ds: value === DIRECTORY_ALL ? undefined : value }),
    });
    const withoutPersonalData = computed({
        get: () => param("pd") === "1",
        set: (value: boolean) => setQuery({ pd: value ? "1" : undefined }),
    });

    // The search text is typed into a buffer and written to ?q= once typing settles (each write is a
    // navigation). A ?q= from elsewhere (Back, the start page's search) replaces the buffer; the one this page
    // wrote itself does not, since typing may have moved on meanwhile.
    const query = ref(param("q"));
    let writtenQ: string | null = null;
    watch(
        () => param("q"),
        (q) => {
            const own = q === writtenQ;
            writtenQ = null;
            if (!own) {
                query.value = q;
            }
        },
    );
    let queryTimer: ReturnType<typeof setTimeout> | undefined;
    let queryPending = false;

    function writeQuery(): void {
        queryPending = false;
        const q = query.value.trim();
        // Only while the directory is still the current page: after leaving, the write would land on the
        // next page's address (it may still be loading while this one is mounted).
        if (router.currentRoute.value.path !== route.path || q === param("q")) {
            return;
        }
        writtenQ = q;
        setQuery({ q: q || undefined });
    }

    function scheduleQuery(): void {
        clearTimeout(queryTimer);
        queryPending = true;
        queryTimer = setTimeout(writeQuery, 400);
    }

    watch(query, scheduleQuery);
    // No write while leaving: it would replace the pending navigation (the next page may still be loading,
    // so currentRoute alone does not tell). A leave that a guard stopped (aborted) leaves the search still to be
    // written; a cancelled one gave way to a newer navigation, which a write would replace in turn.
    onBeforeRouteLeave(() => clearTimeout(queryTimer));
    const stopAfterEach = router.afterEach((_to, _from, failure) => {
        if (
            queryPending &&
            isNavigationFailure(failure, NavigationFailureType.aborted)
        ) {
            scheduleQuery();
        }
    });
    onBeforeUnmount(() => {
        clearTimeout(queryTimer);
        stopAfterEach();
    });

    function onSelectTreeNode(item: OrgTreeItem | undefined): void {
        if (!item || item.dep === DIRECTORY_ALL) {
            setQuery({ dep: undefined, ds: undefined });
            return;
        }
        setQuery({
            dep: item.dep,
            ds: item.ds === DIRECTORY_ALL ? undefined : item.ds,
        });
    }

    const filtered = computed(
        () =>
            !!query.value.trim() ||
            departement.value !== DIRECTORY_ALL ||
            dienststelle.value !== DIRECTORY_ALL ||
            withoutPersonalData.value,
    );

    function resetFilters(): void {
        query.value = "";
        router.replace({ query: {} });
    }

    return {
        departement,
        dienststelle,
        withoutPersonalData,
        query,
        filtered,
        onSelectTreeNode,
        resetFilters,
    };
}
