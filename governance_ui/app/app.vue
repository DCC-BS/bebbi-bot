<script setup lang="ts">
const { me, error, stale, load } = useMe();
// The route middleware (middleware/me.global.ts) usually loaded it already.
if (!me.value && !error.value) {
    await load();
}
const sessionExpired = useSessionExpired();
const { showToast } = useUserFeedback();

/** "Ich bin wieder angemeldet": check it, and say why if it did not work (the notice then stays). Only a
 * 401 means "not signed in"; a server that does not answer says nothing about the login. */
async function checkLogin(): Promise<void> {
    const failure = await load();
    if (!failure) {
        showToast("Du bist wieder angemeldet.", "success");
    } else if (failure.status === 401) {
        showToast("Du bist noch nicht wieder angemeldet.", "warning");
    } else if (failure.status === 403) {
        showToast(failure.message, "warning"); // signed in, but this account has no access
    } else {
        showToast(`Die Anmeldung konnte nicht geprüft werden. ${failure.message}`, "error");
    }
}

// Wide screens: menu in the header (short labels between lg and xl); below lg a tab bar at the
// bottom. The counts point to what waits on the user: own knowledge bases to declare or confirm,
// role requests waiting on DCC. "Meine" only for knowledge admins and owners.
interface NavLink {
    label: string;
    short: string;
    icon: string;
    to: string;
    badge?: number;
}

const links = computed(() => {
    const open = me.value?.open_knowledge ?? 0;
    const requests = me.value?.open_requests ?? 0;
    const items: NavLink[] = [
        { label: "Übersicht", short: "Übersicht", icon: "i-lucide-house", to: "/" },
        { label: "Verzeichnis", short: "Verzeichnis", icon: "i-lucide-library", to: "/verzeichnis" },
    ];
    if (me.value?.is_knowledge_admin || me.value?.owned_knowledge) {
        items.push({
            label: "Meine Wissensspeicher",
            short: "Meine",
            icon: "i-lucide-database",
            to: "/wissensspeicher",
            badge: open || undefined,
        });
    }
    if (me.value?.is_knowledge_admin || me.value?.is_admin) {
        items.push({ label: "Wissensspeicher-Admins", short: "Admins", icon: "i-lucide-users", to: "/admins" });
    }
    items.push({ label: "Rolle", short: "Rolle", icon: "i-lucide-user-check", to: "/rolle" });
    if (me.value?.is_admin) {
        items.push({
            label: "Administration",
            short: "Admin",
            icon: "i-lucide-shield",
            to: "/admin",
            badge: requests || undefined,
        });
    }
    return items;
});
const shortLinks = computed(() => links.value.map((link) => ({ ...link, label: link.short })));
const route = useRoute();

function isActive(to: string): boolean {
    return to === "/" ? route.path === "/" : route.path.startsWith(to);
}

// "Verzeichnis · Bebbi Bot Governance Manager" in the browser tab; the pages set their part.
useHead({ titleTemplate: (title) => (title ? `${title} · Bebbi Bot Governance Manager` : "Bebbi Bot Governance Manager") });

// Back to the page the user opened (a reminder mail's link), not to the start page.
const loginLink = computed(() => loginUrl(route.fullPath));
</script>

