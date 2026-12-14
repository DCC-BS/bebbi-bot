<script setup lang="ts">
// One role request as a row (inside a list). In the DCC inbox the decision controls open with
// "Bearbeiten"; "Ablehnen" asks once more, since the request is closed then. `readonly` lists it
// without controls (the "Alle Daten" tab), so a note is never typed in two places.
import type { RoleDecision, RoleRequest } from "~/types/governance";

// `locked`: some decision (on any card) is running; `busy`: this card's own one, which shows the spinner.
const props = defineProps<{
    request: RoleRequest;
    group?: string;
    busy?: RoleDecision | null;
    locked?: boolean;
    readonly?: boolean;
}>();
const emit = defineEmits<{ decide: [action: RoleDecision, extra: { note?: string }] }>();

const note = ref("");
const editing = ref(false);
const confirmReject = ref(false);
const open = computed(() => isOpenRequest(props.request));

watch(editing, (isOpen) => {
    if (!isOpen) {
        confirmReject.value = false;
    }
});

// The confirmation stays open while the reject runs, so its button shows the progress; the row is
// reloaded afterwards. Every decision button on the page is off while one is running (`locked`).
function decide(action: RoleDecision): void {
    emit("decide", action, { note: note.value || undefined });
}
</script>

<template>
    <li class="p-3.5">
        <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex items-start gap-3 min-w-0">
                <UAvatar
                    :text="initials(request.user_name || request.user_email || '?')"
                    size="sm"
                    color="primary"
                    class="mt-0.5 shrink-0"
                />
                <div class="min-w-0">
                    <div class="font-medium text-highlighted break-words">
                        {{ request.user_name }}
                        <span class="text-sm font-normal text-muted">{{ request.user_email }}</span>
                    </div>
                    <div class="text-sm text-default">
                        <UIcon name="i-lucide-building-2" class="size-3.5 text-muted align-[-2px]" />
                        {{ request.user_org.length ? scopeLabel(request.user_org) : "Organisationseinheit unbekannt" }}
                    </div>
                    <div class="text-sm text-muted">
                        {{ ROLE_REQUEST_KIND[request.kind] }} am {{ formatDate(request.created_at) }}
                        <template v-if="request.head_name"> · Leitung: {{ request.head_name }}</template>
                        <template v-if="request.note"> · {{ request.note }}</template>
                    </div>
                </div>
            </div>
            <div class="flex items-center gap-2">
                <StatusBadge kind="role" :status="request.status" />
                <UButton
                    v-if="open && !readonly"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    icon="i-lucide-pencil"
                    label="Bearbeiten"
                    @click="editing = true"
                />
            </div>
        </div>

        <UModal
            v-if="open && !readonly"
            v-model:open="editing"
            :dismissible="!busy"
            :title="`Antrag von ${request.user_name || request.user_email || 'unbekannter Person'}`"
            :description="request.user_org.length ? scopeLabel(request.user_org) : 'Organisationseinheit unbekannt'"
            :ui="{ footer: 'justify-end gap-2' }"
        >
            <template #body>
                <div class="space-y-4">
                    <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm rounded-lg border border-default bg-elevated/30 p-3">
                        <dt class="text-muted">E-Mail</dt>
                        <dd class="text-highlighted break-all">{{ request.user_email }}</dd>
                        <dt class="text-muted">Eingereicht</dt>
                        <dd class="text-highlighted">{{ formatDate(request.created_at) }}</dd>
                        <template v-if="request.head_name">
                            <dt class="text-muted">Leitung</dt>
                            <dd class="text-highlighted">{{ request.head_name }}</dd>
                        </template>
                    </dl>

                    <UAlert
                        color="info"
                        variant="subtle"
                        icon="i-lucide-users"
                        title="Aufnahme in Entra-Gruppe erforderlich"
                    >
                        <template #description>
                            <template v-if="group">
                                Bitte nimm die Person zuerst in die Entra-Gruppe <code>{{ group }}</code> auf, bevor Du
                                hier auf «Rolle erteilt» klickst.
                            </template>
                            <template v-else>
                                Bitte nimm die Person zuerst in die vorgesehene Entra-Gruppe auf, bevor Du hier auf «Rolle
                                erteilt» klickst.
                            </template>
                        </template>
                    </UAlert>

                    <UFormField label="Notiz" hint="Auch für die antragstellende Person sichtbar">
                        <UInput v-model="note" placeholder="z. B. AD-Antrag" class="w-full" />
                    </UFormField>

                    <UAlert
                        v-if="confirmReject"
                        color="error"
                        variant="subtle"
                        icon="i-lucide-circle-alert"
                        role="alert"
                        title="Antrag wirklich ablehnen?"
                        description="Der Antrag wird danach als abgelehnt abgeschlossen."
                    />
                </div>
            </template>

            <template #footer>
                <template v-if="!confirmReject">
                    <UButton
                        label="Ablehnen"
                        color="error"
                        variant="ghost"
                        :disabled="locked"
                        class="mr-auto"
                        @click="confirmReject = true"
                    />
                    <UButton
                        label="Abbrechen"
                        color="neutral"
                        variant="outline"
                        :disabled="!!busy"
                        @click="editing = false"
                    />
                    <UButton
                        label="Rolle erteilt"
                        icon="i-lucide-check"
                        :loading="busy === 'grant'"
                        :disabled="locked"
                        @click="decide('grant')"
                    />
                </template>
                <template v-else>
                    <UButton
                        label="Zurück"
                        variant="outline"
                        color="neutral"
                        :disabled="locked"
                        @click="confirmReject = false"
                    />
                    <UButton
                        label="Ja, ablehnen"
                        color="error"
                        icon="i-lucide-x"
                        :loading="busy === 'reject'"
                        :disabled="locked"
                        @click="decide('reject')"
                    />
                </template>
            </template>
        </UModal>
    </li>
</template>
