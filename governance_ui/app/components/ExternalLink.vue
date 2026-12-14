<script setup lang="ts">
// A link to a page outside the governance page (intranet documentation, Datenschutzbeauftragte), in a new tab.
defineProps<{ href: string; label: string }>();
</script>

<template>
    <a :href="href" target="_blank" rel="noopener" class="font-medium underline underline-offset-2">{{ label }}</a>
</template>
