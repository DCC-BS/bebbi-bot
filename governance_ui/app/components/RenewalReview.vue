<script setup lang="ts">
// A declared knowledge base. For its owner, while the confirmation is due or overdue: what is
// declared, "still accurate?" and the review answers ("Bestätigen" sends the same declaration
// with them); in between the declaration read-only. "Angaben ändern" opens the wizard prefilled.
// DCC looking at someone else's knowledge base never sees the review (it is the owner's): it can
// write to the owner or correct the declaration.
import type { Declaration, DeclarationForm, KnowledgeItem } from "~/types/governance";

const props = defineProps<{
    item: KnowledgeItem;
    declaration: Declaration;
    outdated: boolean;
    isAdmin: boolean;
    isOwner: boolean;
    saving: boolean;
    error: string;
}>();
const emit = defineEmits<{ submit: [form: DeclarationForm]; edit: [] }>();

const review = ref<Review>({ ...NO_REVIEW });
const tried = ref(false);
const complete = computed(() => reviewComplete(review.value));
const checkedCount = computed(
    () =>
        [
            review.value.still_needed,
            review.value.personal_data_reviewed,
            review.value.documents_reviewed,
            review.value.sharing_reviewed,
        ].filter(Boolean).length,
);
// An owner whose org unit no longer covers the scope has to choose it again, one with personal data but no DSFA
// confirmation (declared before it was asked) has to give it, and a contact that is not a list of canton addresses
// (declared before that rule) has to be given again: the server would refuse all three.
const dsfaMissing = computed(() => props.declaration.personal_data && !props.declaration.dsfa_submitted);
const contactInvalid = computed(() => contactProblem(props.declaration.contact) !== "");
const contactTags = computed(() => (contactInvalid.value ? [] : contactAddresses(props.declaration.contact)));
const mustEdit = computed(() => (props.outdated || dsfaMissing.value || contactInvalid.value) && !props.isAdmin);
const due = computed(() => props.item.status !== "ok");
const showReview = computed(() => due.value && props.isOwner);

// DCC's mail to the owner: a reminder while the confirmation is due, otherwise a plain question.
const ownerMail = computed(() => {
    const name = props.item.name;
    const link = `${window.location.origin}${pagePath(`/wissensspeicher/${props.item.id}`)}`;
    const greeting = `Hallo ${firstName(props.item.owner_name)}`;
    return due.value
        ? mailtoLink([props.item.owner_email], `Bebbi Bot: Bestätigung des Wissensspeichers «${name}»`, greeting, [
              `Die jährliche Bestätigung Deines Wissensspeichers «${name}» ist ${dueText(props.item)}.`,
              "Bitte prüfe und bestätige ihn im Bebbi Bot Governance Manager:",
              link,
          ])
        : mailtoLink([props.item.owner_email], `Bebbi Bot: Dein Wissensspeicher «${name}»`, greeting, [
              `Zu Deinem Wissensspeicher «${name}» haben wir eine Frage:`,
              "",
              "",
              `Die Deklaration: ${link}`,
          ]);
});

function confirm(): void {
    tried.value = true;
    if (!complete.value || mustEdit.value) {
        return;
    }
    emit("submit", formOf(props.declaration, review.value));
}

const entry = computed(() => directoryEntryOf(props.item, props.declaration, props.declaration.confirmed_at));
</script>

