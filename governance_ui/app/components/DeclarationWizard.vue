<script setup lang="ts">
// Declaration of one knowledge base in four steps, with the directory entry as others will see it
// next to the form. Also used to change a declaration at the yearly confirmation (prefilled; the last
// step then asks the review questions). The server checks the same rules
// (bebbi_bot_governance/org.py validate_declaration); the steps only guide.
import type { DeclarationForm, KnowledgeItem, ScopeOption } from "~/types/governance";

const props = defineProps<{
    item: KnowledgeItem;
    scopeOptions: ScopeOption[];
    isAdmin: boolean;
    /** DCC changes someone else's declaration: no review questions, the confirmation stays. */
    correction?: boolean;
    saving: boolean;
    error: string;
}>();
const emit = defineEmits<{ submit: [form: DeclarationForm]; cancel: [] }>();
const { DSB_DSFA_URL, DSB_MAIL, IDG_URL, DATENKATALOG_URL } = externalLinks();

const {
    declaration,
    renewal,
    outdated,
    step,
    state,
    personalDataAnswer,
    scopeItems,
    selectedScope,
    problem,
    next: advance,
    back,
    preview,
} = useDeclarationForm(props, (form) => emit("submit", form));

const contactTags = computed<string[]>({
    get: () => contactAddresses(state.contact),
    set: (tags: string[]) => {
        state.contact = tags
            .map((tag) => String(tag).trim())
            .filter(Boolean)
            .join(", ");
    },
});
const contactTagsRef = ref<{ inputRef: HTMLInputElement | null } | null>(null);

function flushPendingContact(): void {
    const el = contactTagsRef.value?.inputRef;
    const raw = el?.value.trim() ?? "";
    if (!raw) {
        return;
    }
    const added = contactAddresses(raw);
    if (added.length) {
        state.contact = [...contactTags.value, ...added].join(", ");
    }
    if (el) {
        el.value = "";
    }
}

function next(): void {
    advance(flushPendingContact);
}
</script>

