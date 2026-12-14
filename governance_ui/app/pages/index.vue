<script setup lang="ts">
// Start page: open tasks when any wait on the user (or DCC), followed by navigation cards into
// the directory, own knowledge bases, role status/request, and administration. Reminder mails link here.
import type { KnowledgeItem } from "~/types/governance";

const api = useGovernance();
const { KNOWLEDGE_ADMIN_DUTIES_URL, USER_DOCS_URL } = externalLinks();
const { me } = useMe();
const items = ref<KnowledgeItem[]>([]);
const loadError = ref("");
// The number of visible entries comes with /me; the directory itself loads only on its own page.
const directoryCount = computed(() => me.value?.directory_count ?? null);

// Owners only: most people have no knowledge base, so they skip this call.
if (me.value?.owned_knowledge || me.value?.is_knowledge_admin) {
    try {
        items.value = (await api.myKnowledge()).items;
    } catch (caught: unknown) {
        loadError.value = toError(caught).message;
    }
}

const tasks = computed(() => items.value.filter(needsAction).sort(byUrgency));
const request = computed(() => roleRequestState(me.value));
const name = computed(() => greetingName(me.value));
// A knowledge admin whose role came before this page confirms the duties once.
const acknowledge = computed(() => needsAcknowledgement(me.value));

// "Was ansteht" says what it lists: only what this person has (knowledge bases, a role request, DCC's queue).
const tasksIntro = computed(() => {
    const parts: string[] = [];
    if (items.value.length || me.value?.is_knowledge_admin) {
        parts.push("Wissensspeicher, die Du deklarieren oder jährlich bestätigen musst");
    }
    if (request.value.waiting) {
        parts.push("der Stand Deines Rollenantrags");
    }
    if (me.value?.is_admin) {
        parts.push("Rollenanträge, die auf das DCC warten");
    }
    return parts.length ? `Hier erscheinen ${parts.join(", ").replace(/, ([^,]*)$/, " und $1")}.` : "";
});

const openTaskCount = computed(
    () => tasks.value.length + (acknowledge.value ? 1 : 0) + (request.value.waiting ? 1 : 0) + (me.value?.open_requests ? 1 : 0),
);

const roleBadge = computed(() => {
    if (me.value?.is_admin) {
        return { label: "Admin", color: "primary" as const };
    }
    if (me.value?.is_knowledge_admin) {
        return { label: "Wissensspeicher-Admin", color: "success" as const };
    }
    return { label: "Standardrolle", color: "neutral" as const };
});

const roleRequestBadge = computed(() => {
    if (acknowledge.value) {
        return { label: "Pflichten offen", color: "warning" as const };
    }
    if (request.value.waiting) {
        return {
            label: request.value.step === LOGIN_STEP ? "Neu anmelden" : "Antrag in Prüfung",
            color: "info" as const,
        };
    }
    const latest = me.value?.requests[0];
    if (!me.value?.is_admin && !me.value?.is_knowledge_admin && latest) {
        return ROLE_REQUEST_STATUS[latest.status];
    }
    return null;
});

const roleSummary = computed(() => {
    if (me.value?.is_admin) {
        return "Aktuelle Rolle: Admin. Du hast alle Rechte eines Wissensspeicher-Admins; kein Antrag nötig.";
    }
    if (me.value?.return_pending) {
        return "Aktuelle Rolle: Wissensspeicher-Admin, abgegeben. Sie entfällt mit Deiner nächsten Anmeldung.";
    }
    if (me.value?.is_knowledge_admin) {
        return acknowledge.value
            ? "Aktuelle Rolle: Wissensspeicher-Admin. Bitte bestätige noch einmalig die Hinweise und Pflichten."
            : "Aktuelle Rolle: Wissensspeicher-Admin. Antrag bewilligt und Pflichten bestätigt.";
    }
    if (request.value.waiting) {
        return request.value.step === LOGIN_STEP
            ? "Aktuelle Rolle: Standardrolle. Dein Antrag auf Wissensspeicher-Admin wurde bewilligt – bitte neu anmelden."
            : "Aktuelle Rolle: Standardrolle. Dein Antrag auf Wissensspeicher-Admin liegt beim DCC zur Prüfung.";
    }
    const latest = me.value?.requests[0];
    if (latest?.status === "rejected") {
        return "Aktuelle Rolle: Standardrolle. Dein letzter Antrag wurde abgelehnt – Du kannst einen neuen Antrag stellen.";
    }
    if (latest?.status === "withdrawn") {
        return "Aktuelle Rolle: Standardrolle. Dein letzter Antrag wurde zurückgezogen – Du kannst die Rolle hier beantragen.";
    }
    return "Aktuelle Rolle: Standardrolle. Kein offener Antrag – hier kannst Du die Rolle Wissensspeicher-Admin beantragen.";
});

