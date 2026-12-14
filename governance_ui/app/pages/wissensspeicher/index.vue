<script setup lang="ts">
// The user's own knowledge bases with their declaration status (Feedback #293).
import type { KnowledgeItem } from "~/types/governance";

const api = useGovernance();
const { me } = useMe();
const items = ref<KnowledgeItem[]>([]);
const loadError = ref("");

useHead({ title: "Meine Wissensspeicher" });

try {
    items.value = (await api.myKnowledge()).items;
} catch (caught: unknown) {
    loadError.value = toError(caught).message;
}

type MyFilter = "all" | "overdue" | "pending" | "ok";
const activeFilter = ref<MyFilter>("all");

const open = computed(() => items.value.filter(needsAction));
const overdueCount = computed(() => items.value.filter((i) => i.status === "overdue").length);
const dueCount = computed(() => items.value.filter((i) => i.status === "due").length);
const missingCount = computed(() => items.value.filter((i) => i.status === "missing").length);
const pendingCount = computed(() => dueCount.value + missingCount.value);
const okCount = computed(() => items.value.filter((i) => i.status === "ok").length);
const nextDue = computed(() =>
    Math.min(...items.value.map((i) => i.declaration?.next_due_at ?? Number.POSITIVE_INFINITY)),
);

const counters = computed(() => [
    {
        key: "all" as const,
        label: "Alle Wissensspeicher",
        hint: open.value.length ? `${open.value.length} mit offenen Angaben` : "Alle Angaben aktuell",
        count: items.value.length,
        tone: "primary" as const,
    },
    {
        key: "overdue" as const,
        label: "Überfällig",
        hint: "Frist abgelaufen",
        count: overdueCount.value,
        tone: "error" as const,
    },
    {
        key: "pending" as const,
        label: "Bald fällig / Nicht deklariert",
        hint: `${dueCount.value} bald fällig · ${missingCount.value} nicht deklariert`,
        count: pendingCount.value,
        tone: "warning" as const,
    },
    {
        key: "ok" as const,
        label: "Bestätigt",
        hint: Number.isFinite(nextDue.value) ? `Nächste Frist: ${formatDate(nextDue.value)}` : "Deklariert & aktuell",
        count: okCount.value,
        tone: "success" as const,
    },
]);

function toggleFilter(key: MyFilter): void {
    activeFilter.value = key === "all" || activeFilter.value === key ? "all" : key;
}

const filteredItems = computed(() => {
    switch (activeFilter.value) {
        case "overdue":
            return items.value.filter((i) => i.status === "overdue");
        case "pending":
            return items.value.filter((i) => i.status === "due" || i.status === "missing");
        case "ok":
            return items.value.filter((i) => i.status === "ok");
        default:
            return items.value;
    }
});
</script>

<template>
    <div class="space-y-6">
        <UPageHeader
            headline="Verantwortung & Fristen"
            title="Meine Wissensspeicher"
            description="Jeder Wissensspeicher braucht eine Deklaration. Einmal im Jahr bestätigst Du, dass er noch benötigt wird, dass die Angabe zu den Personendaten stimmt (mit Personendaten braucht es eine DSFA), und dass Dokumente und Freigaben aktuell sind."
            :ui="{ root: 'py-5 border-b border-default' }"
        />

        <LoadError v-if="loadError" :message="loadError" />
        <UAlert
            v-else-if="!items.length"
            color="neutral"
            variant="subtle"
            icon="i-lucide-database"
            title="Du besitzt keine Wissensspeicher."
        >
            <template #description>
                <template v-if="me?.is_knowledge_admin">
                    Erstelle einen in Bebbi Bot unter <WorkspaceLink />. Er erscheint dann hier, damit Du ihn
                    deklarieren kannst.
                </template>
                <template v-else>Nur Personen mit der Rolle Wissensspeicher-Admin können Wissensspeicher erstellen.</template>
            </template>
        </UAlert>
        <template v-else>
            <div class="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <TaskCounter
                    v-for="counter in counters"
                    :key="counter.key"
                    :label="counter.label"
                    :hint="counter.hint"
                    :count="counter.count"
                    :active="activeFilter === counter.key"
                    :tone="counter.tone"
                    @toggle="toggleFilter(counter.key)"
                />
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-default bg-elevated/40 px-4 py-2.5 text-xs text-muted">
                <span class="flex items-center gap-2">
                    <UIcon name="i-lucide-info" class="size-4 shrink-0 text-muted" />
                    <span>
                        Erinnerungen kommen per E-Mail; offene Fristen sieht das DCC im Wochenbericht.
                        <strong class="font-medium text-default">Nichts wird automatisch gelöscht oder entzogen.</strong>
                    </span>
                </span>
                <div class="flex items-center gap-2">
                    <span>{{ filteredItems.length }} von {{ items.length }} angezeigt</span>
                    <UButton
                        v-if="activeFilter !== 'all'"
                        size="xs"
                        variant="ghost"
                        color="neutral"
                        icon="i-lucide-x"
                        label="Filter zurücksetzen"
                        @click="activeFilter = 'all'"
                    />
                </div>
            </div>

            <UAlert
                v-if="!filteredItems.length"
                color="neutral"
                variant="subtle"
                icon="i-lucide-filter-x"
                title="Keine Wissensspeicher in diesem Filter."
                :actions="[
                    {
                        label: 'Alle zeigen',
                        variant: 'outline',
                        color: 'neutral',
                        onClick: () => (activeFilter = 'all'),
                    },
                ]"
            />
            <MyKnowledgeTable v-else :items="filteredItems" />
        </template>
    </div>
</template>
