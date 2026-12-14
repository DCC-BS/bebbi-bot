<script setup lang="ts">
import type { RoleRequest, RoleRequestStatus } from "~/types/governance";

// "Zurückziehen" asks once more; a withdrawn request is closed (a new one can be made). The question stays,
// with its spinner, until the withdrawal is done, and nothing can be withdrawn twice meanwhile.
const props = defineProps<{ requests: RoleRequest[]; busy: boolean }>();
const emit = defineEmits<{ withdraw: [id: string] }>();
const confirming = ref<string | null>(null);

watch(
    () => props.busy,
    (busy) => {
        if (!busy) {
            confirming.value = null;
        }
    },
);

const TIMELINE_ICON: Record<RoleRequestStatus, { icon: string; tone: string }> = {
    requested: { icon: "i-lucide-clock", tone: "bg-info/10 text-info border-info/30" },
    approved: { icon: "i-lucide-clock", tone: "bg-info/10 text-info border-info/30" },
    granted: { icon: "i-lucide-check", tone: "bg-success/10 text-success border-success/30" },
    rejected: { icon: "i-lucide-x", tone: "bg-error/10 text-error border-error/30" },
    withdrawn: { icon: "i-lucide-undo-2", tone: "bg-elevated text-muted border-default" },
    returned: { icon: "i-lucide-log-out", tone: "bg-elevated text-muted border-default" },
};
</script>

<template>
    <UCard>
        <template #header>
            <div class="flex items-center justify-between gap-2">
                <h2 class="font-semibold text-highlighted">Deine Anträge</h2>
                <UBadge color="neutral" variant="soft">{{ requests.length }}</UBadge>
            </div>
        </template>
        <ul class="divide-y divide-default">
            <li
                v-for="request in requests"
                :key="request.id"
                class="py-3 first:pt-0 last:pb-0 flex flex-wrap items-center justify-between gap-3"
            >
                <div class="flex items-start gap-3 min-w-0">
                    <span
                        class="mt-0.5 inline-grid place-items-center size-7 rounded-full border shrink-0"
                        :class="TIMELINE_ICON[request.status].tone"
                    >
                        <UIcon :name="TIMELINE_ICON[request.status].icon" class="size-3.5" />
                    </span>
                    <div class="min-w-0 space-y-1 text-sm">
                        <div class="flex flex-wrap items-center gap-2">
                            <StatusBadge kind="role" :status="request.status" />
                            <span class="text-muted">eingereicht am {{ formatDate(request.created_at) }}</span>
                        </div>
                        <p v-if="request.note" class="text-xs text-muted">{{ request.note }}</p>
                    </div>
                </div>
                <div
                    v-if="isOpenRequest(request) && confirming === request.id"
                    class="flex flex-wrap items-center gap-2"
                    role="alert"
                >
                    <span class="text-sm">Antrag wirklich zurückziehen?</span>
                    <UButton
                        size="sm"
                        color="error"
                        label="Ja, zurückziehen"
                        :loading="busy"
                        :disabled="busy"
                        @click="emit('withdraw', request.id)"
                    />
                    <UButton
                        size="sm"
                        variant="ghost"
                        color="neutral"
                        label="Abbrechen"
                        :disabled="busy"
                        @click="confirming = null"
                    />
                </div>
                <UButton
                    v-else-if="isOpenRequest(request)"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    label="Zurückziehen"
                    :disabled="busy"
                    @click="confirming = request.id"
                />
            </li>
        </ul>
    </UCard>
</template>
