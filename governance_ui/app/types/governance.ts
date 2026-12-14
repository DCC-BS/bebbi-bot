// Shapes of the governance API (bebbi_bot_governance/api.py). Every response is parsed with these
// schemas, so the pages never work with unchecked data.
import { z } from "zod";

export const knowledgeStatusSchema = z.enum([
    "missing",
    "ok",
    "due",
    "overdue",
]);
export type KnowledgeStatus = z.infer<typeof knowledgeStatusSchema>;

export const roleRequestStatusSchema = z.enum([
    "requested",
    "approved",
    "granted",
    "rejected",
    "withdrawn",
    // The knowledge admin handed the role back (bebbi_bot_governance/api.py return_role).
    "returned",
]);
export type RoleRequestStatus = z.infer<typeof roleRequestStatusSchema>;

export const roleRequestKindSchema = z.enum([
    "request",
    "acknowledgement",
    "recorded",
]);
export type RoleRequestKind = z.infer<typeof roleRequestKindSchema>;

export const scopeOptionSchema = z.object({
    scope: z.array(z.string()),
    label: z.string(),
});
export type ScopeOption = z.infer<typeof scopeOptionSchema>;

export const roleRequestSchema = z.object({
    id: z.string(),
    user_id: z.string(),
    user_name: z.string().nullable(),
    user_email: z.string().nullable(),
    user_org: z.array(z.string()),
    status: roleRequestStatusSchema,
    // Granted within the window in which the role still waits for the next login (bebbi_bot_governance/org.py).
    grant_pending: z.boolean().default(false),
    duties_version: z.string(),
    head_name: z.string(),
    note: z.string(),
    decided_by: z.string(),
    created_at: z.number(),
    updated_at: z.number(),
    // How it came about (bebbi_bot_governance/store.py REQUEST_KINDS); a server on the previous version sends none.
    kind: roleRequestKindSchema.default("request"),
});
export type RoleRequest = z.infer<typeof roleRequestSchema>;

export const meSchema = z.object({
    user: z.object({
        id: z.string(),
        name: z.string(),
        email: z.string(),
        role: z.string(),
    }),
    // From Entra at login; empty until then (and from a server still on the previous version).
    given_name: z.string().default(""),
    surname: z.string().default(""),
    is_admin: z.boolean(),
    org_path: z.array(z.string()),
    org_label: z.string(),
    scope_options: z.array(scopeOptionSchema),
    is_knowledge_admin: z.boolean(),
    requests: z.array(roleRequestSchema),
    duties_version: z.string(),
    // The role is granted with the request (the page adds the user to the Entra group). False from a server still
    // on the previous version.
    self_service: z.boolean().default(false),
    // Handed the role back: still in the group until the next login. False from a server on the previous version.
    return_pending: z.boolean().default(false),
    owned_knowledge: z.number(),
    open_knowledge: z.number(),
    // Optional: a server still on the previous version (rolling update) does not send it yet.
    directory_count: z.number().optional(),
    open_requests: z.number(),
});
export type Me = z.infer<typeof meSchema>;

export const declarationSchema = z.object({
    scope: z.array(z.string()),
    purpose: z.string(),
    contact: z.string(),
    personal_data: z.boolean(),
    dsfa_ref: z.string(),
    // Default: a server still on the previous version does not send it yet.
    dsfa_submitted: z.boolean().default(false),
    swa_done: z.boolean(),
    head_approval: z.string(),
    confirmed_at: z.number(),
    confirmed_by: z.string(),
    next_due_at: z.number(),
});
export type Declaration = z.infer<typeof declarationSchema>;

export const knowledgeItemSchema = z.object({
    id: z.string(),
    user_id: z.string(),
    name: z.string(),
    description: z.string(),
    created_at: z.number().nullable(),
    owner_name: z.string(),
    owner_email: z.string(),
    documents: z.number(),
    grants: z.number(),
    public: z.boolean(),
    declaration: declarationSchema.nullable(),
    status: knowledgeStatusSchema,
});
export type KnowledgeItem = z.infer<typeof knowledgeItemSchema>;

