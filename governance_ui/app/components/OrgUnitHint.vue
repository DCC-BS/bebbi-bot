<script setup lang="ts">
// Shown while an org unit (Entra "Firma" and "Abteilung") is not known; it is read at login.
// `owner`: about the owner of the knowledge base an admin looks at, not about the viewer.
const props = defineProps<{ owner?: boolean }>();
const { me } = useMe();
const route = useRoute();
const declares = computed(() => !!me.value?.is_knowledge_admin || !!me.value?.owned_knowledge);
const description = computed(() => {
    if (props.owner) {
        return "Sie wird bei der nächsten Anmeldung bei Bebbi Bot übernommen. Bis dahin ist nur die Sichtbarkeit für den ganzen Kanton wählbar, und Wissensspeicher mit Personendaten können nicht deklariert werden.";
    }
    const sees = "Bis dahin siehst Du im Verzeichnis nur Wissensspeicher für den ganzen Kanton, nicht die für Deine Dienststelle.";
    const declare = declares.value
        ? " Deine Wissensspeicher kannst Du nur für den ganzen Kanton freigeben, und solche mit Personendaten nicht deklarieren."
        : "";
    return `${sees}${declare} Deine Organisationseinheit wird übernommen, wenn Du Dich neu anmeldest.`;
});
</script>

<template>
    <UAlert
        color="info"
        variant="subtle"
        icon="i-lucide-building-2"
        :title="owner ? 'Die Organisationseinheit der verantwortlichen Person ist noch nicht bekannt.' : 'Deine Organisationseinheit ist noch nicht bekannt.'"
        :description="description"
        :actions="
            owner
                ? undefined
                : [{ label: 'Abmelden und neu anmelden', icon: 'i-lucide-log-in', onClick: () => signInAgain(route.fullPath) }]
        "
    />
</template>
