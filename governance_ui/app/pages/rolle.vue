<script setup lang="ts">
// Request of the knowledge admin role: the process as steps, the key duties in short, then the full
// rights and duties (DSFA annex 4.1), which the user scrolls through before confirming. The API then
// adds the user to the Entra group (self-service), or DCC does so by hand when that is off or fails. A knowledge admin whose role came before this page confirms the
// same text here once (DCC's confirmation mail links to this page). A knowledge admin without knowledge bases of their
// own can hand the role back here (self-service); with knowledge bases, they delete them first.
import { GovernanceApiError } from "~/services/governanceApi";
import type { Duties } from "~/types/governance";

const api = useGovernance();
const { KNOWLEDGE_ADMIN_DUTIES_URL } = externalLinks();

useHead({ title: "Rolle Wissensspeicher-Admin" });
const { me, load } = useMe();
const { showError, showToast } = useUserFeedback();
const duties = ref<Duties | null>(null);
const accepted = ref(false);
const busy = ref(false);
const loadError = ref("");
const read = ref(false);
const scrollProgress = ref(0);
const textBox = ref<HTMLElement | null>(null);
const showDuties = ref(false);
const confirmingReturn = ref(false);

const ROLE_STEP_DESCRIPTIONS = [
    "Pflichten lesen & absenden",
    "Aufnahme in Entra-Gruppe",
    "Einmalig neu anmelden",
];

// Short version of the duties file (image/site-packages/bebbi_bot_governance/knowledge-admin-duties.md) plus the yearly
// confirmation; keep it in step with the file.
const KEY_DUTIES = [
    { icon: "i-lucide-scale", text: "Du verantwortest die Inhalte und stellst die Rechtsgrundlage im Einzelfall sicher. Die Leitung Deines öffentlichen Organs verantwortet den datenschutzkonformen Einsatz." },
    { icon: "i-lucide-eye-off", text: "Lade Dokumente nach Möglichkeit anonymisiert oder pseudonymisiert hoch." },
    {
        icon: "i-lucide-building-2",
        text: "Kein Datenpool: Nutzen Personen aus mehreren Dienststellen den Wissensspeicher, darf er keine Personendaten enthalten.",
    },
    { icon: "i-lucide-trash-2", text: "Lösche Dokumente mit Personendaten, sobald sie nicht mehr benötigt werden." },
    { icon: "i-lucide-calendar-check", text: "Jeder Wissensspeicher wird deklariert und einmal im Jahr bestätigt." },
    { icon: "i-lucide-flask-conical", text: "Bebbi Bot ist ein Prototyp: keine Garantie für Verfügbarkeit und Richtigkeit." },
];

try {
    duties.value = await api.duties();
} catch (caught: unknown) {
    loadError.value = toError(caught).message;
}

const state = computed(() => roleRequestState(me.value));
const canRequest = computed(() => state.value.step === 0 && !me.value?.return_pending && !!duties.value);
const canReturn = computed(() => !!me.value?.is_knowledge_admin && !me.value.return_pending);
const acknowledge = computed(() => needsAcknowledgement(me.value) && !!duties.value);

/** The checkbox unlocks once the text was scrolled to its end (or fits without scrolling). */
function checkRead(): void {
    const box = textBox.value;
    if (!box) {
        return;
    }
    const scrollable = box.scrollHeight - box.clientHeight;
    if (scrollable <= 8 || box.scrollTop + box.clientHeight >= box.scrollHeight - 8) {
        scrollProgress.value = 100;
        read.value = true;
        return;
    }
    const pct = Math.min(99, Math.round((box.scrollTop / scrollable) * 100));
    scrollProgress.value = Math.max(scrollProgress.value, pct);
}
watch(textBox, () => nextTick(checkRead));

async function submit(): Promise<void> {
    if (!duties.value) {
        return;
    }
    busy.value = true;
    try {
        if (acknowledge.value) {
            await api.acknowledge(duties.value.version);
            showToast("Danke für Deine Bestätigung. Die Hinweise und Pflichten erhältst Du zusätzlich per E-Mail.", "success");
        } else {
            const { request } = await api.requestRole(duties.value.version);
            showToast(
                request.status === "granted"
                    ? "Rolle erteilt. Sie gilt ab Deiner nächsten Anmeldung. Die Hinweise und Pflichten erhältst Du zusätzlich per E-Mail."
                    : "Antrag eingereicht. Die Hinweise und Pflichten erhältst Du zusätzlich per E-Mail.",
                "success",
            );
        }
        await load();
    } catch (caught: unknown) {
        showError(toError(caught));
        await reloadAfterConflict(caught);
    } finally {
        busy.value = false;
    }
}

/** Changed meanwhile (DCC decided, another tab submitted) or gone: show the current state, not a stale one. */
async function reloadAfterConflict(caught: unknown): Promise<void> {
    if (caught instanceof GovernanceApiError && (caught.status === 409 || caught.status === 404)) {
        await load();
    }
}

