// Client of /api/v1/bebbi-bot/governance (bebbi_bot_governance/api.py). The page is served by Open WebUI
// from the same origin, so the browser sends the Open WebUI login cookie with every call.
import { FetchError } from "ofetch";
import type { z } from "zod";
import {
    adminViewSchema,
    type DeclarationForm,
    directorySchema,
    dutiesSchema,
    errorBodySchema,
    type KnowledgeAdminAction,
    knowledgeAdminsSchema,
    knowledgeDetailSchema,
    knowledgeListSchema,
    knowledgeResponseSchema,
    meSchema,
    type RoleDecision,
    type RoleRequestStatus,
    roleRequestResponseSchema,
} from "~/types/governance";

export class GovernanceApiError extends Error {
    readonly status: number;

    constructor(status: number, message: string) {
        super(message);
        this.name = "GovernanceApiError";
        this.status = status;
    }
}

type Method = "GET" | "POST" | "PUT";

export function createGovernanceApi(
    base: string,
    onUnauthorized: () => void = () => {},
    onAuthorized: () => void = () => {},
) {
    async function call<T extends z.ZodType>(
        schema: T,
        method: Method,
        path: string,
        body?: Record<string, unknown>,
    ): Promise<z.infer<T>> {
        let data: unknown;
        try {
            data = await $fetch(base + path, {
                method,
                body,
                credentials: "include",
                // $fetch would put the page's base URL (/bebbi-bot/governance/) in front of the API path.
                baseURL: "/",
            });
        } catch (error: unknown) {
            if (error instanceof FetchError && !error.response) {
                // No answer at all: network down, VPN off, or Open WebUI restarting.
                throw new GovernanceApiError(
                    0,
                    "Der Server ist nicht erreichbar. Prüfe Deine Verbindung und versuche es erneut.",
                );
            }
            if (error instanceof FetchError) {
                if (error.statusCode === 401) {
                    onUnauthorized();
                }
                const parsed = errorBodySchema.safeParse(error.data);
                throw new GovernanceApiError(
                    error.statusCode ?? 0,
                    parsed.success
                        ? parsed.data.detail
                        : "Die Anfrage ist fehlgeschlagen.",
                );
            }
            throw new GovernanceApiError(0, "Der Server ist nicht erreichbar.");
        }
        onAuthorized();
        const parsed = schema.safeParse(data);
        if (!parsed.success) {
            throw new GovernanceApiError(0, "Unerwartete Antwort des Servers.");
        }
        return parsed.data;
    }

    function path(...parts: string[]): string {
        return parts.map((p) => `/${encodeURIComponent(p)}`).join("");
    }

    return {
        me() {
            return call(meSchema, "GET", "/me");
        },
        duties() {
            return call(dutiesSchema, "GET", "/duties");
        },
        directory() {
            return call(directorySchema, "GET", "/directory");
        },
        /** The other knowledge admins; only for knowledge admins and DCC. */
        knowledgeAdmins() {
            return call(knowledgeAdminsSchema, "GET", "/knowledge-admins");
        },
        myKnowledge() {
            return call(knowledgeListSchema, "GET", "/knowledge");
        },
        knowledgeDetail(id: string) {
            return call(knowledgeDetailSchema, "GET", `/knowledge${path(id)}`);
        },
        declare(id: string, form: DeclarationForm) {
            return call(
                knowledgeResponseSchema,
                "PUT",
                `/knowledge${path(id)}/declaration`,
                {
                    ...form,
                },
            );
        },
        requestRole(dutiesVersion: string) {
            return call(roleRequestResponseSchema, "POST", "/role-requests", {
                accept: true,
                duties_version: dutiesVersion,
            });
        },
        /** A knowledge admin without a granted request confirms the duties. */
        acknowledge(dutiesVersion: string) {
            return call(
                roleRequestResponseSchema,
                "POST",
                "/role-acknowledgement",
                {
                    accept: true,
                    duties_version: dutiesVersion,
                },
            );
        },
        /** A knowledge admin without knowledge bases of their own hands the role back; answers with /me. */
        returnRole() {
            return call(meSchema, "POST", "/role-return", {});
        },
        withdraw(id: string) {
            return call(
                roleRequestResponseSchema,
                "POST",
                `/role-requests${path(id)}/withdraw`,
                {}, // the API takes JSON only, also for this bodiless action
            );
        },
        admin() {
            return call(adminViewSchema, "GET", "/admin");
        },
        /** `status`: the state the admin saw; the server refuses the decision if the request changed meanwhile. */
        decide(
            id: string,
            status: RoleRequestStatus,
            action: RoleDecision,
            extra: { note?: string },
        ) {
            return call(
                roleRequestResponseSchema,
                "POST",
                `/admin/role-requests${path(id)}`,
                {
                    action,
                    status,
                    ...extra,
                },
            );
        },
        /** Answers with the whole admin view, so the page shows the new state. */
        knowledgeAdmin(
            userId: string,
            action: KnowledgeAdminAction,
            note?: string,
        ) {
            return call(
                adminViewSchema,
                "POST",
                `/admin/knowledge-admins${path(userId)}`,
                { action, note },
            );
        },
    };
}

export type GovernanceApi = ReturnType<typeof createGovernanceApi>;
