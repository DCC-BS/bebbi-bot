<script setup lang="ts">
// The other knowledge admins, for knowledge admins and DCC: the same org tree and search as the Verzeichnis,
// a table grouped by Departement (each group folds away), sorted by Dienststelle and name within.
import type { KnowledgeAdminContact } from "~/types/governance";

const api = useGovernance();

useHead({ title: "Wissensspeicher-Admins" });
const { me } = useMe();
const { showToast } = useUserFeedback();
const admins = ref<(KnowledgeAdminContact & { owner_org: string[] })[]>([]);
const loadError = ref("");

const { departement, dienststelle, query, filtered, onSelectTreeNode, resetFilters } = useDirectoryFilters();

try {
    const loaded = await api.knowledgeAdmins();
    admins.value = loaded.admins.map((a) => ({ ...a, owner_org: a.org }));
} catch (caught: unknown) {
    loadError.value = toError(caught).message;
}

const ownOrg = computed(() => me.value?.org_path ?? []);

const treeItems = computed(() =>
    buildOrgTree(admins.value, ownOrg.value, departement.value, dienststelle.value, "Alle"),
);
const expandedTreeKeys = computed(() =>
    treeItems.value.filter((item) => item.children?.length).map((item) => item.id),
);
const selectedTreeNode = computed(() =>
    findSelectedTreeNode(treeItems.value, departement.value, dienststelle.value),
);

const shown = computed(() => {
    const q = query.value.trim().toLowerCase();
    return admins.value.filter(
        (a) =>
            matchesOrgFilter(a.org, departement.value, dienststelle.value) &&
            (!q || [a.name, a.email, ...a.org].some((v) => v.toLowerCase().includes(q))),
    );
});

// One group per Departement in the Verzeichnis's order (own Departement first, unknown last), Dienststelle and
// name within.
const groups = computed(() => {
    const byDep = new Map<string, KnowledgeAdminContact[]>();
    for (const admin of sortDirectoryEntries(shown.value, ownOrg.value)) {
        const dep = admin.org[0] || DIRECTORY_NO_UNIT;
        byDep.set(dep, [...(byDep.get(dep) ?? []), admin]);
    }
    return [...byDep.entries()].map(([dep, members]) => ({
        dep,
        own: !!ownOrg.value[0] && dep === ownOrg.value[0],
        members,
    }));
});

// Folded groups; a search shows every group open, so no hit stays hidden.
const collapsed = ref(new Set<string>());
const searching = computed(() => !!query.value.trim());
function isOpen(dep: string): boolean {
    return searching.value || !collapsed.value.has(dep);
}
function toggleGroup(dep: string): void {
    const next = new Set(collapsed.value);
    if (!next.delete(dep)) next.add(dep);
    collapsed.value = next;
}
const allCollapsed = computed(() => groups.value.every((g) => collapsed.value.has(g.dep)));
function toggleAll(): void {
    collapsed.value = allCollapsed.value ? new Set() : new Set(groups.value.map((g) => g.dep));
}

async function copyEmail(email: string): Promise<void> {
    try {
        await navigator.clipboard.writeText(email);
        showToast(`${email} kopiert.`, "success");
    } catch {
        showToast("Die Adresse konnte nicht kopiert werden. Markiere sie und kopiere sie selbst.", "warning");
    }
}
</script>