async function returnRole(): Promise<void> {
    busy.value = true;
    try {
        await api.returnRole();
        showToast("Rolle abgegeben. Sie entfällt mit Deiner nächsten Anmeldung.", "success");
        await load();
    } catch (caught: unknown) {
        showError(toError(caught));
        await reloadAfterConflict(caught);
    } finally {
        busy.value = false;
        confirmingReturn.value = false;
    }
}

async function withdraw(id: string): Promise<void> {
    busy.value = true;
    try {
        const updated = (await api.withdraw(id)).request;
        // In place first: if the reload below fails, the page still shows the withdrawal.
        if (me.value) {
            me.value.requests = me.value.requests.map((r) => (r.id === updated.id ? updated : r));
        }
        showToast("Antrag zurückgezogen.", "success");
        await load();
    } catch (caught: unknown) {
        showError(toError(caught));
        await reloadAfterConflict(caught);
    } finally {
        busy.value = false;
    }
}
</script>

<template>
    <div class="space-y-6 max-w-5xl">
        <UPageHeader
            headline="Berechtigung"
            title="Rolle Wissensspeicher-Admin"
            :ui="{ root: 'py-5 border-b border-default' }"
        >
            <template #description>
                Nur Wissensspeicher-Admins können in Bebbi Bot Wissensspeicher und eigene Modelle erstellen, befüllen
                und freigeben. Die Pflichten der Rolle beschreibt auch die Benutzerdokumentation:
                <ExternalLink
                    :href="KNOWLEDGE_ADMIN_DUTIES_URL"
                    label="Administration von Wissensspeichern und Fachmodellen"
                />.
            </template>
        </UPageHeader>

        <StepIndicator
            :steps="ROLE_STEPS"
            :descriptions="ROLE_STEP_DESCRIPTIONS"
            :done-steps="ROLE_STEPS_DONE"
            :current="state.step"
        />

        <UAlert
            v-if="me?.return_pending"
            color="info"
            variant="subtle"
            icon="i-lucide-log-out"
            :title="state.title"
            :description="state.next"
            :actions="[{ label: 'Abmelden und neu anmelden', icon: 'i-lucide-log-in', onClick: () => signInAgain('/rolle') }]"
        />
        <UAlert
            v-else-if="acknowledge"
            color="warning"
            variant="subtle"
            icon="i-lucide-clipboard-check"
            title="Du hast die Rolle Wissensspeicher-Admin. Bitte bestätige die Hinweise und Pflichten."
            description="Lies sie unten bis zum Ende und bestätige, dass Du sie kennst und einhältst. Das ist nur einmal nötig."
        />
        <UAlert
            v-else-if="me?.is_knowledge_admin"
            color="success"
            variant="subtle"
            icon="i-lucide-badge-check"
            title="Du hast die Rolle Wissensspeicher-Admin."
        />
        <UAlert
            v-else-if="me?.is_admin"
            color="success"
            variant="subtle"
            icon="i-lucide-badge-check"
            title="Als Admin hast Du alle Rechte eines Wissensspeicher-Admins."
            description="Ein Antrag ist nicht nötig."
        />
        <UAlert
            v-else-if="state.waiting"
            color="info"
            variant="subtle"
            icon="i-lucide-hourglass"
            :title="state.title"
            :description="state.next"
            :actions="
                state.step === LOGIN_STEP
                    ? [{ label: 'Abmelden und neu anmelden', icon: 'i-lucide-log-in', onClick: () => signInAgain('/rolle') }]
                    : undefined
            "
        />

        <RoleRequestList v-if="me?.requests.length" :requests="me.requests" :busy="busy" @withdraw="withdraw" />

        <!-- Knowledge admins keep the text they accepted at hand (it is also in their mail); admins read it too. -->
        <section v-if="(me?.is_knowledge_admin || me?.is_admin) && !acknowledge && duties" class="space-y-3" aria-labelledby="own-duties">
            <UButton
                variant="link"
                color="neutral"
                class="px-0 text-base font-semibold"
                :icon="showDuties ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
                :aria-expanded="showDuties"
                @click="showDuties = !showDuties"
            >
                <span id="own-duties">Deine Hinweise und Pflichten als Wissensspeicher-Admin</span>
            </UButton>
            <UCard v-if="showDuties">
                <DutiesText :markdown="duties.markdown" />
            </UCard>
        </section>

        <section v-if="canReturn" aria-labelledby="return-role">
            <UCard>
                <template #header>
                    <h2 id="return-role" class="font-semibold text-highlighted">Rolle abgeben</h2>
                </template>
                <div class="space-y-3 text-sm">
                    <p>
                        Brauchst Du die Rolle nicht mehr, gibst Du sie hier ab. Sie entfällt mit Deiner nächsten Anmeldung
                        bei Bebbi Bot. Später kannst Du sie wieder beantragen.
                    </p>
                    <p v-if="!me?.self_service" class="text-muted">
                        Um die Rolle abzugeben, schreibe an
                        <ExternalLink :href="`mailto:${DCC_MAIL}`" :label="DCC_MAIL" />.
                    </p>
                    <UAlert
                        v-else-if="(me?.owned_knowledge ?? 0) > 0"
                        color="warning"
                        variant="subtle"
                        icon="i-lucide-database"
                        :title="
                            me?.owned_knowledge === 1
                                ? 'Du besitzt noch einen Wissensspeicher.'
                                : `Du besitzt noch ${me?.owned_knowledge} Wissensspeicher.`
                        "
                        description="Lösche Deine Wissensspeicher zuerst in Bebbi Bot. Danach kannst Du die Rolle hier abgeben."
                        :actions="[{ label: 'Meine Wissensspeicher', icon: 'i-lucide-database', to: '/wissensspeicher' }]"
                    />
                    <div v-else-if="confirmingReturn" class="flex flex-wrap items-center gap-2" role="alert">
                        <span>Rolle wirklich abgeben?</span>
                        <UButton
                            size="sm"
                            color="error"
                            label="Ja, Rolle abgeben"
                            :loading="busy"
                            :disabled="busy"
                            @click="returnRole"
                        />
                        <UButton
                            size="sm"
                            color="neutral"
                            variant="ghost"
                            label="Abbrechen"
                            :disabled="busy"
                            @click="confirmingReturn = false"
                        />
                    </div>
                    <UButton
                        v-else
                        color="error"
                        variant="outline"
                        icon="i-lucide-log-out"
                        label="Rolle abgeben"
                        :disabled="busy"
                        @click="confirmingReturn = true"
                    />
                </div>
            </UCard>
        </section>

        <LoadError v-if="loadError" :message="loadError" />
        <template v-else-if="(canRequest || acknowledge) && duties">
            <section class="space-y-3" aria-labelledby="key-duties">
                <h2 id="key-duties" class="text-lg font-semibold text-highlighted">Das Wichtigste in Kürze</h2>
                <ul class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    <li
                        v-for="duty in KEY_DUTIES"
                        :key="duty.icon"
                        class="flex items-start gap-3 rounded-lg border border-default bg-default p-4"
                    >
                        <span class="inline-grid place-items-center size-8 rounded-lg bg-primary/10 text-primary shrink-0">
                            <UIcon :name="duty.icon" class="size-4" />
                        </span>
                        <span class="text-sm leading-relaxed text-highlighted">{{ duty.text }}</span>
                    </li>
                </ul>
                <p class="text-sm text-muted">
                    <template v-if="acknowledge">Die Hinweise und Pflichten erhältst Du nach der Bestätigung auch per E-Mail.</template>
                    <template v-else-if="me?.self_service">
                        Mit dem Absenden erhältst Du die Rolle. Sie gilt ab Deiner nächsten Anmeldung. Die Hinweise und
                        Pflichten erhältst Du nach dem Antrag auch per E-Mail.
                    </template>
                    <template v-else>
                        Das DCC prüft Deinen Antrag und erteilt Dir die Rolle. Die Hinweise und Pflichten erhältst Du nach dem
                        Antrag auch per E-Mail.
                    </template>
                </p>
            </section>

            <section aria-labelledby="full-duties">
                <UCard>
                    <template #header>
                        <div class="flex flex-wrap items-center justify-between gap-4">
                            <div class="flex flex-wrap items-center gap-2">
                                <h2 id="full-duties" class="text-base font-semibold text-highlighted">
                                    Hinweise und Pflichten
                                </h2>
                                <UBadge color="neutral" variant="soft" size="sm">
                                    Version {{ duties.version }}
                                </UBadge>
                            </div>
                            <div class="flex items-center gap-3 min-w-44">
                                <UProgress
                                    v-model="scrollProgress"
                                    :max="100"
                                    :color="read ? 'success' : 'primary'"
                                    size="sm"
                                    class="w-28"
                                />
                                <span
                                    class="text-xs font-medium whitespace-nowrap"
                                    :class="read ? 'text-success' : 'text-muted'"
                                >
                                    {{ read ? "Vollständig gelesen" : `${scrollProgress}% gelesen` }}
                                </span>
                            </div>
                        </div>
                    </template>

                    <section
                        ref="textBox"
                        class="h-[55vh] min-h-72 overflow-y-auto pr-2"
                        aria-label="Hinweise und Pflichten, vollständiger Text"
                        @scroll.passive="checkRead"
                    >
                        <DutiesText :markdown="duties.markdown" />
                    </section>

                    <template #footer>
                        <div class="space-y-4">
                            <p v-if="!read" class="text-sm text-muted flex items-center gap-2">
                                <UIcon name="i-lucide-arrow-down" class="size-4" />
                                Bitte lies die Hinweise bis zum Ende, um die Bestätigung freizuschalten.
                            </p>
                            <UCheckbox
                                v-model="accepted"
                                variant="card"
                                :disabled="!read"
                                label="Ich habe die Hinweise gelesen und verstanden und verpflichte mich, sie als Wissensspeicher-Admin einzuhalten."
                            />
                            <div>
                                <UButton
                                    :disabled="!accepted || !read"
                                    :loading="busy"
                                    icon="i-lucide-send"
                                    :label="acknowledge ? 'Kenntnisnahme bestätigen' : 'Rolle beantragen'"
                                    @click="submit"
                                />
                            </div>
                        </div>
                    </template>
                </UCard>
            </section>
        </template>
    </div>
</template>
