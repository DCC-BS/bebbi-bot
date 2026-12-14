<script setup lang="ts">
import type { KnowledgeStatus, RoleRequestStatus } from "~/types/governance";

const props = defineProps<
    | { kind: "knowledge"; status: KnowledgeStatus }
    | { kind: "role"; status: RoleRequestStatus }
>();

const label = computed(() =>
    props.kind === "knowledge"
        ? KNOWLEDGE_STATUS[props.status]
        : ROLE_REQUEST_STATUS[props.status],
);
</script>

<template>
    <UBadge :color="label.color" variant="subtle" :label="label.label" />
</template>
