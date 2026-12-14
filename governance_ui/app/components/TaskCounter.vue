<script setup lang="ts">
// One clickable counter card: pressing it filters the list below to that state.
const props = defineProps<{
    label: string;
    hint: string;
    count: number;
    active: boolean;
    tone?: "primary" | "info" | "warning" | "error" | "success";
}>();
const emit = defineEmits<{ toggle: [] }>();

const ACCENT: Record<NonNullable<typeof props.tone>, { border: string; count: string }> = {
    primary: { border: "border-t-primary", count: "text-primary" },
    info: { border: "border-t-info", count: "text-info" },
    warning: { border: "border-t-warning", count: "text-warning" },
    error: { border: "border-t-error", count: "text-error" },
    success: { border: "border-t-success", count: "text-success" },
};
</script>

<template>
    <button
        type="button"
        class="text-left rounded-lg border border-t-4 bg-default p-3 sm:p-4 transition hover:bg-elevated/50 min-w-0 cursor-pointer"
        :class="[
            tone ? ACCENT[tone].border : 'border-t-primary',
            active ? 'border-primary ring-2 ring-primary/25 bg-elevated/40' : 'border-default',
        ]"
        :aria-pressed="active"
        @click="emit('toggle')"
    >
        <div class="text-xs sm:text-sm font-medium text-muted leading-tight">{{ label }}</div>
        <div
            class="mt-1 text-2xl sm:text-3xl font-bold tabular-nums tracking-tight"
            :class="count > 0 && tone ? ACCENT[tone].count : 'text-highlighted'"
        >
            {{ count }}
        </div>
        <div class="hidden sm:block mt-1 text-xs text-muted">{{ hint }}</div>
    </button>
</template>
