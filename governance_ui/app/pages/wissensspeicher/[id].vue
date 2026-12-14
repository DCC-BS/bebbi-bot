<script setup lang="ts">
// One knowledge base: the declaration (DeclarationWizard) or, once declared, the yearly confirmation
// (RenewalReview, which can open the wizard prefilled). The scopes offered are the owner's, also when
// an admin opens someone else's knowledge base.
import { GovernanceApiError } from "~/services/governanceApi";
import type { DeclarationForm, KnowledgeDetail } from "~/types/governance";

const route = useRoute();
const api = useGovernance();
const { me, invalidate } = useMe();
const { showToast } = useUserFeedback();
const id = String(route.params.id);

const detail = ref<KnowledgeDetail | null>(null);
const loadError = ref("");
const saving = ref(false);
const submitError = ref("");
const editing = ref(false);
// Unsaved input in the declaration steps: the wizard guards it (useUnsavedGuard in composables/useUnsavedChanges.ts).
const unsavedChanges = useUnsavedChanges();

const loadStatus = ref(0);

try {
    detail.value = await api.knowledgeDetail(id);
} catch (caught: unknown) {
    loadError.value = toError(caught).message;
    loadStatus.value = caught instanceof GovernanceApiError ? caught.status : 0;
}

const item = computed(() => detail.value?.item ?? null);

useHead({ title: () => item.value?.name || "Wissensspeicher" });
const isOwner = computed(() => item.value?.user_id === me.value?.user.id);
const outdated = computed(() => scopeOutdated(item.value?.declaration ?? null, detail.value?.scope_options ?? []));

function cancelEdit(): void {
    editing.value = false; // the wizard unmounts and its guard forgets the unsaved flag
}

function edit(): void {
    submitError.value = "";
    editing.value = true;
}

async function submit(form: DeclarationForm): Promise<void> {
    if (!item.value) {
        return;
    }
    const renewal = item.value.declaration !== null;
    saving.value = true;
    submitError.value = "";
    try {
        await api.declare(item.value.id, form);
        const correction = renewal && !isOwner.value;
        showToast(
            correction ? "Korrektur gespeichert" : renewal ? "Bestätigung gespeichert" : "Deklaration gespeichert",
            "success",
        );
        unsavedChanges.value = false;
        // The menu counts open declarations: the next page loads /me again (route middleware). Navigating right
        // away, not after a reload, so a slow /me cannot pull the user back from a page they opened meanwhile.
        invalidate();
        await navigateTo(isOwner.value ? "/wissensspeicher" : "/admin");
    } catch (caught: unknown) {
        // Server-side validation messages stay next to the form, where they are fixed.
        submitError.value = toError(caught).message;
    } finally {
        saving.value = false;
    }
}
</script>

<template>
    <div class="space-y-6">
        <UBreadcrumb
            :items="[
                {
                    label: isOwner || !me?.is_admin ? 'Meine Wissensspeicher' : 'Administration',
                    to: isOwner || !me?.is_admin ? '/wissensspeicher' : '/admin',
                    icon: 'i-lucide-arrow-left',
                },
                ...(item ? [{ label: item.name }] : []),
            ]"
        />
        <LoadError
            v-if="loadError"
            :message="loadError"
            :status="loadStatus"
            gone="Möglicherweise wurde der Wissensspeicher gelöscht oder Du hast keinen Zugriff darauf. Nur die verantwortliche Person und das DCC können einen Wissensspeicher deklarieren."
        />

        <template v-else-if="detail && item">
            <div class="flex flex-wrap items-start justify-between gap-4 border-b border-default pb-5">
                <div class="space-y-1.5 min-w-0">
                    <div class="flex flex-wrap items-center gap-2">
                        <StatusBadge kind="knowledge" :status="item.status" />
                        <UBadge color="neutral" variant="soft" icon="i-lucide-file-text">
                            {{ count(item.documents, "Dokument", "Dokumente") }}
                        </UBadge>
                        <UBadge color="neutral" variant="soft" icon="i-lucide-users">
                            {{ count(item.grants, "Freigabe", "Freigaben") }}
                        </UBadge>
                    </div>
                    <h1 class="text-2xl font-bold tracking-tight text-highlighted">{{ item.name }}</h1>
                    <p v-if="!isOwner" class="text-sm text-muted">
                        Verantwortlich: {{ item.owner_name }}
                    </p>
                </div>
                <UButton
                    :href="knowledgeWorkspaceUrl(item.id)"
                    external
                    target="_blank"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    icon="i-lucide-external-link"
                    label="In Bebbi Bot öffnen"
                />
            </div>

            <OrgUnitHint v-if="!detail.owner_has_org" :owner="!isOwner" />

            <UAlert
                v-if="item.public"
                color="warning"
                variant="subtle"
                icon="i-lucide-globe"
                title="Dieser Wissensspeicher ist für alle Nutzenden freigegeben."
                description="Ein öffentlich freigegebener Wissensspeicher darf keine Personendaten enthalten (Datenpool-Verbot)."
            />

            <RenewalReview
                v-if="item.declaration && !editing"
                :item="item"
                :declaration="item.declaration"
                :outdated="outdated"
                :is-admin="me?.is_admin ?? false"
                :is-owner="isOwner"
                :saving="saving"
                :error="submitError"
                @submit="submit"
                @edit="edit"
            />
            <DeclarationWizard
                v-else
                :item="item"
                :scope-options="detail.scope_options"
                :is-admin="me?.is_admin ?? false"
                :correction="!!item.declaration && !isOwner"
                :saving="saving"
                :error="submitError"
                @submit="submit"
                @cancel="cancelEdit"
            />
        </template>
    </div>
</template>
