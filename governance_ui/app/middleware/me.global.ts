// Every page sees /me at most half a minute old (useMe.refresh): the menu badges, the start page's task list,
// the role request. One place for all pages; a change of the query only (the directory's filters) is no new page.
export default defineNuxtRouteMiddleware(async (to, from) => {
    if (from.matched.length && to.path === from.path) {
        return;
    }
    await useMe().refresh();
});
