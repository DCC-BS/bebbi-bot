// Knowledge base status labels, urgency/deadline phrasing, scope comparisons, pool risk,
// and declaration preview helpers.
import type {
    Declaration,
    DeclarationForm,
    DirectoryEntry,
    KnowledgeItem,
    KnowledgeStatus,
    ScopeOption,
} from "~/types/governance";

export type BadgeColor = "success" | "warning" | "error" | "neutral" | "info";

export interface StatusLabel {
    label: string;
    color: BadgeColor;
}

export const KNOWLEDGE_STATUS: Record<KnowledgeStatus, StatusLabel> = {
    missing: { label: "Nicht deklariert", color: "warning" },
    ok: { label: "Bestätigt", color: "success" },
    due: { label: "Bald fällig", color: "warning" },
    overdue: { label: "Überfällig", color: "error" },
};

/** Same wording as the server (bebbi_bot_governance/org.py scope_label). */
export function scopeLabel(scope: string[]): string {
    return scope.length ? scope.join(" \\ ") : "Kanton Basel-Stadt";
}

/** Case folded like the server (org.is_prefix): Entra may change the spelling of an org unit. */
export function sameScope(a: string[], b: string[]): boolean {
    return (
        a.length === b.length &&
        a.every((segment, i) => segment.toLowerCase() === b[i]?.toLowerCase())
    );
}

/** The declared scope lies outside the owner's org unit now (moved, or the unit was renamed). */
export function scopeOutdated(
    declaration: Declaration | null,
    options: ScopeOption[],
): boolean {
    return (
        declaration !== null &&
        !options.some((o) => sameScope(o.scope, declaration.scope))
    );
}

/** Public and with personal data: a data pool the DSFA forbids (admin counter "Datenpool-Verbot prüfen", table badge). */
export function isPoolRisk(item: KnowledgeItem): boolean {
    return item.public && item.declaration?.personal_data === true;
}

const DAY = 24 * 3600;

/** Overdue first, then due soon, then not yet declared, then in order. */
export const KNOWLEDGE_STATUS_RANK: Record<KnowledgeStatus, number> = {
    overdue: 0,
    due: 1,
    missing: 2,
    ok: 3,
};

export function needsAction(item: KnowledgeItem): boolean {
    return item.status !== "ok";
}

export function byUrgency(a: KnowledgeItem, b: KnowledgeItem): number {
    return (
        KNOWLEDGE_STATUS_RANK[a.status] - KNOWLEDGE_STATUS_RANK[b.status] ||
        (a.declaration?.next_due_at ?? 0) - (b.declaration?.next_due_at ?? 0) ||
        a.name.localeCompare(b.name, "de")
    );
}

function days(n: number): string {
    return n === 1 ? "1 Tag" : `${n} Tagen`;
}

/** In running text after "ist", for a knowledge base that is due or overdue: "seit 12 Tagen überfällig",
 * "heute fällig", "fällig in 9 Tagen" (the same day math as dueShort). */
export function dueText(
    item: KnowledgeItem,
    now: number = Date.now() / 1000,
): string {
    const short = dueShort(item, now);
    if (item.status === "overdue") {
        // Within the first half day the rounded difference is 0 ("heute").
        return short === "heute"
            ? "seit heute überfällig"
            : `${short} überfällig`;
    }
    return short === "heute" ? "heute fällig" : `fällig ${short}`;
}

/** What the owner does next, as a button label. */
export function actionLabel(item: KnowledgeItem): string {
    if (!item.declaration) {
        return "Deklarieren";
    }
    return item.status === "ok" ? "Ansehen" : "Jetzt bestätigen";
}

/** The deadline next to a status badge or heading that already says "überfällig" or "fällig":
 * "seit 12 Tagen", "in 9 Tagen", "fällig in 8 Monaten"; undeclared: when it was created. */
export function dueShort(
    item: KnowledgeItem,
    now: number = Date.now() / 1000,
): string {
    const due = item.declaration?.next_due_at;
    if (!due) {
        return item.created_at
            ? `erstellt am ${formatDate(item.created_at)}`
            : "–";
    }
    const diff = Math.round((due - now) / DAY);
    if (diff < 0) {
        return `seit ${days(-diff)}`;
    }
    if (diff === 0) {
        return "heute";
    }
    if (diff <= 60) {
        return `in ${days(diff)}`;
    }
    return `fällig in ${Math.round(diff / 30)} Monaten`;
}

export interface Review {
    still_needed: boolean;
    personal_data_reviewed: boolean;
    documents_reviewed: boolean;
    sharing_reviewed: boolean;
}

export const NO_REVIEW: Review = {
    still_needed: false,
    personal_data_reviewed: false,
    documents_reviewed: false,
    sharing_reviewed: false,
};

export function reviewComplete(review: Review): boolean {
    return (
        review.still_needed &&
        review.personal_data_reviewed &&
        review.documents_reviewed &&
        review.sharing_reviewed
    );
}

type EntryFields = Pick<
    Declaration,
    "scope" | "purpose" | "contact" | "personal_data"
>;

/** Preview of the directory entry; access requests go to the contact addresses. */
export function directoryEntryOf(
    item: KnowledgeItem,
    fields: EntryFields,
    confirmedAt: number,
): DirectoryEntry {
    return {
        id: item.id,
        name: item.name,
        description: item.description,
        owner_name: item.owner_name,
        owner_org: [],
        scope: fields.scope,
        scope_label: scopeLabel(fields.scope),
        purpose: fields.purpose,
        contact: fields.contact,
        contacts: contactAddresses(fields.contact),
        personal_data: fields.personal_data,
        confirmed_at: confirmedAt,
        documents: item.documents,
        has_access: false,
    };
}

/** The declaration as it stands, confirmed unchanged with the yearly review answers. */
export function formOf(
    declaration: Declaration,
    review: Review,
): DeclarationForm {
    const {
        scope,
        purpose,
        contact,
        personal_data,
        dsfa_ref,
        dsfa_submitted,
        swa_done,
        head_approval,
    } = declaration;
    return {
        scope,
        purpose,
        contact,
        personal_data,
        dsfa_ref,
        dsfa_submitted,
        swa_done,
        head_approval,
        review: { ...review },
    };
}
