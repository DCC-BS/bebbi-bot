<script setup lang="ts">
// Directory of knowledge bases (Feedback #353): every entry the user's org unit may see, filtered
// through a canton org UTree in the left sidebar and search/personal-data filters on the right.
import type { AccessibleKnowledge, DirectoryEntry } from "~/types/governance";

const api = useGovernance();

useHead({ title: "Verzeichnis" });
const { me } = useMe();
const entries = ref<DirectoryEntry[]>([]);
const accessible = ref<AccessibleKnowledge[]>([]);
const loadError = ref("");

const {
    departement,
    dienststelle,
    withoutPersonalData,
    query,
    filtered,
    onSelectTreeNode,
    resetFilters,
} = useDirectoryFilters();

try {
    const loaded = await api.directory();
    entries.value = loaded.entries;
    accessible.value = loaded.accessible;
} catch (caught: unknown) {
    loadError.value = toError(caught).message;
}

const ownOrg = computed(() => me.value?.org_path ?? []);

const treeItems = computed(() =>
    buildOrgTree(entries.value, ownOrg.value, departement.value, dienststelle.value),
);
const expandedTreeKeys = computed(() =>
    treeItems.value.filter((item) => item.children?.length).map((item) => item.id),
);
const selectedTreeNode = computed(() =>
    findSelectedTreeNode(treeItems.value, departement.value, dienststelle.value),
);

const shown = computed(() => {
    const q = query.value.trim().toLowerCase();
    return entries.value.filter((e) => {
        if (!matchesOrgFilter(e.owner_org, departement.value, dienststelle.value)) {
            return false;
        }
        if (withoutPersonalData.value && e.personal_data) {
            return false;
        }
        return (
            !q ||
            [e.name, e.description, e.purpose, e.owner_name, e.scope_label, e.contact, ...e.owner_org].some((v) =>
                v.toLowerCase().includes(q),
            )
        );
    });
});

// Shared knowledge bases outside the directory: the same search and org filters; their personal data is not
// declared, so "Nur ohne Personendaten" hides them.
const accessibleShown = computed(() => {
    const q = query.value.trim().toLowerCase();
    return accessible.value.filter((k) => {
        if (withoutPersonalData.value) return false;
        if (!matchesOrgFilter(k.owner_org, departement.value, dienststelle.value)) {
            return false;
        }
        return !q || [k.name, k.description, k.owner_name, ...k.owner_org].some((v) => v.toLowerCase().includes(q));
    });
});

const sortedShown = computed(() => sortDirectoryEntries(shown.value, ownOrg.value));
</script>

