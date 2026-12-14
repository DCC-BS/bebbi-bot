<script setup lang="ts">
// One directory entry: compact card with org path, purpose and owner footer; full metadata opens
// on demand in a slideover drawer, and access requests go by mail to the contact addresses. With
// `preview` it shows how a declaration will look in the directory (DeclarationWizard), without a
// working mail link.
import type { DirectoryEntry } from "~/types/governance";

const props = defineProps<{ entry: DirectoryEntry; preview?: boolean }>();
const detailsOpen = ref(false);

const mailto = computed(() =>
    mailtoLink(
        props.entry.contacts.flatMap(cantonAddressesIn),
        `Zugang zum Wissensspeicher «${props.entry.name}»`,
        "Hallo",
        [`Ich möchte den Wissensspeicher «${props.entry.name}» in Bebbi Bot nutzen.`, "", "Wofür ich ihn brauche:", ""],
    ),
);
const description = computed(() =>
    props.entry.description && props.entry.description !== props.entry.purpose ? props.entry.description : "",
);
const orgSubtitle = computed(() =>
    props.entry.owner_org.length ? scopeLabel(props.entry.owner_org.slice(0, 2)) : "",
);
const ownerDisplay = computed(() => props.entry.owner_name || props.entry.contact || "–");
</script>

<template>
    <UCard
        as="article"
        class="flex flex-col justify-between h-full"
        :ui="{
            body: 'space-y-3 flex-1',
            footer: 'flex flex-wrap items-center justify-between gap-2 bg-elevated/40 px-4 py-3 sm:px-6',
        }"
    >
        <div class="flex items-start justify-between gap-2.5">
            <div class="min-w-0">
                <h3 class="font-semibold text-base leading-snug break-words">{{ entry.name || "Ohne Namen" }}</h3>
                <div v-if="orgSubtitle" class="text-xs text-muted mt-0.5">{{ orgSubtitle }}</div>
            </div>
            <div class="flex flex-col items-end gap-1 shrink-0">
                <UBadge
                    v-if="entry.has_access"
                    color="success"
                    variant="subtle"
                    icon="i-lucide-check"
                    label="Du hast Zugriff"
                />
                <UBadge
                    v-if="entry.personal_data"
                    color="warning"
                    variant="subtle"
                    icon="i-lucide-lock"
                    label="Personendaten"
                />
            </div>
        </div>
        <p class="text-sm text-muted whitespace-pre-line line-clamp-3">
            {{ entry.purpose || "Zweck noch nicht angegeben." }}
        </p>

        <template #footer>
            <div class="flex items-center gap-2 min-w-0">
                <UAvatar :text="initials(ownerDisplay)" size="2xs" color="primary" />
                <span class="text-xs font-medium truncate">{{ ownerDisplay }}</span>
            </div>
            <div class="flex items-center gap-1.5">
                <UButton
                    size="xs"
                    variant="outline"
                    color="neutral"
                    label="Details"
                    @click="detailsOpen = true"
                />
                <UButton
                    v-if="entry.contacts.length && !entry.has_access"
                    size="xs"
                    :href="preview ? undefined : mailto"
                    :disabled="preview"
                    external
                    target="_self"
                    icon="i-lucide-mail"
                    variant="soft"
                    label="Zugang anfragen"
                />
            </div>
        </template>
    </UCard>

    <USlideover
        v-model:open="detailsOpen"
        :title="entry.name || 'Ohne Namen'"
        :description="orgSubtitle || undefined"
    >
        <template #body>
            <div class="space-y-5">
                <div class="flex flex-wrap gap-2">
                    <UBadge
                        v-if="entry.has_access"
                        color="success"
                        variant="subtle"
                        icon="i-lucide-check"
                        label="Du hast Zugriff: im Chat mit # auswählen"
                    />
                    <UBadge
                        :color="entry.personal_data ? 'warning' : 'success'"
                        variant="subtle"
                        :icon="entry.personal_data ? 'i-lucide-lock' : 'i-lucide-shield-check'"
                        :label="entry.personal_data ? 'Mit Personendaten' : 'Ohne Personendaten'"
                    />
                </div>

                <div>
                    <div class="text-xs font-semibold uppercase tracking-wide text-muted mb-1">Zweck</div>
                    <p class="text-sm whitespace-pre-line">{{ entry.purpose || "Zweck noch nicht angegeben." }}</p>
                </div>

                <div v-if="description">
                    <div class="text-xs font-semibold uppercase tracking-wide text-muted mb-1">Beschreibung</div>
                    <p class="text-sm text-muted whitespace-pre-line">{{ description }}</p>
                </div>

                <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm rounded-lg border border-default bg-elevated/30 p-4">
                    <dt class="text-muted">Kontakt</dt>
                    <dd class="break-words">
                        <template v-if="entry.contacts.length">
                            <template v-for="(address, i) in entry.contacts" :key="address">
                                <template v-if="i">, </template>
                                <span v-if="preview">{{ address }}</span>
                                <ULink v-else :href="`mailto:${address}`" external target="_self" class="text-primary">
                                    {{ address }}
                                </ULink>
                            </template>
                        </template>
                        <template v-else>{{ entry.contact || "–" }}</template>
                    </dd>
                    <dt class="text-muted">Sichtbar für</dt>
                    <dd>{{ entry.scope_label }}</dd>
                    <dt class="text-muted">Verantwortlich</dt>
                    <dd>{{ entry.owner_name || "–" }}</dd>
                    <dt class="text-muted">Dokumente</dt>
                    <dd>{{ count(entry.documents, "Dokument", "Dokumente") }}</dd>
                    <dt class="text-muted">Bestätigt</dt>
                    <dd>{{ formatDate(entry.confirmed_at) }}</dd>
                </dl>
            </div>
        </template>

        <template #footer>
            <div class="flex w-full items-center justify-between gap-2">
                <UButton
                    variant="outline"
                    color="neutral"
                    label="Schliessen"
                    @click="detailsOpen = false"
                />
                <UButton
                    v-if="entry.contacts.length && !entry.has_access"
                    :href="preview ? undefined : mailto"
                    :disabled="preview"
                    external
                    target="_self"
                    icon="i-lucide-mail"
                    label="Zugang anfragen"
                />
            </div>
        </template>
    </USlideover>
</template>
