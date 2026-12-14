<script setup lang="ts">
// A page that could not load its data. Passing errors (network, server) offer a retry, which reloads
// the page (forced: Nuxt skips a second reload of the same path within 10 s otherwise); "not found" and "no access" do not change on retry, so they point elsewhere instead.
const props = defineProps<{ message: string; status?: number; gone?: string }>();
const final = computed(() => props.status === 404 || props.status === 403);
</script>

<template>
    <UAlert
        v-if="final"
        color="warning"
        variant="subtle"
        icon="i-lucide-search-x"
        :title="message"
        :description="gone"
        :actions="[
            { label: 'Meine Wissensspeicher', to: '/wissensspeicher' },
            { label: 'Zum Verzeichnis', to: '/verzeichnis', variant: 'outline', color: 'neutral' },
        ]"
    />
    <UAlert
        v-else
        color="error"
        variant="subtle"
        icon="i-lucide-circle-alert"
        :title="message"
        :actions="[{ label: 'Erneut versuchen', icon: 'i-lucide-refresh-cw', onClick: () => reloadNuxtApp({ force: true }) }]"
    />
</template>