<template>
    <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div class="space-y-5 min-w-0">
            <UAlert
                v-if="outdated"
                color="warning"
                variant="subtle"
                icon="i-lucide-building-2"
                :title="`Sichtbarkeit: ${scopeLabel(declaration.scope)}`"
                :description="
                    isAdmin
                        ? 'Diese Sichtbarkeit liegt nicht mehr in der Organisationseinheit der verantwortlichen Person.'
                        : 'Sie liegt nicht mehr in Deiner Organisationseinheit. Bitte ändere die Angaben und wähle die Sichtbarkeit neu.'
                "
            />

            <UAlert
                v-if="dsfaMissing && isOwner"
                color="warning"
                variant="subtle"
                icon="i-lucide-shield-alert"
                title="Bestätigung zur DSFA fehlt"
                description="Mit Personendaten bestätigst Du neu, dass die DSFA der Datenschutzbeauftragten im Rahmen einer Vorabkonsultation vorgelegt wurde. Bitte ändere dazu die Angaben."
            />

            <UAlert
                v-if="contactInvalid && isOwner"
                color="warning"
                variant="subtle"
                icon="i-lucide-mail"
                title="Kontakt als E-Mail-Adresse angeben"
                description="Als Kontakt gelten neu nur E-Mail-Adressen des Kantons (…@bs.ch): Anfragen für den Zugang gehen direkt an sie. Bitte ändere dazu die Angaben."
            />

            <UCard>
                <template #header>
                    <div class="flex flex-wrap items-start justify-between gap-3">
                        <div>
                            <h2 class="text-base font-semibold text-highlighted">
                                {{ showReview ? "Stimmen diese Angaben noch?" : "Aktuelle Deklaration" }}
                            </h2>
                            <p class="text-sm text-muted mt-0.5">
                                Bestätigt am {{ formatDate(declaration.confirmed_at) }},
                                {{ due ? dueText(item) : `nächste Bestätigung am ${formatDate(declaration.next_due_at)}` }}.
                            </p>
                        </div>
                    </div>
                </template>

                <dl class="grid gap-4 sm:grid-cols-2 text-sm">
                    <div class="sm:col-span-2 space-y-1">
                        <dt class="text-xs font-medium uppercase tracking-wide text-muted">Zweck</dt>
                        <dd class="whitespace-pre-line text-highlighted leading-relaxed">{{ declaration.purpose }}</dd>
                    </div>
                    <div class="space-y-1">
                        <dt class="text-xs font-medium uppercase tracking-wide text-muted">Kontakt</dt>
                        <dd v-if="contactTags.length" class="flex flex-wrap gap-1.5 pt-0.5">
                            <UBadge
                                v-for="address in contactTags"
                                :key="address"
                                color="neutral"
                                variant="soft"
                                icon="i-lucide-mail"
                            >
                                {{ address }}
                            </UBadge>
                        </dd>
                        <dd v-else class="break-words text-highlighted">{{ declaration.contact }}</dd>
                    </div>
                    <div class="space-y-1">
                        <dt class="text-xs font-medium uppercase tracking-wide text-muted">Sichtbar für</dt>
                        <dd class="text-highlighted">{{ scopeLabel(declaration.scope) }}</dd>
                    </div>
                    <div class="space-y-1">
                        <dt class="text-xs font-medium uppercase tracking-wide text-muted">Personendaten</dt>
                        <dd class="text-highlighted">
                            <template v-if="declaration.personal_data">
                                <UBadge color="warning" variant="subtle" size="sm" class="mr-1.5">Ja</UBadge>
                                <span class="text-muted">DSFA:</span> {{ declaration.dsfa_ref }}
                            </template>
                            <UBadge v-else color="neutral" variant="soft" size="sm">Nein</UBadge>
                        </dd>
                    </div>
                    <div class="space-y-1">
                        <dt class="text-xs font-medium uppercase tracking-wide text-muted">Dienststellenleitung</dt>
                        <dd class="text-highlighted">{{ declaration.head_approval }}</dd>
                    </div>
                </dl>
            </UCard>

            <UCard v-if="showReview">
                <template #header>
                    <div class="flex flex-wrap items-center justify-between gap-2">
                        <h3 class="text-base font-semibold text-highlighted">Jährliche Bestätigung</h3>
                        <UBadge :color="complete ? 'success' : 'neutral'" variant="subtle">
                            {{ checkedCount }} / 4 bestätigt
                        </UBadge>
                    </div>
                </template>
                <ReviewChecklist
                    v-model="review"
                    :personal-data="declaration.personal_data"
                    :error="tried && !complete ? 'Bitte bestätige alle Prüfpunkte.' : undefined"
                />
            </UCard>

            <p v-if="isOwner" class="text-sm text-muted">
                <template v-if="!due">Wenn Du die Angaben änderst, gilt das als Bestätigung für ein weiteres Jahr. </template>
                Wird der Wissensspeicher nicht mehr benötigt, lösche ihn in Bebbi Bot unter <WorkspaceLink />.
            </p>
            <p v-else class="text-sm text-muted">
                Die jährliche Prüfung macht die verantwortliche Person, {{ item.owner_name }}. Änderst Du hier Angaben,
                gilt das als Korrektur: Die Bestätigung und ihre Frist bleiben unverändert.
            </p>

            <UAlert v-if="error" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="error" />

            <div class="flex flex-wrap gap-3">
                <UButton
                    v-if="showReview && !mustEdit"
                    :loading="saving"
                    icon="i-lucide-check"
                    label="Angaben stimmen, bestätigen"
                    @click="confirm"
                />
                <UButton
                    v-if="!isOwner && item.owner_email"
                    :href="ownerMail"
                    external
                    target="_self"
                    icon="i-lucide-mail"
                    :label="due ? 'Verantwortliche Person erinnern' : 'Verantwortliche Person anschreiben'"
                />
                <UButton
                    :variant="mustEdit || !showReview ? (isOwner ? 'solid' : 'outline') : 'outline'"
                    :color="mustEdit || (!showReview && isOwner) ? 'primary' : 'neutral'"
                    icon="i-lucide-pencil"
                    :label="isOwner ? 'Angaben ändern' : 'Angaben korrigieren'"
                    @click="emit('edit')"
                />
            </div>
        </div>

        <aside class="space-y-2 lg:sticky lg:top-20 self-start">
            <h2 class="text-sm font-semibold uppercase tracking-wide text-muted">Eintrag im Verzeichnis</h2>
            <DirectoryEntryCard :entry="entry" preview />
        </aside>
    </div>
</template>
