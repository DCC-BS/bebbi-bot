<script setup lang="ts">
import type { KnowledgeItem, KnowledgeStatus } from "~/types/governance";

const props = defineProps<{ items: KnowledgeItem[] }>();

type KnowledgeFilter = KnowledgeStatus | "all" | "attention" | "pool";
type AttrFilter = "all" | "personal" | "no_personal" | "public";
type SortKey = "urgency" | "name" | "owner" | "scope" | "documents" | "grants" | "status" | "due";
type SortDir = "asc" | "desc";

const filter = ref<KnowledgeFilter>("all");
const attrFilter = ref<AttrFilter>("all");
const searchQuery = ref("");
const sortKey = ref<SortKey>("urgency");
const sortDir = ref<SortDir>("asc");

function needsAttention(item: KnowledgeItem): boolean {
    return item.status !== "ok" || isPoolRisk(item);
}

const counts = computed(() => {
    let overdue = 0;
    let due = 0;
    let missing = 0;
    let pool = 0;
    let ok = 0;
    let attention = 0;
    for (const item of props.items) {
        if (item.status === "overdue") overdue++;
        else if (item.status === "due") due++;
        else if (item.status === "missing") missing++;
        else if (item.status === "ok") ok++;
        if (isPoolRisk(item)) pool++;
        if (needsAttention(item)) attention++;
    }
    return { overdue, due, missing, pool, ok, attention };
});

const counters = computed(() => [
    {
        key: "overdue" as const,
        label: "Überfällig",
        hint: "Bestätigung überfällig",
        count: counts.value.overdue,
        tone: "error" as const,
    },
    {
        key: "due" as const,
        label: "Bald fällig",
        hint: `Bestätigung in den nächsten ${DUE_SOON_DAYS} Tagen`,
        count: counts.value.due,
        tone: "warning" as const,
    },
    {
        key: "missing" as const,
        label: "Nicht deklariert",
        hint: "Noch keine Deklaration",
        count: counts.value.missing,
        tone: "info" as const,
    },
    {
        key: "pool" as const,
        label: "Datenpool-Verbot prüfen",
        hint: "Öffentlich und mit Personendaten",
        count: counts.value.pool,
        tone: "error" as const,
    },
    {
        key: "ok" as const,
        label: "Bestätigt",
        hint: "Deklariert und aktuell",
        count: counts.value.ok,
        tone: "success" as const,
    },
]);

function toggleCounter(key: Exclude<KnowledgeFilter, "all" | "attention">): void {
    filter.value = filter.value === key ? "all" : key;
}

const stateOptions = computed(() => [
    { label: `Alle Status (${props.items.length})`, value: "all" },
    { label: `Handlungsbedarf (${counts.value.attention})`, value: "attention" },
    { label: `Überfällig (${counts.value.overdue})`, value: "overdue" },
    { label: `Bald fällig (${counts.value.due})`, value: "due" },
    { label: `Nicht deklariert (${counts.value.missing})`, value: "missing" },
    { label: `Datenpool-Verbot prüfen (${counts.value.pool})`, value: "pool" },
    { label: `Bestätigt (${counts.value.ok})`, value: "ok" },
]);

const attrOptions = [
    { label: "Alle Merkmale", value: "all" },
    { label: "Mit Personendaten", value: "personal" },
    { label: "Ohne Personendaten", value: "no_personal" },
    { label: "Öffentlich freigegeben", value: "public" },
];

const sortOptions = [
    { label: "Sortierung: Dringlichkeit", value: "urgency" },
    { label: "Sortierung: Name", value: "name" },
    { label: "Sortierung: Verantwortlich", value: "owner" },
    { label: "Sortierung: Sichtbarkeit", value: "scope" },
    { label: "Sortierung: Dokumente", value: "documents" },
    { label: "Sortierung: Freigaben", value: "grants" },
    { label: "Sortierung: Status", value: "status" },
    { label: "Sortierung: Fälligkeit", value: "due" },
];

const hasActiveFilter = computed(
    () => filter.value !== "all" || attrFilter.value !== "all" || !!searchQuery.value.trim(),
);

function resetFilters(): void {
    filter.value = "all";
    attrFilter.value = "all";
    searchQuery.value = "";
}

function toggleSortColumn(key: SortKey): void {
    if (sortKey.value === key) {
        sortDir.value = sortDir.value === "asc" ? "desc" : "asc";
        return;
    }
    sortKey.value = key;
    sortDir.value = key === "documents" || key === "grants" ? "desc" : "asc";
}

