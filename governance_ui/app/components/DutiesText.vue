<script setup lang="ts">
// The knowledge admin duties (DSFA annex 4.1, bebbi_bot_governance/knowledge-admin-duties.md): our own text,
// not user input, so it is rendered as HTML.
import { marked } from "marked";

const props = defineProps<{ markdown: string }>();
// The page has its own h1/h2: the text's headings go two levels down (# → h3, ## → h4).
const html = computed(() => marked.parse(props.markdown.replace(/^(#{1,4}) /gm, "##$1 "), { async: false }));
</script>

<template>
    <!-- v-html: our own static text (see above), never user input. -->
    <div class="duties text-base leading-relaxed max-w-prose" v-html="html" />
</template>

<style scoped>
.duties :deep(h3) {
    font-size: 1.25rem;
    font-weight: 700;
    margin-bottom: 0.5rem;
}
.duties :deep(h4) {
    font-size: 1.05rem;
    font-weight: 600;
    margin: 1rem 0 0.25rem;
}
.duties :deep(ul) {
    list-style: disc;
    padding-left: 1.25rem;
}
.duties :deep(li),
.duties :deep(p) {
    margin: 0.4rem 0;
}
</style>