<template>
    <div class="space-y-6">
        <StepIndicator
            :steps="DECLARATION_STEPS"
            :descriptions="DECLARATION_STEP_DESCRIPTIONS"
            :current="step"
            clickable
            @select="(i) => (step = i)"
        />

        <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_340px]">
            <form class="min-w-0" novalidate @submit.prevent="next">
                <UCard>
                    <template #header>
                        <div class="flex items-center justify-between gap-2">
                            <div>
                                <p class="text-xs font-medium uppercase tracking-wide text-muted">
                                    Schritt {{ step + 1 }} von {{ DECLARATION_STEPS.length }}
                                </p>
                                <h2 class="text-base font-semibold text-highlighted">{{ DECLARATION_STEPS[step] }}</h2>
                            </div>
                        </div>
                    </template>

                    <div class="space-y-5">
                        <template v-if="step === 0">
                            <UFormField
                                label="Zweck"
                                description="Wofür wird der Wissensspeicher eingesetzt?"
                                required
                                :error="problem('purpose')"
                            >
                                <UTextarea
                                    v-model="state.purpose"
                                    :rows="3"
                                    :maxlength="TEXT_LIMITS.purpose"
                                    class="w-full"
                                />
                            </UFormField>
                            <UFormField
                                label="Kontakt"
                                :description="`E-Mail-Adressen der verantwortlichen Personen oder Stelle (${CONTACT_HINT}). Mit Enter, Tab oder Komma bestätigen. «Zugang anfragen» im Verzeichnis schreibt an diese Adressen.`"
                                required
                                :error="problem('contact')"
                            >
                                <UInputTags
                                    ref="contactTagsRef"
                                    v-model="contactTags"
                                    :delimiter="/[\s,;]+/"
                                    :add-on-blur="true"
                                    :add-on-tab="true"
                                    :add-on-paste="true"
                                    :max-length="EMAIL_MAX_LENGTH"
                                    placeholder="vorname.name@bs.ch"
                                    class="w-full"
                                />
                            </UFormField>
                        </template>

                        <template v-else-if="step === 1">
                            <UFormField :error="problem('personal_data')">
                                <URadioGroup
                                    v-model="personalDataAnswer"
                                    legend="Enthält der Wissensspeicher Personendaten?"
                                    orientation="horizontal"
                                    variant="card"
                                    required
                                    :items="[
                                        {
                                            label: 'Nein',
                                            value: 'no',
                                            description: 'Nur Sach- oder anonymisierte Daten',
                                        },
                                        {
                                            label: 'Ja',
                                            value: 'yes',
                                            description: 'Personenbezogene Daten (DSFA nötig)',
                                        },
                                    ]"
                                />
                            </UFormField>
                            <UAlert
                                v-if="state.personal_data"
                                color="warning"
                                variant="subtle"
                                icon="i-lucide-lock"
                                title="Datenschutz-Folgenabschätzung (DSFA) nötig"
                            >
                                <template #description>
                                    <p>
                                        Eine Datenschutz-Folgenabschätzung (DSFA) muss nach
                                        <ExternalLink :href="IDG_URL" label="§ 12a IDG" /> ausgefüllt und im Rahmen
                                        einer Vorabkonsultation geprüft werden. Melde Dich mit der ausgefüllten DSFA
                                        beim Team der Datenschutzbeauftragten unter
                                        <ExternalLink :href="`mailto:${DSB_MAIL}`" :label="DSB_MAIL" />. Informationen
                                        und Formular:
                                        <ExternalLink :href="DSB_DSFA_URL" label="Datenschutz-Folgenabschätzung (DSFA)" />.
                                    </p>
                                    <p class="mt-2">
                                        Zudem darf der Wissensspeicher nur innerhalb eines öffentlichen Organs gepflegt
                                        und genutzt werden (Datenpool-Verbot). Lade Dokumente nach Möglichkeit
                                        anonymisiert hoch.
                                    </p>
                                </template>
                            </UAlert>
                            <UFormField
                                v-if="state.personal_data"
                                label="Ablage der DSFA"
                                description="Link oder Ablageort der ausgefüllten DSFA, damit das DCC sie bei Rückfragen findet."
                                required
                                :error="problem('dsfa_ref')"
                            >
                                <UInput v-model="state.dsfa_ref" :maxlength="TEXT_LIMITS.dsfa_ref" class="w-full" />
                            </UFormField>
                            <UFormField v-if="state.personal_data" :error="problem('dsfa_submitted')">
                                <UCheckbox
                                    v-model="state.dsfa_submitted"
                                    variant="card"
                                    label="Ich bestätige, dass ich eine DSFA ausgefüllt und der Datenschutzbeauftragten im Rahmen einer Vorabkonsultation vorgelegt habe."
                                    required
                                />
                            </UFormField>
                            <UFormField :error="problem('swa_done')">
                                <template #description>
                                    Die Schwellwertanalyse (SWA) ist für jeden Wissensspeicher auszufüllen. Weitere
                                    Informationen zur Schwellwertanalyse sowie das Formular findest Du hier:
                                    <ExternalLink
                                        :href="DSB_DSFA_URL"
                                        label="Datenschutzbeauftragte, Informationen für öffentliche Organe"
                                    />. Bei Fragen zur Schwellwertanalyse steht Dir das Team der Datenschutzbeauftragten
                                    unter <ExternalLink :href="`mailto:${DSB_MAIL}`" :label="DSB_MAIL" /> zur
                                    Verfügung.
                                </template>
                                <UCheckbox
                                    v-model="state.swa_done"
                                    variant="card"
                                    label="Die Schwellwertanalyse (SWA) ist ausgefüllt, von der Dienststellenleitung unterzeichnet und abgelegt."
                                    required
                                />
                            </UFormField>
                        </template>

                        <template v-else-if="step === 2">
                            <UAlert
                                v-if="outdated && !isAdmin && declaration"
                                color="warning"
                                variant="subtle"
                                icon="i-lucide-building-2"
                                :title="`Bisherige Sichtbarkeit: ${scopeLabel(declaration.scope)}`"
                                description="Sie liegt nicht mehr in Deiner Organisationseinheit. Bitte wähle die Sichtbarkeit neu."
                            />
                            <UFormField
                                label="Sichtbarkeit im Verzeichnis"
                                description="Jeder Wissensspeicher steht im Verzeichnis. Du wählst, bis zu welcher Ebene der Eintrag sichtbar ist. Den Zugriff auf die Inhalte gibst Du weiterhin in Bebbi Bot frei."
                                :error="problem('scope')"
                            >
                                <URadioGroup v-model="state.scope" :items="scopeItems" variant="card" />
                            </UFormField>
                            <UAlert color="info" variant="subtle" icon="i-lucide-book-open">
                                <template #description>
                                    Der Wissensspeicher und seine Kontaktpersonen werden zudem im
                                    <ExternalLink :href="DATENKATALOG_URL" label="Kantonalen Datenkatalog" /> aufgeführt.
                                </template>
                            </UAlert>
                        </template>

                        <template v-else>
                            <UFormField
                                label="Bestätigung der Dienststellenleitung"
                                description="Name der Dienststellenleitung, die den Wissensspeicher bewilligt hat, sowie Bewilligungsdatum"
                                required
                                :error="problem('head_approval')"
                            >
                                <UInput
                                    v-model="state.head_approval"
                                    :maxlength="TEXT_LIMITS.head_approval"
                                    class="w-full"
                                />
                            </UFormField>
                            <ReviewChecklist
                                v-if="renewal"
                                v-model="state.review"
                                :personal-data="state.personal_data === true"
                                :error="problem('review')"
                            />
                            <UCard variant="subtle">
                                <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                                    <dt class="text-muted">Zweck</dt>
                                    <dd class="line-clamp-2 text-highlighted">{{ state.purpose }}</dd>
                                    <dt class="text-muted">Kontakt</dt>
                                    <dd class="text-highlighted break-words">{{ state.contact }}</dd>
                                    <dt class="text-muted">Personendaten</dt>
                                    <dd class="text-highlighted">
                                        {{ state.personal_data ? `Ja, DSFA: ${state.dsfa_ref}` : "Nein" }}
                                    </dd>
                                    <dt class="text-muted">Sichtbar für</dt>
                                    <dd class="text-highlighted">{{ scopeLabel(selectedScope) }}</dd>
                                    <dt class="text-muted">SWA</dt>
                                    <dd class="text-highlighted">
                                        {{ state.swa_done ? "Ausgefüllt und unterzeichnet" : "Offen" }}
                                    </dd>
                                </dl>
                            </UCard>
                        </template>

                        <UAlert
                            v-if="error"
                            color="error"
                            variant="subtle"
                            icon="i-lucide-circle-alert"
                            :title="error"
                        />
                    </div>

                    <template #footer>
                        <div class="flex flex-wrap items-center justify-between gap-3">
                            <UButton
                                v-if="step > 0"
                                variant="outline"
                                color="neutral"
                                icon="i-lucide-arrow-left"
                                label="Zurück"
                                @click="back"
                            />
                            <UButton
                                v-else-if="declaration"
                                variant="ghost"
                                color="neutral"
                                label="Abbrechen"
                                @click="emit('cancel')"
                            />
                            <span v-else />
                            <UButton
                                type="submit"
                                :loading="saving"
                                :trailing-icon="
                                    step < DECLARATION_STEPS.length - 1 ? 'i-lucide-arrow-right' : 'i-lucide-check'
                                "
                                :label="
                                    step < DECLARATION_STEPS.length - 1
                                        ? 'Weiter'
                                        : correction
                                          ? 'Korrektur speichern'
                                          : renewal
                                            ? 'Speichern und bestätigen'
                                            : 'Deklaration speichern'
                                "
                            />
                        </div>
                    </template>
                </UCard>
            </form>

            <aside class="space-y-2 lg:sticky lg:top-20 self-start" :class="step < 2 ? 'hidden lg:block' : ''">
                <h2 class="text-sm font-semibold uppercase tracking-wide text-muted">Vorschau im Verzeichnis</h2>
                <DirectoryEntryCard :entry="preview" preview />
                <p class="text-xs text-muted">Sichtbar für {{ scopeLabel(selectedScope) }}.</p>
            </aside>
        </div>
    </div>
</template>
