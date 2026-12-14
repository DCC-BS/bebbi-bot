<script setup lang="ts">
// Nuxt's error page, in German and in the page's own frame: an unknown address (old bookmark, typo)
// or an unexpected error. Both ways out leave the error state (clearError).
import type { NuxtError } from "#app";

const props = defineProps<{ error: NuxtError }>();
const notFound = computed(() => props.error.statusCode === 404);

// app.vue (with its title template) is not mounted on the error page.
useHead({ title: `${notFound.value ? "Seite nicht gefunden" : "Fehler"} · Bebbi Bot Governance Manager` });

function go(to: string): void {
    clearError({ redirect: to });
}
</script>

<template>
    <UApp>
        <div class="min-h-screen flex flex-col">
            <header class="border-b border-default px-4 py-3">
                <button type="button" class="flex items-center gap-2 text-xl font-bold" @click="go('/')">
                    <UIcon name="i-lucide-shield-check" class="size-6 text-primary" />
                    Bebbi Bot Governance Manager
                </button>
            </header>
            <main class="flex-1 w-full max-w-3xl mx-auto px-4 py-12 space-y-4">
                <h1 class="text-2xl font-bold">
                    {{ notFound ? "Diese Seite gibt es nicht." : "Etwas ist schiefgelaufen." }}
                </h1>
                <p class="text-muted">
                    <template v-if="notFound">
                        Möglicherweise ist der Link veraltet oder fehlerhaft. Hier geht es weiter:
                    </template>
                    <template v-else>
                        Lade die Seite neu. Bleibt der Fehler, melde ihn an {{ DCC_MAIL }}.
                    </template>
                </p>
                <div class="flex flex-wrap gap-3">
                    <UButton icon="i-lucide-house" label="Zur Übersicht" @click="go('/')" />
                    <UButton
                        icon="i-lucide-library"
                        variant="outline"
                        color="neutral"
                        label="Zum Verzeichnis"
                        @click="go('/verzeichnis')"
                    />
                </div>
            </main>
        </div>
    </UApp>
</template>