function compareItems(a: KnowledgeItem, b: KnowledgeItem): number {
    const dir = sortDir.value === "asc" ? 1 : -1;
    switch (sortKey.value) {
        case "name":
            return dir * compareText(a.name, b.name);
        case "owner":
            return dir * (compareText(a.owner_name, b.owner_name) || compareText(a.name, b.name));
        case "scope": {
            const sa = a.declaration ? scopeLabel(a.declaration.scope) : "";
            const sb = b.declaration ? scopeLabel(b.declaration.scope) : "";
            if (!sa && sb) return 1;
            if (sa && !sb) return -1;
            return dir * (compareText(sa, sb) || compareText(a.name, b.name));
        }
        case "documents":
            return dir * (a.documents - b.documents) || compareText(a.name, b.name);
        case "grants":
            return dir * (a.grants - b.grants) || compareText(a.name, b.name);
        case "status":
            return dir * (KNOWLEDGE_STATUS_RANK[a.status] - KNOWLEDGE_STATUS_RANK[b.status]) || byUrgency(a, b);
        case "due": {
            const da = a.declaration?.next_due_at ?? null;
            const db = b.declaration?.next_due_at ?? null;
            if (da === null && db === null) return compareText(a.name, b.name);
            if (da === null) return 1;
            if (db === null) return -1;
            return dir * (da - db) || compareText(a.name, b.name);
        }
        default:
            return dir * byUrgency(a, b);
    }
}

const shown = computed(() => {
    const q = searchQuery.value.trim().toLowerCase();
    const filtered = props.items.filter((item) => {
        if (filter.value === "attention" && !needsAttention(item)) {
            return false;
        }
        if (filter.value === "pool" && !isPoolRisk(item)) {
            return false;
        }
        if (
            filter.value !== "all" &&
            filter.value !== "attention" &&
            filter.value !== "pool" &&
            item.status !== filter.value
        ) {
            return false;
        }
        if (attrFilter.value === "personal" && !item.declaration?.personal_data) {
            return false;
        }
        if (attrFilter.value === "no_personal" && item.declaration?.personal_data !== false) {
            return false;
        }
        if (attrFilter.value === "public" && !item.public) {
            return false;
        }
        if (!q) {
            return true;
        }
        const scopeText = item.declaration ? scopeLabel(item.declaration.scope) : "";
        return [
            item.name,
            item.description,
            item.owner_name,
            item.owner_email,
            item.declaration?.purpose ?? "",
            item.declaration?.contact ?? "",
            scopeText,
            KNOWLEDGE_STATUS[item.status].label,
        ].some((field) => field.toLowerCase().includes(q));
    });
    return [...filtered].sort(compareItems);
});

function sortIcon(key: SortKey): string {
    if (sortKey.value !== key) {
        return "i-lucide-arrow-up-down";
    }
    return sortDir.value === "asc" ? "i-lucide-arrow-up" : "i-lucide-arrow-down";
}

const COLUMNS: { key: SortKey; label: string; hideMobile?: boolean }[] = [
    { key: "name", label: "Wissensspeicher" },
    { key: "owner", label: "Verantwortlich" },
    { key: "scope", label: "Sichtbarkeit", hideMobile: true },
    { key: "documents", label: "Dok.", hideMobile: true },
    { key: "grants", label: "Freig.", hideMobile: true },
    { key: "status", label: "Status" },
    { key: "due", label: "Fällig" },
];
</script>

