<script setup lang="ts">
// Admin Roles tab: state counters, search/filter/sort, bulk confirmation mail, and unified list of
// open role requests, pending group arrivals, unacknowledged admins, active admins, and closed requests.
import type {
    AdminView,
    KnowledgeAdmin,
    KnowledgeAdminAction,
    RoleDecision,
    RoleRequest,
} from "~/types/governance";
import type { RoleCounterKey, RoleSort, RoleStateFilter, RoleTasks, SortDir } from "~/utils/adminRoles";

const props = defineProps<{
    view: AdminView;
    tasks: RoleTasks;
    busy: { id: string; action: RoleDecision | KnowledgeAdminAction } | null;
}>();

const emit = defineEmits<{
    decide: [request: RoleRequest, action: RoleDecision, extra: { note?: string }];
    act: [admin: KnowledgeAdmin, action: KnowledgeAdminAction, note?: string];
    mailAll: [admins: KnowledgeAdmin[]];
}>();

const roleStateFilter = ref<RoleStateFilter>("all");
const roleQuery = ref("");
const roleSort = ref<RoleSort>("urgency");
const roleSortDir = ref<SortDir>("asc");
const confirmMailAll = ref(false);

watch(roleSort, (next) => {
    roleSortDir.value = next === "knowledge" || next === "date" ? "desc" : "asc";
});

function toggleRoleCounter(key: RoleCounterKey): void {
    roleStateFilter.value = roleStateFilter.value === key ? "all" : key;
}

const roleAttentionCount = computed(
    () => props.tasks.requested.length + props.tasks.not_in_group.length + props.tasks.no_request.length,
);
// Those DCC has not asked yet, or whose mail was refused: "Alle per Mail anfragen" mails them in one go.
const unasked = computed(() => props.tasks.no_request.filter((m) => !m.ack_mail || m.ack_mail.state === "refused"));
const allRoleEntries = computed(() => buildRoleEntries(props.view, props.tasks));
const filteredRoleEntries = computed(() =>
    filterRoleEntries(allRoleEntries.value, roleStateFilter.value, roleQuery.value, roleSort.value, roleSortDir.value),
);

const roleStateOptions = computed(() => [
    { label: `Alle Status (${allRoleEntries.value.length})`, value: "all" },
    { label: `Handlungsbedarf (${roleAttentionCount.value})`, value: "attention" },
    { label: `Rolle erteilen (${props.tasks.requested.length})`, value: "requested" },
    { label: `Erteilt, nicht in Gruppe (${props.tasks.not_in_group.length})`, value: "not_in_group" },
    { label: `Pflichten nicht bestätigt (${props.tasks.no_request.length})`, value: "no_request" },
    { label: `Bestätigte Admins (${props.tasks.active.length})`, value: "active" },
    { label: `Abgelehnt / Zurückgezogen (${props.tasks.closed.length})`, value: "closed" },
]);

const hasRoleFilter = computed(() => roleStateFilter.value !== "all" || !!roleQuery.value.trim());

function resetRoleFilters(): void {
    roleStateFilter.value = "all";
    roleQuery.value = "";
}

const showBulkMail = computed(
    () =>
        unasked.value.length > 1 &&
        (roleStateFilter.value === "all" || roleStateFilter.value === "attention" || roleStateFilter.value === "no_request"),
);

function requestBulkMail(): void {
    confirmMailAll.value = false;
    emit("mailAll", [...unasked.value]);
}
</script>

