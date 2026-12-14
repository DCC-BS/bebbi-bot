<script setup lang="ts">
// Numbered steps in a row: done, current, open. Done steps can be clicked (the wizard goes back there);
// the role page shows its process read-only.
// `doneSteps`: other wording for finished steps ("Antrag gestellt" instead of "Antrag stellen").
const props = defineProps<{
    steps: string[];
    current: number;
    clickable?: boolean;
    doneSteps?: string[];
    descriptions?: string[];
}>();
const emit = defineEmits<{ select: [index: number] }>();

type StepState = "done" | "current" | "open";

function state(index: number): StepState {
    if (index < props.current) {
        return "done";
    }
    return index === props.current ? "current" : "open";
}

function label(index: number): string {
    return (state(index) === "done" && props.doneSteps?.[index]) || props.steps[index] || "";
}

function isInteractive(index: number): boolean {
    return Boolean(props.clickable && state(index) === "done");
}

function cardClass(index: number): string {
    const current = state(index);
    if (current === "done") {
        return "border-success/40 bg-success/5";
    }
    if (current === "current") {
        return "border-primary bg-primary/5 ring-1 ring-primary/20";
    }
    return "border-default bg-default";
}

function dotClass(stepState: StepState): string {
    if (stepState === "done") {
        return "bg-success border-success text-inverted";
    }
    if (stepState === "current") {
        return "bg-primary border-primary text-inverted";
    }
    return "border-default text-muted bg-elevated";
}
</script>

<template>
    <ol
        class="grid gap-3 grid-cols-1 sm:grid-cols-2"
        :class="steps.length === 4 ? 'lg:grid-cols-4' : 'md:grid-cols-3'"
    >
        <li v-for="(step, index) in steps" :key="step">
            <button
                v-if="isInteractive(index)"
                type="button"
                class="flex w-full items-center gap-3 rounded-lg border px-3.5 py-2.5 text-left transition-colors hover:border-primary/50 cursor-pointer"
                :class="cardClass(index)"
                @click="emit('select', index)"
            >
                <span
                    class="inline-grid place-items-center size-7 rounded-full border text-xs font-semibold shrink-0"
                    :class="dotClass(state(index))"
                >
                    <UIcon name="i-lucide-check" class="size-3.5" />
                </span>
                <span class="min-w-0">
                    <span class="block text-sm font-medium text-highlighted truncate">{{ label(index) }}</span>
                    <span v-if="descriptions?.[index]" class="block text-xs text-muted truncate">
                        {{ descriptions[index] }}
                    </span>
                </span>
            </button>
            <div
                v-else
                class="flex w-full items-center gap-3 rounded-lg border px-3.5 py-2.5"
                :class="cardClass(index)"
                :aria-current="state(index) === 'current' ? 'step' : undefined"
            >
                <span
                    class="inline-grid place-items-center size-7 rounded-full border text-xs font-semibold shrink-0"
                    :class="dotClass(state(index))"
                >
                    <UIcon v-if="state(index) === 'done'" name="i-lucide-check" class="size-3.5" />
                    <template v-else>{{ index + 1 }}</template>
                </span>
                <div class="min-w-0">
                    <div
                        class="text-sm font-medium truncate"
                        :class="state(index) === 'open' ? 'text-muted' : 'text-highlighted'"
                    >
                        {{ label(index) }}
                    </div>
                    <div v-if="descriptions?.[index]" class="text-xs text-muted truncate">
                        {{ descriptions[index] }}
                    </div>
                </div>
            </div>
        </li>
    </ol>
</template>
