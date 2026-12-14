<script setup lang="ts">
// A knowledge admin without a granted request (the role came before this page), in DCC's inbox. DCC
// either records that the person went through the steps before ("Als gültig erfassen", asks once
// more), or mails them the request to confirm the duties on the role page (right away, else the janitor).
import type { KnowledgeAdmin, KnowledgeAdminAction } from "~/types/governance";

// `locked`: some action (on any row) is running; `busy`: this row's own one, which shows the spinner.
const props = defineProps<{ admin: KnowledgeAdmin; busy?: KnowledgeAdminAction | null; locked?: boolean }>();
const emit = defineEmits<{ act: [action: KnowledgeAdminAction, note?: string] }>();

const confirmRecord = ref(false);
const note = ref("");

const mail = computed(() => {
    const ack = props.admin.ack_mail;
    if (!ack) {
        return null;
    }
    if (ack.state === "pending") {
        return { color: "info" as const, label: `Mail angefordert am ${formatDate(ack.requested_at)}`, hint: "Noch nicht versendet, folgt im nächsten nächtlichen Lauf." };
    }
    if (ack.state === "sent") {
        return { color: "neutral" as const, label: `Mail versendet am ${formatDate(ack.sent_at ?? ack.requested_at)}`, hint: "Wartet auf die Bestätigung." };
    }
    return { color: "error" as const, label: "Mail abgelehnt", hint: "Der Mailserver hat sie nicht angenommen. Adresse prüfen." };
});
</script>

<template>
    <li class="p-3.5 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex items-start gap-3 min-w-0">
                <UAvatar
                    :text="initials(admin.name || admin.email || '?')"
                    size="sm"
                    color="warning"
                    class="mt-0.5 shrink-0"
                />
                <div class="min-w-0">
                    <div class="font-medium text-highlighted break-words">
                        {{ admin.name }} <span class="text-sm font-normal text-muted">{{ admin.email }}</span>
                    </div>
                    <div class="text-sm text-muted">
                        {{ admin.org.length ? scopeLabel(admin.org) : "Organisationseinheit unbekannt" }} ·
                        {{ count(admin.knowledge, "Wissensspeicher", "Wissensspeicher") }}
                        <template v-if="mail"> · {{ mail.hint }}</template>
                    </div>
                </div>
            </div>
            <div class="flex flex-wrap items-center gap-2">
                <UBadge v-if="mail" :color="mail.color" variant="subtle" :label="mail.label" />
                <UBadge v-else color="warning" variant="subtle" label="Nicht bestätigt" />
                <template v-if="!confirmRecord">
                    <UButton
                        size="sm"
                        variant="outline"
                        color="neutral"
                        icon="i-lucide-mail"
                        :label="admin.ack_mail?.state === 'sent' || admin.ack_mail?.state === 'refused' ? 'Mail erneut anfordern' : 'Bestätigung per Mail anfordern'"
                        :disabled="locked || admin.ack_mail?.state === 'pending'"
                        :loading="busy === 'mail'"
                        @click="emit('act', 'mail')"
                    />
                    <UButton
                        size="sm"
                        variant="outline"
                        icon="i-lucide-badge-check"
                        label="Als gültig erfassen"
                        :disabled="locked"
                        @click="confirmRecord = true"
                    />
                </template>
            </div>
        </div>
        <div v-if="confirmRecord" class="flex flex-wrap items-end gap-2" role="alert">
            <UFormField label="Notiz" hint="z. B. Antrag vom 12.03.2025">
                <UInput v-model="note" :maxlength="NOTE_LIMIT" />
            </UFormField>
            <span class="text-sm self-center">Hat die Person den Ablauf schon durchlaufen und ist die Rolle gültig?</span>
            <UButton
                label="Ja, als gültig erfassen"
                :loading="busy === 'record'"
                :disabled="locked"
                @click="emit('act', 'record', note || undefined)"
            />
            <UButton label="Abbrechen" variant="ghost" color="neutral" :disabled="locked" @click="confirmRecord = false" />
        </div>
    </li>
</template>