<template>
    <div class="space-y-4 pt-4">
        <div class="grid grid-cols-2 lg:grid-cols-4 gap-2 sm:gap-3">
            <TaskCounter
                v-for="counter in ROLE_COUNTERS"
                :key="counter.key"
                :label="counter.label"
                :hint="counter.hint"
                :count="tasks[counter.key].length"
                :active="roleStateFilter === counter.key"
                :tone="counter.tone"
                @toggle="toggleRoleCounter(counter.key)"
            />
        </div>

        <p class="text-sm text-muted">
            Ablauf: Person zuerst in die Entra-Gruppe <code>{{ view.group }}</code> aufnehmen und danach hier auf «Rolle
            erteilt» klicken. Bei Wissensspeicher-Admins ohne bestätigte Pflichten: als gültig erfassen, falls der Ablauf
            bereits erfolgt ist, sonst per Mail um Bestätigung bitten. Die Mail geht sofort raus; klappt das nicht, im
            nächsten nächtlichen Lauf.
        </p>

        <div class="flex flex-wrap items-center gap-2">
            <UInput
                v-model="roleQuery"
                icon="i-lucide-search"
                placeholder="Nach Name, E-Mail, Organisationseinheit, Notiz oder Status suchen …"
                aria-label="Rollenanträge und Admins suchen"
                class="w-full sm:flex-1 sm:min-w-60"
            />
            <USelect
                v-model="roleStateFilter"
                :items="roleStateOptions"
                aria-label="Nach Status filtern"
                class="w-full sm:w-56"
            />
            <div class="flex items-center gap-1 w-full sm:w-auto">
                <USelect
                    v-model="roleSort"
                    :items="ROLE_SORT_OPTIONS"
                    aria-label="Sortieren nach"
                    class="flex-1 sm:w-56"
                />
                <UButton
                    variant="outline"
                    color="neutral"
                    :icon="
                        roleSortDir === 'asc'
                            ? 'i-lucide-arrow-up-narrow-wide'
                            : 'i-lucide-arrow-down-wide-narrow'
                    "
                    :aria-label="roleSortDir === 'asc' ? 'Aufsteigend sortiert' : 'Absteigend sortiert'"
                    @click="roleSortDir = roleSortDir === 'asc' ? 'desc' : 'asc'"
                />
            </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <span>{{ filteredRoleEntries.length }} von {{ allRoleEntries.length }} Einträgen</span>
            <UButton
                v-if="hasRoleFilter"
                size="xs"
                variant="ghost"
                color="neutral"
                icon="i-lucide-x"
                label="Filter zurücksetzen"
                @click="resetRoleFilters"
            />
        </div>

        <div
            v-if="showBulkMail"
            class="flex flex-wrap items-center gap-2"
            :role="confirmMailAll ? 'alert' : undefined"
        >
            <template v-if="confirmMailAll">
                <span class="text-sm">
                    {{ unasked.length }} Wissensspeicher-Admins per Mail um die Bestätigung bitten?
                </span>
                <UButton
                    label="Ja, Mails anfordern"
                    :disabled="busy !== null"
                    :loading="busy?.action === 'mail'"
                    @click="requestBulkMail"
                />
                <UButton
                    label="Abbrechen"
                    variant="ghost"
                    color="neutral"
                    :disabled="busy !== null"
                    @click="confirmMailAll = false"
                />
            </template>
            <UButton
                v-else
                variant="outline"
                color="neutral"
                icon="i-lucide-mails"
                :label="`Alle ${unasked.length} per Mail anfragen`"
                :disabled="busy !== null"
                @click="confirmMailAll = true"
            />
        </div>

        <ul
            v-if="filteredRoleEntries.length"
            class="divide-y divide-default rounded-lg border border-default bg-default"
        >
            <template v-for="entry in filteredRoleEntries" :key="entry.id">
                <AdminRoleRequestCard
                    v-if="entry.kind === 'requested'"
                    :request="entry.request"
                    :group="view.group"
                    :busy="busy?.id === entry.request.id ? (busy.action as RoleDecision) : null"
                    :locked="busy !== null"
                    @decide="(action, extra) => emit('decide', entry.request, action, extra)"
                />
                <AdminPersonRow
                    v-else-if="entry.kind === 'not_in_group'"
                    :name="entry.request.user_name ?? ''"
                    :email="entry.request.user_email ?? ''"
                    :org="entry.request.user_org"
                    color="info"
                    badge-label="Nicht in Gruppe"
                >
                    Erteilt am {{ formatDate(entry.request.updated_at) }}, aber noch nicht in
                    <code>{{ view.group }}</code>. Nach der nächsten Anmeldung erscheint die Person dort; sonst die
                    Entra-Gruppe prüfen.
                </AdminPersonRow>
                <AdminKnowledgeAdminRow
                    v-else-if="entry.kind === 'no_request'"
                    :admin="entry.admin"
                    :busy="busy?.id === entry.admin.id ? (busy.action as KnowledgeAdminAction) : null"
                    :locked="busy !== null"
                    @act="(action, note) => emit('act', entry.admin, action, note)"
                />
                <AdminPersonRow
                    v-else-if="entry.kind === 'active'"
                    :name="entry.admin.name"
                    :email="entry.admin.email"
                    :org="entry.admin.org"
                    color="success"
                    :badge-label="GRANTED_LABEL[entry.admin.granted_kind ?? 'request']"
                >
                    {{ count(entry.admin.knowledge, "Wissensspeicher", "Wissensspeicher") }}
                </AdminPersonRow>
                <AdminRoleRequestCard v-else-if="entry.kind === 'closed'" :request="entry.request" readonly />
            </template>
        </ul>
        <UAlert
            v-else
            color="neutral"
            variant="subtle"
            icon="i-lucide-inbox"
            :title="hasRoleFilter ? 'Keine passenden Einträge gefunden.' : 'Keine Rollenanträge oder Wissensspeicher-Admins.'"
            :actions="
                hasRoleFilter
                    ? [{ label: 'Filter zurücksetzen', variant: 'outline', color: 'neutral', onClick: resetRoleFilters }]
                    : undefined
            "
        />
    </div>
</template>
