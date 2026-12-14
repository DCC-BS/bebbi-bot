<script setup lang="ts">
// Attribute badges for a knowledge base row (personal data, public visibility, data pool risk).
import type { KnowledgeItem } from "~/types/governance";

defineProps<{
    item: KnowledgeItem;
    showLockIcon?: boolean;
    showUnlistedHint?: boolean;
}>();
</script>

<template>
    <div class="flex flex-wrap">
        <UBadge
            v-if="item.declaration?.personal_data"
            color="warning"
            variant="subtle"
            size="sm"
            :icon="showLockIcon ? 'i-lucide-lock' : undefined"
            label="Personendaten"
        />
        <UBadge v-if="item.public" color="neutral" variant="subtle" size="sm" label="Öffentlich" />
        <UBadge
            v-if="isPoolRisk(item)"
            color="error"
            variant="solid"
            size="sm"
            label="Datenpool-Verbot prüfen"
        />
        <span v-if="showUnlistedHint && !item.declaration" class="text-xs text-muted">
            Noch nicht im Verzeichnis
        </span>
    </div>
</template>
