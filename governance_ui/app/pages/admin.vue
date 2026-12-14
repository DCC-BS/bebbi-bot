<script setup lang="ts">
// DCC view (Open WebUI admins): two unified tabs — Rollenanträge (requests + knowledge admins,
// with state counters, search, filtering and sorting) and Wissensspeicher (state counters +
// searchable/filterable/sortable table). Overdue confirmations are only reported here and by mail;
// nothing is unshared.
import { GovernanceApiError } from "~/services/governanceApi";
import type {
    AdminView,
    KnowledgeAdmin,
    KnowledgeAdminAction,
    RoleDecision,
    RoleRequest,
} from "~/types/governance";

const api = useGovernance();

useHead({ title: "Administration" });
const { me } = useMe();
const { showError, showToast } = useUserFeedback();
const view = ref<AdminView | null>(null);
const loadError = ref("");
const busy = ref<{ id: string; action: RoleDecision | KnowledgeAdminAction } | null>(null);

const roleTasks = computed(() => groupRoleTasks(view.value));
const openRequests = computed(() => roleTasks.value.requested.length);
const roleAttentionCount = computed(
    () =>
        roleTasks.value.requested.length +
        roleTasks.value.not_in_group.length +
        roleTasks.value.no_request.length,
);

const tabs = computed(() => [
    {
        label: roleAttentionCount.value ? `Rollenanträge (${roleAttentionCount.value} offen)` : "Rollenanträge",
        slot: "roles" as const,
        icon: "i-lucide-user-check",
    },
    {
        label: `Wissensspeicher (${view.value?.knowledge.length ?? 0})`,
        slot: "knowledge" as const,
        icon: "i-lucide-database",
    },
]);

/** The menu badge counts the same open requests as this view. */
function syncBadge(): void {
    if (me.value && view.value) {
        me.value.open_requests = openRequests.value;
    }
}

/** The first load's error replaces the page; a later reload that fails keeps the view and says so. */
async function load(): Promise<void> {
    try {
        view.value = await api.admin();
        loadError.value = "";
        syncBadge();
    } catch (caught: unknown) {
        if (view.value) {
            showError(toError(caught));
        } else {
            loadError.value = toError(caught).message;
        }
    }
}

// After the computed values above: load() reads openRequests for the menu badge.
if (me.value?.is_admin) {
    await load();
}

/** Record an earlier grant of a knowledge admin, or ask for the confirmation mail; the answer is the new view. */
async function act(admin: KnowledgeAdmin, action: KnowledgeAdminAction, note?: string): Promise<boolean> {
    if (busy.value) {
        return false;
    }
    busy.value = { id: admin.id, action };
    try {
        view.value = await api.knowledgeAdmin(admin.id, action, note);
        return true;
    } catch (caught: unknown) {
        if (caught instanceof GovernanceApiError && (caught.status === 409 || caught.status === 404)) {
            showToast(caught.message, "warning");
            await load();
        } else {
            showError(toError(caught));
        }
        return false;
    } finally {
        busy.value = null;
        syncBadge();
    }
}

/** Whether the confirmation mail went out right away; otherwise the janitor sends it on its next run. */
function mailSent(admin: KnowledgeAdmin): boolean {
    return view.value?.knowledge_admins.find((m) => m.id === admin.id)?.ack_mail?.state === "sent";
}

async function actOne(admin: KnowledgeAdmin, action: KnowledgeAdminAction, note?: string): Promise<void> {
    if (!(await act(admin, action, note))) {
        return;
    }
    if (action === "record") {
        showToast("Als gültig erfasst.", "success");
    } else if (mailSent(admin)) {
        showToast("Mail versendet.", "success");
    } else {
        showToast("Mail angefordert. Sie wird im nächsten nächtlichen Lauf versendet.", "success");
    }
}

/** One request per person: the server checks each against the group and its pending mails. */
async function mailAll(admins: KnowledgeAdmin[]): Promise<void> {
    let sent = 0;
    let queued = 0;
    for (const admin of admins) {
        if (!(await act(admin, "mail"))) {
            break;
        }
        if (mailSent(admin)) {
            sent++;
        } else {
            queued++;
        }
    }
    const parts = [];
    if (sent) {
        parts.push(`${sent} ${sent === 1 ? "Mail" : "Mails"} versendet.`);
    }
    if (queued) {
        parts.push(
            `${queued} ${queued === 1 ? "Mail wird" : "Mails werden"} im nächsten nächtlichen Lauf versendet.`,
        );
    }
    if (parts.length) {
        showToast(parts.join(" "), "success");
    }
}

async function decide(request: RoleRequest, action: RoleDecision, extra: { note?: string }): Promise<void> {
    if (busy.value) {
        return; // one decision at a time; every card is locked while one runs
    }
    busy.value = { id: request.id, action };
    try {
        // The answer is the updated request: put it in place instead of reloading the whole view.
        const updated = (await api.decide(request.id, request.status, action, extra)).request;
        if (view.value) {
            view.value.requests = view.value.requests.map((r) => (r.id === updated.id ? updated : r));
        }
        showToast("Antrag aktualisiert", "success");
    } catch (caught: unknown) {
        // Changed meanwhile (another DCC member decided) or gone: show the current state, not a stale card.
        if (caught instanceof GovernanceApiError && (caught.status === 409 || caught.status === 404)) {
            showToast("Der Antrag wurde inzwischen geändert. Die Anzeige zeigt jetzt den aktuellen Stand.", "warning");
            await load();
        } else {
            showError(toError(caught));
        }
    } finally {
        busy.value = null;
        syncBadge();
    }
}
</script>

<template>
    <div class="space-y-6">
        <UPageHeader
            :headline="view ? `DCC-Steuerung · Entra-Gruppe: ${view.group}` : 'DCC-Steuerung'"
            title="Administration"
            description="Offene Rollenanträge, Wissensspeicher-Admins und kantonale Wissensspeicher auf einen Blick."
            :ui="{ root: 'py-5 border-b border-default' }"
        />
        <UAlert v-if="!me?.is_admin" color="error" variant="subtle" title="Nur für Admins." />
        <LoadError v-else-if="loadError" :message="loadError" />

        <template v-else-if="view">
            <!-- Keep hidden tabs mounted: filters and search inputs survive a tab switch. -->
            <UTabs :items="tabs" variant="link" class="w-full" :unmount-on-hide="false">
                <template #roles>
                    <AdminRolesTab
                        :view="view"
                        :tasks="roleTasks"
                        :busy="busy"
                        @decide="decide"
                        @act="actOne"
                        @mail-all="mailAll"
                    />
                </template>

                <template #knowledge>
                    <AdminKnowledgeTable :items="view.knowledge" class="pt-4" />
                </template>
            </UTabs>
        </template>
    </div>
</template>
