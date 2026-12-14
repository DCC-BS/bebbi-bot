// External links, Open WebUI links, mailto drafts, and re-login helper.
/** The external links of the page. Values come from the build-time runtime config: defaults in
 * nuxt.config.ts, overridden by NUXT_PUBLIC_* env variables when the page is generated (a static
 * bundle cannot read env variables in the browser). The duties link stays an anchor on the user
 * docs page, wherever the configured user docs point. */
export function externalLinks() {
    const config = useRuntimeConfig().public;
    return {
        USER_DOCS_URL: config.userDocsUrl,
        KNOWLEDGE_ADMIN_DUTIES_URL: `${config.userDocsUrl}#8.-administration-von-wissensspeichern-und-fachmodellen`,
        DSB_DSFA_URL: config.dsbDsfaUrl,
        DSB_MAIL: config.dsbMail,
        IDG_URL: config.idgUrl,
        DATENKATALOG_URL: config.datenkatalogUrl,
    };
}

/** Direct link to a knowledge base inside Open WebUI (same origin). */
export function knowledgeWorkspaceUrl(id: string): string {
    return `/workspace/knowledge/${encodeURIComponent(id)}`;
}

/** A mail draft as a mailto: link: one place for the encoding and the greeting frame. Line breaks as CRLF,
 * which Outlook expects. The recipients are plain addresses (Open WebUI's user table, declared contacts). */
export function mailtoLink(
    to: string[],
    subject: string,
    greeting: string,
    lines: string[],
): string {
    const body = [greeting, "", ...lines, "", "Liebe Grüsse"].join("\r\n");
    return `mailto:${to.join(",")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

/** Address of a route of this page ("/wissensspeicher/abc"), from the configured base (nuxt.config app.baseURL). */
export function pagePath(route: string): string {
    return `${useRuntimeConfig().app.baseURL}#${route}`;
}

/** Open WebUI's login, returning to `back` (a route of this page). */
export function loginUrl(back: string): string {
    return `/auth?redirect=${encodeURIComponent(pagePath(back))}`;
}

/** End the Open WebUI session (not the Microsoft one) and open the login, which returns to `back`.
 * A new login reads the Entra groups and the org unit again. Like Open WebUI's own sign-out, also drop
 * the token it keeps in localStorage; its login page would otherwise reuse it and skip the login. */
export async function signInAgain(back: string): Promise<void> {
    // Ask about unsaved input before the session ends; afterwards it could not be saved any more.
    if (!confirmLeave()) {
        return;
    }
    useUnsavedChanges().value = false;
    try {
        await $fetch("/api/v1/auths/signout", {
            method: "POST",
            baseURL: "/",
            credentials: "include",
        });
    } catch {
        // Signed out already, or the server is gone: the login page sorts it out either way.
    }
    try {
        localStorage.removeItem("token");
    } catch {
        // Storage blocked: nothing stored either.
    }
    window.location.href = loginUrl(back);
}