<template>
    <!-- Notifications at the top: at the bottom they would cover the tab bar on phones. -->
    <UApp :toaster="{ position: 'top-right' }">
        <!-- Progress while a page loads its data; screen readers hear the new page's title. -->
        <NuxtLoadingIndicator color="var(--ui-primary)" />
        <NuxtRouteAnnouncer />
        <div class="min-h-screen flex flex-col">
            <NavigationBar
                :show-system-status="false"
                :show-language-select="false"
                :show-onboarding-restart="false"
                :show-app-switcher="false"
                class="sticky top-0 z-30 border-b border-default bg-default/95 backdrop-blur"
            >
                <template #left>
                    <NuxtLink to="/" class="flex items-center gap-2.5 text-lg font-bold whitespace-nowrap">
                        <span class="inline-grid place-items-center size-8 rounded-lg bg-primary/10 text-primary shrink-0">
                            <UIcon name="i-lucide-shield-check" class="size-5" />
                        </span>
                        <span><span class="hidden" :class="me?.is_admin ? '2xl:inline' : 'lg:inline'">Bebbi Bot </span>Governance Manager</span>
                    </NuxtLink>
                </template>
                <template #center>
                    <template v-if="me">
                        <UNavigationMenu :items="shortLinks" class="hidden lg:flex xl:hidden" />
                        <UNavigationMenu :items="links" class="hidden xl:flex" />
                    </template>
                </template>
                <template #right>
                    <div class="flex items-center gap-3">
                        <div
                            v-if="me"
                            class="hidden md:inline-flex items-center gap-2 rounded-full border border-default bg-elevated/40 py-1 pl-1.5 pr-3"
                            :title="me.org_label || undefined"
                        >
                            <UAvatar :text="initials(me.user.name)" size="2xs" color="primary" />
                            <span class="text-xs font-medium hidden 2xl:inline">{{ me.user.name }}</span>
                        </div>
                        <UButton
                            to="/"
                            external
                            target="_self"
                            icon="i-lucide-message-square"
                            variant="soft"
                            label="Zu Bebbi Bot"
                        />
                    </div>
                </template>
            </NavigationBar>
            <main class="flex-1 w-full max-w-6xl mx-auto px-4 py-6">
                <UAlert
                    v-if="error && error.status === 401"
                    color="warning"
                    variant="subtle"
                    icon="i-lucide-log-in"
                    title="Bitte melde Dich an"
                    description="Der Bebbi Bot Governance Manager verwendet Deine Anmeldung bei Bebbi Bot."
                    :actions="[{ label: 'Bei Bebbi Bot anmelden', to: loginLink, external: true, target: '_self' }]"
                />
                <!-- Signed in, but no access (account not activated, or a login that is not allowed here). -->
                <UAlert
                    v-else-if="error && error.status === 403"
                    color="warning"
                    variant="subtle"
                    icon="i-lucide-user-x"
                    :title="error.message"
                    :description="`Wende Dich an ${DCC_MAIL} oder melde Dich mit einem anderen Konto an.`"
                    :actions="[{ label: 'Abmelden und neu anmelden', icon: 'i-lucide-log-in', onClick: () => signInAgain(route.fullPath) }]"
                />
                <LoadError v-else-if="error" :message="error.message" />
                <template v-else-if="me">
                    <!-- Login expired while working: sign in again in a new tab, so typed input stays here. -->
                    <UAlert
                        v-if="sessionExpired"
                        color="warning"
                        variant="subtle"
                        icon="i-lucide-log-in"
                        title="Deine Anmeldung ist abgelaufen."
                        description="Melde Dich in einem neuen Tab bei Bebbi Bot an und wiederhole danach hier die letzte Aktion. Deine Eingaben bleiben erhalten."
                        class="sticky top-16 z-20 mb-6 shadow-sm"
                        :actions="[
                            { label: 'Neu anmelden', icon: 'i-lucide-external-link', to: loginLink, external: true, target: '_blank' },
                            { label: 'Ich bin wieder angemeldet', variant: 'outline', color: 'neutral', onClick: checkLogin },
                        ]"
                    />
                    <UAlert
                        v-if="stale && !sessionExpired"
                        color="warning"
                        variant="subtle"
                        icon="i-lucide-refresh-cw"
                        title="Die Anzeige ist möglicherweise nicht mehr aktuell."
                        description="Die Seite konnte nicht neu geladen werden."
                        class="mb-6"
                        :actions="[{ label: 'Neu laden', onClick: () => reloadNuxtApp({ force: true }) }]"
                    />
                    <NuxtPage />
                </template>
            </main>

            <footer class="sticky bottom-0 z-20 bg-default/95 backdrop-blur">
                <!-- The center slot would show the disclaimer and changelog buttons, which this page does not use. -->
                <DataBsFooter size="sm" class="border-t border-default py-3">
                    <template #center>
                        <div />
                    </template>
                </DataBsFooter>

                <nav
                    v-if="me"
                    aria-label="Hauptnavigation"
                    class="lg:hidden border-t border-default pb-[env(safe-area-inset-bottom)]"
                >
                    <ul class="flex">
                        <li v-for="link in links" :key="link.to" class="flex-1">
                            <NuxtLink
                                :to="link.to"
                                class="flex flex-col items-center gap-0.5 py-2 text-xs"
                                :class="isActive(link.to) ? 'text-primary font-semibold' : 'text-muted'"
                                :aria-current="isActive(link.to) ? 'page' : undefined"
                            >
                                <span class="relative">
                                    <UIcon :name="link.icon" class="size-5" />
                                    <span
                                        v-if="link.badge"
                                        class="absolute -top-1.5 -right-2.5 min-w-4 h-4 px-1 rounded-full bg-primary text-inverted text-[10px] leading-4 text-center"
                                    >
                                        {{ link.badge }}
                                    </span>
                                </span>
                                {{ link.short }}
                            </NuxtLink>
                        </li>
                    </ul>
                </nav>
            </footer>
        </div>
    </UApp>
</template>