<template>
    <div class="space-y-6">
        <UPageHeader
            headline="Kantonales Verzeichnis"
            title="Verzeichnis der Wissensspeicher"
            :ui="{ root: 'py-5 border-b border-default' }"
        >
            <template #description>
                Kuratierte Wissensspeicher in Bebbi Bot, die für
                <strong>{{ me?.org_label || "den ganzen Kanton" }}</strong> sichtbar sind. Zugang erteilen die
                Wissensspeicher-Admins des jeweiligen Wissensspeichers.
            </template>
            <template #links>
                <UBadge
                    v-if="!loadError && entries.length"
                    color="primary"
                    variant="subtle"
                    size="lg"
                    :label="filtered ? `${shown.length} von ${entries.length} Treffern` : `${entries.length} Wissensspeicher`"
                />
            </template>
        </UPageHeader>

        <OrgUnitHint v-if="me && !me.org_path.length" />

        <LoadError v-if="loadError" :message="loadError" />

        <div v-else class="grid gap-6 lg:grid-cols-[280px_minmax(0,1fr)] items-start">
            <aside class="lg:sticky lg:top-20">
                <UCard :ui="{ body: 'p-4 sm:p-4 space-y-4' }">
                    <div class="text-xs font-semibold uppercase tracking-wide text-muted">Organisation</div>
                    <UTree
                        :items="treeItems"
                        :model-value="selectedTreeNode"
                        :expanded="expandedTreeKeys"
                        :get-key="(item) => item.id"
                        selection-behavior="replace"
                        size="sm"
                        @update:model-value="onSelectTreeNode"
                        @toggle="(e) => e.preventDefault()"
                    >
                        <template #item-trailing="{ item, selected }">
                            <UBadge
                                size="xs"
                                :color="selected ? 'primary' : 'neutral'"
                                variant="subtle"
                                :label="String(item.count)"
                            />
                        </template>
                    </UTree>
                    <hr class="border-default" />
                    <UCheckbox v-model="withoutPersonalData" label="Nur ohne Personendaten" />
                </UCard>
            </aside>

            <div class="space-y-4 min-w-0">
                <UInput
                    v-model="query"
                    icon="i-lucide-search"
                    size="lg"
                    placeholder="Stichwort, Kontakt oder Zweck …"
                    class="w-full"
                    aria-label="Suchen"
                />

                <div v-if="filtered" class="flex flex-wrap items-center gap-2" aria-live="polite">
                    <UBadge v-if="query.trim()" color="primary" variant="subtle" :label="`Suche: ${query.trim()}`" />
                    <UBadge v-if="departement !== DIRECTORY_ALL" color="primary" variant="subtle" :label="departement" />
                    <UBadge v-if="dienststelle !== DIRECTORY_ALL" color="primary" variant="subtle" :label="dienststelle" />
                    <UBadge v-if="withoutPersonalData" color="success" variant="subtle" label="Ohne Personendaten" />
                    <UButton size="xs" variant="ghost" color="neutral" label="Filter zurücksetzen" @click="resetFilters" />
                </div>

                <UAlert
                    v-if="!sortedShown.length"
                    color="neutral"
                    variant="subtle"
                    icon="i-lucide-library"
                    :title="filtered ? 'Keine Treffer.' : 'Noch keine Wissensspeicher im Verzeichnis.'"
                    :actions="filtered ? [{ label: 'Filter zurücksetzen', onClick: resetFilters }] : undefined"
                />

                <div v-else class="grid gap-4 md:grid-cols-2 items-stretch">
                    <DirectoryEntryCard v-for="entry in sortedShown" :key="entry.id" :entry="entry" />
                </div>

                <section v-if="accessibleShown.length" class="space-y-3 pt-4" aria-labelledby="accessible-title">
                    <div>
                        <h2 id="accessible-title" class="font-semibold text-lg">Weitere Wissensspeicher mit Deinem Zugriff</h2>
                        <p class="text-sm text-muted">
                            Für Dich freigegeben, aber nicht in Deinem Verzeichnis: noch nicht deklariert oder für andere
                            Organisationseinheiten deklariert. Im Chat wählst Du sie mit # aus.
                        </p>
                    </div>
                    <div class="grid gap-4 md:grid-cols-2 items-stretch">
                        <UCard
                            v-for="k in accessibleShown"
                            :key="k.id"
                            as="article"
                            :ui="{ body: 'space-y-2' }"
                        >
                            <div class="flex items-start justify-between gap-2.5">
                                <div class="min-w-0">
                                    <h3 class="font-semibold text-base leading-snug break-words">{{ k.name || "Ohne Namen" }}</h3>
                                    <div v-if="k.owner_org.length" class="text-xs text-muted mt-0.5">
                                        {{ scopeLabel(k.owner_org.slice(0, 2)) }}
                                    </div>
                                </div>
                                <UBadge
                                    :color="k.declared ? 'neutral' : 'warning'"
                                    variant="subtle"
                                    class="shrink-0"
                                    :label="k.declared ? 'Andere Einheit' : 'Nicht deklariert'"
                                />
                            </div>
                            <p v-if="k.description" class="text-sm text-muted whitespace-pre-line line-clamp-3">
                                {{ k.description }}
                            </p>
                            <div class="text-xs text-muted">
                                {{ k.owner_name || "–" }} · {{ count(k.documents, "Dokument", "Dokumente") }}
                            </div>
                        </UCard>
                    </div>
                </section>
            </div>
        </div>
    </div>
</template>
