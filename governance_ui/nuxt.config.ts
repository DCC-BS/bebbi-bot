// Governance page of Bebbi Bot (docs/governance.md). Built to static files with `nuxt generate`
// and served by Open WebUI itself at /bebbi-bot/governance/ (bebbi_bot_governance/hook.py). No server: the
// page talks to /api/v1/bebbi-bot/governance with the user's Open WebUI login cookie.
export default defineNuxtConfig({
    compatibilityDate: "2025-07-15",
    ssr: false,
    devtools: { enabled: false },
    app: {
        baseURL: "/bebbi-bot/governance/",
        head: {
            title: "Bebbi Bot Governance Manager",
            htmlAttrs: { lang: "de" },
            meta: [
                { charset: "utf-8" },
                {
                    name: "viewport",
                    content: "width=device-width, initial-scale=1",
                },
            ],
        },
    },
    // Static files only: the hash keeps every page on index.html, so no server-side fallback is needed.
    router: { options: { hashMode: true } },
    modules: ["@nuxt/ui", "@nuxtjs/i18n", "@dcc-bs/common-ui.bs.js"],
    css: ["~/assets/css/main.css"],
    ui: { colorMode: false },
    // Intranet clients cannot reach the Iconify API: every icon is bundled.
    icon: {
        provider: "none",
        fallbackToApi: false,
        clientBundle: { scan: true },
        serverBundle: false,
    },
    fonts: { providers: { bunny: false } },
    runtimeConfig: {
        public: {
            apiBase: "/api/v1/bebbi-bot/governance",
            // External links (utils/links.ts): overridable at build time only — the page is a static
            // bundle, so NUXT_PUBLIC_* env variables apply at `nuxt generate`, never in the browser.
            // The intranet user docs; the deployment sets NUXT_PUBLIC_USER_DOCS_URL when the image is built.
            userDocsUrl: "",
            dsbDsfaUrl:
                "https://www.bs.ch/datenschutzbeauftragte/informationen-fuer-oeffentliche-organe#datenschutz-folgenabschaetzung-dsfa",
            dsbMail: "datenschutz@dsb.bs.ch",
            // § 12a IDG (Gesetz über die Information und den Datenschutz), on the canton's law collection.
            idgUrl: "https://www.gesetzessammlung.bs.ch/app/de/texts_of_law/153.260",
            // The canton's data catalogue, which lists every knowledge base with its contact.
            datenkatalogUrl:
                "https://www.bs.ch/schwerpunkte/daten/databs/schwerpunkte/datenkatalog",
            commonUi: {
                disableChangelog: true,
                disableDisclaimer: true,
                disableOnboarding: true,
                disableSystemStatus: true,
            },
        },
    },
    i18n: {
        locales: [{ code: "de", name: "Deutsch", file: "de.json" }],
        defaultLocale: "de",
        strategy: "no_prefix",
        detectBrowserLanguage: false,
    },
    typescript: { strict: true },
});
