<script setup lang="ts">
// Read-only person row used in the admin Roles tab for "Erteilt, nicht in Gruppe" and "Bestätigte Admins".
import type { BadgeColor } from "~/utils/knowledge";

defineProps<{
    name: string;
    email: string;
    org: string[];
    color: BadgeColor;
    badgeLabel: string;
}>();
</script>

<template>
    <li class="flex flex-wrap items-center justify-between gap-3 p-3.5">
        <div class="flex items-start gap-3 min-w-0">
            <UAvatar :text="initials(name || email || '?')" size="sm" :color="color" class="mt-0.5 shrink-0" />
            <div class="min-w-0">
                <div class="font-medium text-highlighted break-words">
                    {{ name }}
                    <span class="text-sm font-normal text-muted">{{ email }}</span>
                </div>
                <div class="text-sm text-default">
                    <UIcon name="i-lucide-building-2" class="size-3.5 text-muted align-[-2px]" />
                    {{ org.length ? scopeLabel(org) : "Organisationseinheit unbekannt" }}
                </div>
                <div class="text-sm text-muted">
                    <slot />
                </div>
            </div>
        </div>
        <UBadge :color="color" variant="subtle" :label="badgeLabel" />
    </li>
</template>