export const directoryEntrySchema = z.object({
    id: z.string(),
    name: z.string(),
    description: z.string(),
    owner_name: z.string(),
    owner_org: z.array(z.string()),
    scope: z.array(z.string()),
    scope_label: z.string(),
    purpose: z.string(),
    contact: z.string(),
    // The contact's addresses, where access requests go; empty from a server on the previous version.
    contacts: z.array(z.string()).default([]),
    personal_data: z.boolean(),
    confirmed_at: z.number(),
    documents: z.number(),
    // The viewer can already read it in Bebbi Bot: nothing to request.
    has_access: z.boolean().default(false),
});
export type DirectoryEntry = z.infer<typeof directoryEntrySchema>;

// A knowledge base shared with the viewer that is not among their directory entries (not declared yet, or declared
// for other org units).
export const accessibleKnowledgeSchema = z.object({
    id: z.string(),
    name: z.string(),
    description: z.string(),
    owner_name: z.string(),
    owner_org: z.array(z.string()),
    documents: z.number(),
    declared: z.boolean(),
});
export type AccessibleKnowledge = z.infer<typeof accessibleKnowledgeSchema>;

export const ackMailSchema = z.object({
    requested_at: z.number(),
    sent_at: z.number().nullable(),
    state: z.enum(["pending", "sent", "refused"]),
});
export type AckMail = z.infer<typeof ackMailSchema>;

export const knowledgeAdminSchema = z.object({
    id: z.string(),
    name: z.string(),
    email: z.string(),
    org: z.array(z.string()),
    knowledge: z.number(),
    granted_request: z.boolean(),
    granted_kind: roleRequestKindSchema.nullable().default(null),
    // The confirmation mail DCC asked for: sent right away, else by the janitor (bebbi_bot_governance/store.py ack_mails).
    ack_mail: ackMailSchema.nullable().default(null),
    // Handed the role back; leaves the group with the next login.
    return_pending: z.boolean().default(false),
});
export type KnowledgeAdmin = z.infer<typeof knowledgeAdminSchema>;

export const adminViewSchema = z.object({
    group: z.string(),
    knowledge: z.array(knowledgeItemSchema),
    knowledge_admins: z.array(knowledgeAdminSchema),
    requests: z.array(roleRequestSchema),
});
export type AdminView = z.infer<typeof adminViewSchema>;

export const dutiesSchema = z.object({
    version: z.string(),
    markdown: z.string(),
});
export type Duties = z.infer<typeof dutiesSchema>;

export const errorBodySchema = z.object({ detail: z.string() });

/** What the declaration form sends (validated again on the server, bebbi_bot_governance/org.py). */
export interface DeclarationForm {
    scope: string[];
    purpose: string;
    contact: string;
    personal_data: boolean;
    dsfa_ref: string;
    dsfa_submitted: boolean;
    swa_done: boolean;
    head_approval: string;
    review?: {
        still_needed: boolean;
        personal_data_reviewed: boolean;
        documents_reviewed: boolean;
        sharing_reviewed: boolean;
    };
}

export type RoleDecision = "grant" | "reject";
/** DCC on a knowledge admin without a granted request: record an earlier grant, or ask for the confirmation mail. */
export type KnowledgeAdminAction = "record" | "mail";

export const knowledgeListSchema = z.object({
    items: z.array(knowledgeItemSchema),
});
export const knowledgeResponseSchema = z.object({ item: knowledgeItemSchema });
export const directorySchema = z.object({
    entries: z.array(directoryEntrySchema),
    accessible: z.array(accessibleKnowledgeSchema).default([]),
});
/** Another knowledge admin as the other knowledge admins see them (GET /knowledge-admins). */
export const knowledgeAdminContactSchema = z.object({
    id: z.string(),
    name: z.string(),
    email: z.string(),
    org: z.array(z.string()),
});
export type KnowledgeAdminContact = z.infer<typeof knowledgeAdminContactSchema>;
export const knowledgeAdminsSchema = z.object({
    admins: z.array(knowledgeAdminContactSchema),
});
export const roleRequestResponseSchema = z.object({
    request: roleRequestSchema,
});
export const knowledgeDetailSchema = z.object({
    item: knowledgeItemSchema,
    scope_options: z.array(scopeOptionSchema),
    owner_has_org: z.boolean(),
});
export type KnowledgeDetail = z.infer<typeof knowledgeDetailSchema>;