<template>
    <div class="space-y-6">
        <UPageHeader
            headline="Kantonales Verzeichnis"
            title="Wissensspeicher-Admins"
            :ui="{ root: 'py-5 border-b border-default' }"
        >
            <template #description>
                Alle anderen Personen mit der Rolle Wissensspeicher-Admin, nach Organisationseinheit geordnet.
            </template>
            <template #links>
                <UBadge
                    v-if="!loadError && admins.length"
                    color="primary"
                    variant="subtle"
                    size="lg"
                    :label="filtered ? `${shown.length} von ${admins.length} Personen` : `${admins.length} Personen`"
                />
            </template>
        </UPageHeader>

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
                </UCard>
            </aside>

            <div class="space-y-4 min-w-0">
                <UInput
                    v-model="query"
                    icon="i-lucide-search"
                    size="lg"
                    placeholder="Name, E-Mail oder Organisationseinheit …"
                    class="w-full"
                    aria-label="Suchen"
                />

                <div v-if="filtered" class="flex flex-wrap items-center gap-2" aria-live="polite">
                    <UBadge v-if="query.trim()" color="primary" variant="subtle" :label="`Suche: ${query.trim()}`" />
                    <UBadge v-if="departement !== DIRECTORY_ALL" color="primary" variant="subtle" :label="departement" />
                    <UBadge v-if="dienststelle !== DIRECTORY_ALL" color="primary" variant="subtle" :label="dienststelle" />
                    <UButton size="xs" variant="ghost" color="neutral" label="Filter zurücksetzen" @click="resetFilters" />
                </div>

                <UAlert
                    v-if="!groups.length"
                    color="neutral"
                    variant="subtle"
                    icon="i-lucide-users"
                    :title="filtered ? 'Keine Treffer.' : 'Noch keine weiteren Wissensspeicher-Admins.'"
                    :actions="filtered ? [{ label: 'Filter zurücksetzen', onClick: resetFilters }] : undefined"
                />

                <div v-else class="overflow-x-auto rounded-lg border border-default bg-default">
                    <table class="w-full text-sm">
                        <thead class="bg-elevated text-left text-xs font-semibold uppercase tracking-wide text-muted">
                            <tr>
                                <th class="p-3 pl-10">Name</th>
                                <th class="p-3 hidden md:table-cell">Dienststelle</th>
                                <th class="p-3">E-Mail</th>
                                <th class="p-3 text-right">
                                    <UButton
                                        size="xs"
                                        variant="ghost"
                                        color="neutral"
                                        :label="allCollapsed ? 'Alle aufklappen' : 'Alle zuklappen'"
                                        :disabled="searching"
                                        @click="toggleAll"
                                    />
                                </th>
                            </tr>
                        </thead>
                        <tbody v-for="group in groups" :key="group.dep">
                            <tr class="border-t border-default bg-elevated/50">
                                <td colspan="4" class="p-0">
                                    <button
                                        type="button"
                                        class="flex w-full items-center gap-2 p-3 text-left font-semibold text-highlighted hover:bg-elevated cursor-pointer"
                                        :aria-expanded="isOpen(group.dep)"
                                        @click="toggleGroup(group.dep)"
                                    >
                                        <UIcon
                                            name="i-lucide-chevron-right"
                                            class="size-4 shrink-0 text-muted transition-transform"
                                            :class="isOpen(group.dep) ? 'rotate-90' : ''"
                                        />
                                        <UIcon name="i-lucide-building-2" class="size-4 shrink-0 text-muted" />
                                        <span class="min-w-0 break-words">{{ group.dep }}</span>
                                        <UBadge size="sm" color="neutral" variant="subtle" :label="String(group.members.length)" />
                                        <UBadge v-if="group.own" size="sm" color="primary" variant="subtle" label="Dein Departement" />
                                    </button>
                                </td>
                            </tr>
                            <template v-if="isOpen(group.dep)">
                                <tr
                                    v-for="admin in group.members"
                                    :key="admin.id"
                                    class="border-t border-default align-top hover:bg-elevated/30 transition-colors"
                                >
                                    <td class="p-3 pl-10">
                                        <div class="flex items-start gap-2.5">
                                            <UAvatar
                                                :text="initials(admin.name || admin.email || '?')"
                                                size="xs"
                                                color="primary"
                                                class="mt-0.5 shrink-0"
                                            />
                                            <div class="min-w-0">
                                                <div class="font-medium text-highlighted break-words">{{ admin.name || "–" }}</div>
                                                <div v-if="admin.org[1]" class="text-xs text-muted md:hidden">{{ admin.org[1] }}</div>
                                                <div v-if="admin.org.length > 2" class="text-xs text-muted">
                                                    {{ admin.org.slice(2).join(" \\ ") }}
                                                </div>
                                            </div>
                                        </div>
                                    </td>
                                    <td class="p-3 hidden md:table-cell text-default">{{ admin.org[1] || "–" }}</td>
                                    <td class="p-3">
                                        <ULink
                                            v-if="admin.email"
                                            :to="`mailto:${admin.email}`"
                                            class="text-default hover:text-primary break-all"
                                        >
                                            {{ admin.email }}
                                        </ULink>
                                        <span v-else class="text-muted">–</span>
                                    </td>
                                    <td class="p-3 text-right">
                                        <UButton
                                            v-if="admin.email"
                                            size="xs"
                                            variant="ghost"
                                            color="neutral"
                                            icon="i-lucide-copy"
                                            :aria-label="`E-Mail-Adresse von ${admin.name || admin.email} kopieren`"
                                            @click="copyEmail(admin.email)"
                                        />
                                    </td>
                                </tr>
                            </template>
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
</template>
