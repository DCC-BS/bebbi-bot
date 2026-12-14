<script setup lang="ts">
// The owner's knowledge bases, most urgent first, with the deadline in words and a button to view
// or open each in Bebbi Bot. A table from sm, one card each on phones (the button stays in view).
import type { KnowledgeItem } from "~/types/governance";

const props = defineProps<{ items: KnowledgeItem[] }>();
const sorted = computed(() => [...props.items].sort(byUrgency));
</script>

<template>
    <ul class="sm:hidden divide-y divide-default rounded-lg border border-default">
        <li v-for="item in sorted" :key="item.id" class="p-3.5 space-y-2">
            <div class="flex flex-wrap items-center gap-2">
                <StatusBadge kind="knowledge" :status="item.status" />
                <a
                    :href="knowledgeWorkspaceUrl(item.id)"
                    target="_blank"
                    rel="noopener"
                    class="font-medium break-words text-highlighted hover:text-primary hover:underline inline-flex items-center gap-1"
                >
                    <span>{{ item.name }}</span>
                    <UIcon name="i-lucide-external-link" class="size-3.5 text-muted shrink-0" />
                </a>
            </div>
            <KnowledgeItemBadges :item="item" show-lock-icon class="gap-1.5" />
            <div class="text-sm" :class="item.status === 'overdue' ? 'text-error font-medium' : 'text-muted'">
                {{ dueShort(item) }} · {{ item.documents }} Dok. · {{ count(item.grants, "Freigabe", "Freigaben") }}
            </div>
            <div class="flex flex-wrap items-center gap-2">
                <UButton
                    :to="`/wissensspeicher/${item.id}`"
                    size="sm"
                    variant="outline"
                    color="neutral"
                    :label="actionLabel(item)"
                />
                <UButton
                    :href="knowledgeWorkspaceUrl(item.id)"
                    external
                    target="_blank"
                    size="sm"
                    variant="ghost"
                    color="neutral"
                    icon="i-lucide-external-link"
                    label="In Bebbi Bot öffnen"
                />
            </div>
        </li>
    </ul>
    <div class="hidden sm:block overflow-x-auto rounded-lg border border-default bg-default">
        <table class="w-full text-sm">
            <thead class="bg-elevated text-left text-xs font-semibold uppercase tracking-wide text-muted">
                <tr>
                    <th class="p-3.5">Wissensspeicher &amp; Merkmale</th>
                    <th class="p-3.5">Sichtbarkeit</th>
                    <th class="p-3.5">Status</th>
                    <th class="p-3.5">Frist / Stand</th>
                    <th class="p-3.5">Dokumente &amp; Freigaben</th>
                    <th class="p-3.5 text-right"><span class="sr-only">Aktion</span></th>
                </tr>
            </thead>
            <tbody>
                <tr v-for="item in sorted" :key="item.id" class="border-t border-default hover:bg-elevated/30">
                    <td class="p-3.5">
                        <a
                            :href="knowledgeWorkspaceUrl(item.id)"
                            target="_blank"
                            rel="noopener"
                            class="font-medium text-highlighted hover:text-primary hover:underline inline-flex items-center gap-1"
                        >
                            <span>{{ item.name }}</span>
                            <UIcon name="i-lucide-external-link" class="size-3.5 text-muted shrink-0" />
                        </a>
                        <KnowledgeItemBadges :item="item" show-lock-icon show-unlisted-hint class="gap-1.5 mt-1" />
                    </td>
                    <td class="p-3.5">
                        <UBadge
                            v-if="item.declaration"
                            color="neutral"
                            variant="subtle"
                            :label="scopeLabel(item.declaration.scope)"
                        />
                        <span v-else class="text-muted">–</span>
                    </td>
                    <td class="p-3.5"><StatusBadge kind="knowledge" :status="item.status" /></td>
                    <td class="p-3.5 whitespace-nowrap" :class="item.status === 'overdue' ? 'text-error font-semibold' : 'text-muted'">
                        {{ dueShort(item) }}
                    </td>
                    <td class="p-3.5 text-muted tabular-nums whitespace-nowrap">
                        {{ item.documents }} Dok. · {{ count(item.grants, "Freigabe", "Freigaben") }}
                    </td>
                    <td class="p-3.5 text-right">
                        <div class="inline-flex flex-wrap items-center justify-end gap-2">
                            <UButton
                                :href="knowledgeWorkspaceUrl(item.id)"
                                external
                                target="_blank"
                                size="sm"
                                variant="ghost"
                                color="neutral"
                                icon="i-lucide-external-link"
                                label="In Bebbi Bot öffnen"
                            />
                            <UButton
                                :to="`/wissensspeicher/${item.id}`"
                                size="sm"
                                variant="outline"
                                color="neutral"
                                :label="actionLabel(item)"
                            />
                        </div>
                    </td>
                </tr>
            </tbody>
        </table>
    </div>
</template>