useHead({ title: "Übersicht" });
</script>

<template>
    <div class="space-y-6">
        <UPageHeader
            :headline="me?.org_label || 'Kanton Basel-Stadt'"
            :title="`Hallo${name ? ` ${name}` : ''}`"
            :ui="{ root: 'py-5 border-b border-default' }"
        >
            <template #description>
                Im Bebbi Bot Governance Manager findest Du im Verzeichnis alle für Dich sichtbaren Wissensspeicher und
                kannst Zugang anfragen.
                <template v-if="me?.is_knowledge_admin">
                    Als Wissensspeicher-Admin deklarierst Du hier Deine Wissensspeicher und bestätigst jährlich, dass sie
                    noch benötigt werden.
                </template>
                <template v-else-if="!me?.is_admin">Zudem kannst Du die Rolle Wissensspeicher-Admin beantragen.</template>
            </template>
            <template #links>
                <UButton
                    :href="KNOWLEDGE_ADMIN_DUTIES_URL"
                    external
                    target="_blank"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    trailing-icon="i-lucide-external-link"
                    label="Pflichten als Wissensspeicher-Admin"
                />
                <UButton
                    :href="USER_DOCS_URL"
                    external
                    target="_blank"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    trailing-icon="i-lucide-external-link"
                    label="Dokumentation"
                />
            </template>
        </UPageHeader>

        <!-- A granted role also needs the new login: then the role row carries the button for both. -->
        <OrgUnitHint v-if="me && !me.org_path.length && request.step !== LOGIN_STEP" />

        <UCard v-if="loadError || openTaskCount > 0" :ui="{ body: 'p-0 sm:p-0' }" aria-labelledby="tasks">
            <template #header>
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h2 id="tasks" class="text-base font-semibold">Was ansteht</h2>
                        <p v-if="tasksIntro" class="text-xs text-muted mt-0.5">{{ tasksIntro }}</p>
                    </div>
                    <UBadge
                        v-if="!loadError && openTaskCount"
                        color="warning"
                        variant="subtle"
                        :label="`${openTaskCount} ${openTaskCount === 1 ? 'offener Punkt' : 'offene Punkte'}`"
                    />
                </div>
            </template>

            <div v-if="loadError" class="p-4 sm:p-6">
                <LoadError :message="loadError" />
            </div>
            <ul v-else class="divide-y divide-default">
                <li
                    v-if="acknowledge"
                    class="flex flex-wrap items-center justify-between gap-3 p-4 border-l-4 border-l-warning"
                >
                    <div class="min-w-0">
                        <div class="flex flex-wrap items-center gap-2">
                            <UBadge color="warning" variant="subtle" label="Rolle" />
                            <span class="font-medium">Pflichten als Wissensspeicher-Admin bestätigen</span>
                        </div>
                        <div class="text-sm text-muted mt-0.5">
                            Du hast die Rolle, aber noch nicht bestätigt, dass Du die Hinweise und Pflichten kennst.
                        </div>
                    </div>
                    <UButton to="/rolle" label="Bestätigen" />
                </li>
                <li
                    v-for="item in tasks"
                    :key="item.id"
                    class="flex flex-wrap items-center justify-between gap-3 p-4 border-l-4"
                    :class="item.status === 'overdue' ? 'border-l-error' : 'border-l-warning'"
                >
                    <div class="min-w-0">
                        <div class="flex flex-wrap items-center gap-2">
                            <StatusBadge kind="knowledge" :status="item.status" />
                            <span class="font-medium">{{ item.name }}</span>
                        </div>
                        <div class="text-sm text-muted mt-0.5">{{ dueShort(item) }}</div>
                    </div>
                    <UButton :to="`/wissensspeicher/${item.id}`" :label="actionLabel(item)" />
                </li>
                <li
                    v-if="request.waiting"
                    class="flex flex-wrap items-center justify-between gap-3 p-4 border-l-4 border-l-info"
                >
                    <div class="min-w-0">
                        <div class="flex flex-wrap items-center gap-2">
                            <UBadge color="info" variant="subtle" label="Rollenantrag" />
                            <span class="font-medium">{{ request.title }}</span>
                        </div>
                        <div class="text-sm text-muted mt-0.5">
                            {{ request.next }}
                            <template v-if="request.step === LOGIN_STEP && !me?.org_path.length">
                                Dabei wird auch Deine Organisationseinheit übernommen.
                            </template>
                        </div>
                    </div>
                    <UButton
                        v-if="request.step === LOGIN_STEP"
                        icon="i-lucide-log-in"
                        label="Abmelden und neu anmelden"
                        @click="signInAgain('/')"
                    />
                    <UButton v-else to="/rolle" variant="outline" color="neutral" label="Details" />
                </li>
                <li
                    v-if="me?.open_requests"
                    class="flex flex-wrap items-center justify-between gap-3 p-4 border-l-4 border-l-primary"
                >
                    <div class="min-w-0">
                        <div class="flex flex-wrap items-center gap-2">
                            <UBadge color="primary" variant="subtle" label="DCC" />
                            <span class="font-medium">
                                {{ me.open_requests }} {{ me.open_requests === 1 ? "Rollenantrag wartet" : "Rollenanträge warten" }}
                                auf das DCC
                            </span>
                        </div>
                    </div>
                    <UButton to="/admin" variant="outline" color="neutral" label="Administration" />
                </li>
            </ul>
        </UCard>

        <section class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Weiter">
            <NuxtLink
                to="/verzeichnis"
                class="group rounded-lg border border-default bg-default p-5 flex flex-col gap-3 hover:border-primary/50 hover:bg-elevated/40 transition"
            >
                <div class="flex items-center justify-between gap-2">
                    <span class="inline-grid place-items-center size-9 rounded-lg bg-primary/10 text-primary">
                        <UIcon name="i-lucide-library" class="size-5" />
                    </span>
                    <UBadge
                        v-if="directoryCount !== null"
                        color="neutral"
                        variant="subtle"
                        :label="count(directoryCount, 'Eintrag', 'Einträge')"
                    />
                </div>
                <div>
                    <div class="font-semibold">Verzeichnis der Wissensspeicher</div>
                    <p class="text-sm text-muted mt-1">
                        Nach Departement und Dienststelle geordnet: wer welches Wissen pflegt und wen Du für den Zugang
                        anfragst.
                    </p>
                </div>
            </NuxtLink>
            <NuxtLink
                v-if="items.length || me?.is_knowledge_admin"
                to="/wissensspeicher"
                class="group rounded-lg border border-default bg-default p-5 flex flex-col gap-3 hover:border-primary/50 hover:bg-elevated/40 transition"
            >
                <div class="flex items-center justify-between gap-2">
                    <span class="inline-grid place-items-center size-9 rounded-lg bg-primary/10 text-primary">
                        <UIcon name="i-lucide-database" class="size-5" />
                    </span>
                    <UBadge
                        v-if="tasks.length"
                        color="warning"
                        variant="subtle"
                        :label="`${tasks.length} offen`"
                    />
                </div>
                <div>
                    <div class="font-semibold">Meine Wissensspeicher</div>
                    <p class="text-sm text-muted mt-1">
                        <template v-if="items.length">
                            {{ items.length }} Wissensspeicher, davon {{ tasks.length }} mit offenen Angaben.
                        </template>
                        <template v-else>Noch keine eigenen Wissensspeicher erstellt.</template>
                    </p>
                </div>
            </NuxtLink>
            <NuxtLink
                to="/rolle"
                class="group rounded-lg border border-default bg-default p-5 flex flex-col gap-3 hover:border-primary/50 hover:bg-elevated/40 transition"
            >
                <div class="flex items-center justify-between gap-2">
                    <span class="inline-grid place-items-center size-9 rounded-lg bg-primary/10 text-primary">
                        <UIcon name="i-lucide-user-check" class="size-5" />
                    </span>
                    <div class="flex flex-wrap items-center justify-end gap-1.5">
                        <UBadge :color="roleBadge.color" variant="subtle" :label="roleBadge.label" />
                        <UBadge
                            v-if="roleRequestBadge"
                            :color="roleRequestBadge.color"
                            variant="subtle"
                            :label="roleRequestBadge.label"
                        />
                    </div>
                </div>
                <div>
                    <div class="font-semibold">Rolle</div>
                    <p class="text-sm text-muted mt-1">
                        {{ roleSummary }}
                    </p>
                </div>
            </NuxtLink>
            <NuxtLink
                v-if="me?.is_admin"
                to="/admin"
                class="group rounded-lg border border-default bg-default p-5 flex flex-col gap-3 hover:border-primary/50 hover:bg-elevated/40 transition"
            >
                <div class="flex items-center justify-between gap-2">
                    <span class="inline-grid place-items-center size-9 rounded-lg bg-primary/10 text-primary">
                        <UIcon name="i-lucide-shield" class="size-5" />
                    </span>
                    <UBadge
                        v-if="me.open_requests"
                        color="primary"
                        variant="subtle"
                        :label="count(me.open_requests, 'Antrag', 'Anträge')"
                    />
                </div>
                <div>
                    <div class="font-semibold">Administration (DCC)</div>
                    <p class="text-sm text-muted mt-1">
                        Rollenanträge prüfen, Pflichten nachverfolgen und kantonale Wissensspeicher überwachen.
                    </p>
                </div>
            </NuxtLink>
        </section>
    </div>
</template>