<template>
    <div class="space-y-4">
        <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2 sm:gap-3">
            <TaskCounter
                v-for="counter in counters"
                :key="counter.key"
                :label="counter.label"
                :hint="counter.hint"
                :count="counter.count"
                :active="filter === counter.key"
                :tone="counter.tone"
                @toggle="toggleCounter(counter.key)"
            />
        </div>

        <div class="flex flex-wrap items-center gap-2">
            <UInput
                v-model="searchQuery"
                icon="i-lucide-search"
                placeholder="Name, verantwortliche Person, Zweck, Kontakt oder Sichtbarkeit suchen …"
                aria-label="Wissensspeicher suchen"
                class="w-full sm:flex-1 sm:min-w-60"
            />
            <USelect v-model="filter" :items="stateOptions" aria-label="Nach Status filtern" class="w-full sm:w-52" />
            <USelect v-model="attrFilter" :items="attrOptions" aria-label="Nach Merkmal filtern" class="w-full sm:w-48" />
            <div class="flex items-center gap-1 w-full sm:w-auto">
                <USelect v-model="sortKey" :items="sortOptions" aria-label="Sortieren nach" class="flex-1 sm:w-52" />
                <UButton
                    variant="outline"
                    color="neutral"
                    :icon="sortDir === 'asc' ? 'i-lucide-arrow-up-narrow-wide' : 'i-lucide-arrow-down-wide-narrow'"
                    :aria-label="sortDir === 'asc' ? 'Aufsteigend sortiert' : 'Absteigend sortiert'"
                    @click="sortDir = sortDir === 'asc' ? 'desc' : 'asc'"
                />
            </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <span>{{ count(shown.length, "Wissensspeicher", "Wissensspeicher") }} von {{ items.length }}</span>
            <UButton
                v-if="hasActiveFilter"
                size="xs"
                variant="ghost"
                color="neutral"
                icon="i-lucide-x"
                label="Filter zurücksetzen"
                @click="resetFilters"
            />
        </div>

        <div class="overflow-x-auto rounded-lg border border-default bg-default">
            <table class="w-full text-sm">
                <thead class="bg-elevated text-left text-xs font-semibold uppercase tracking-wide text-muted">
                    <tr>
                        <th
                            v-for="col in COLUMNS"
                            :key="col.key"
                            class="p-3"
                            :class="col.hideMobile ? 'hidden md:table-cell' : ''"
                        >
                            <button
                                type="button"
                                class="inline-flex items-center gap-1 uppercase tracking-wide hover:text-highlighted cursor-pointer"
                                :class="sortKey === col.key ? 'text-primary' : ''"
                                @click="toggleSortColumn(col.key)"
                            >
                                <span>{{ col.label }}</span>
                                <UIcon :name="sortIcon(col.key)" class="size-3.5 shrink-0" />
                            </button>
                        </th>
                        <th class="p-3 text-right"><span class="sr-only">Aktionen</span></th>
                    </tr>
                </thead>
                <tbody>
                    <tr
                        v-for="item in shown"
                        :key="item.id"
                        class="border-t border-default align-top hover:bg-elevated/30 transition-colors"
                    >
                        <td class="p-3">
                            <a
                                :href="knowledgeWorkspaceUrl(item.id)"
                                target="_blank"
                                rel="noopener"
                                class="font-medium text-highlighted hover:text-primary hover:underline inline-flex items-center gap-1"
                            >
                                <span>{{ item.name }}</span>
                                <UIcon name="i-lucide-external-link" class="size-3.5 text-muted shrink-0" />
                            </a>
                            <KnowledgeItemBadges :item="item" class="gap-1 mt-1" />
                        </td>
                        <td class="p-3">
                            <div class="flex items-start gap-2.5">
                                <UAvatar
                                    :text="initials(item.owner_name || item.owner_email || '?')"
                                    size="xs"
                                    color="neutral"
                                    class="mt-0.5 shrink-0"
                                />
                                <div class="min-w-0">
                                    <div class="font-medium text-highlighted">{{ item.owner_name }}</div>
                                    <div class="text-xs text-muted break-all">{{ item.owner_email }}</div>
                                </div>
                            </div>
                        </td>
                        <td class="p-3 hidden md:table-cell">
                            {{ item.declaration ? scopeLabel(item.declaration.scope) : "–" }}
                        </td>
                        <td class="p-3 hidden md:table-cell tabular-nums">{{ item.documents }}</td>
                        <td class="p-3 hidden md:table-cell tabular-nums">{{ item.grants }}</td>
                        <td class="p-3"><StatusBadge kind="knowledge" :status="item.status" /></td>
                        <td
                            class="p-3 whitespace-nowrap"
                            :class="item.status === 'overdue' ? 'text-error font-medium' : ''"
                            :title="formatDate(item.declaration?.next_due_at)"
                        >
                            {{ dueShort(item) }}
                        </td>
                        <td class="p-3 text-right">
                            <div class="inline-flex items-center justify-end gap-1.5">
                                <UButton
                                    :href="knowledgeWorkspaceUrl(item.id)"
                                    external
                                    target="_blank"
                                    size="xs"
                                    variant="ghost"
                                    color="neutral"
                                    icon="i-lucide-external-link"
                                    aria-label="In Bebbi Bot öffnen"
                                    title="In Bebbi Bot öffnen"
                                />
                                <UButton :to="`/wissensspeicher/${item.id}`" size="xs" variant="outline" label="Öffnen" />
                            </div>
                        </td>
                    </tr>
                    <tr v-if="!shown.length">
                        <td colspan="8" class="p-4 text-center text-muted">Keine passenden Einträge gefunden.</td>
                    </tr>
                </tbody>
            </table>
        </div>
    </div>
</template>
