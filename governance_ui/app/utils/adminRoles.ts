// Pure grouping, entry building, filtering, and sorting for the admin Roles tab.
import type {
    AdminView,
    KnowledgeAdmin,
    RoleRequest,
} from "~/types/governance";

export type RoleCounterKey =
    | "requested"
    | "not_in_group"
    | "no_request"
    | "active";
export type RoleStateFilter = "all" | "attention" | RoleCounterKey | "closed";
export type RoleSort = "urgency" | "name" | "org" | "knowledge" | "date";
export type SortDir = "asc" | "desc";

export interface RoleTasks {
    requested: RoleRequest[];
    not_in_group: RoleRequest[];
    no_request: KnowledgeAdmin[];
    active: KnowledgeAdmin[];
    closed: RoleRequest[];
}

export const ROLE_COUNTERS: {
    key: RoleCounterKey;
    label: string;
    hint: string;
    tone: "primary" | "info" | "warning" | "success";
}[] = [
    {
        key: "requested",
        label: "Rolle erteilen",
        hint: "In Entra-Gruppe aufnehmen",
        tone: "primary",
    },
    {
        key: "not_in_group",
        label: "Erteilt, nicht in Gruppe",
        hint: "Noch nicht neu angemeldet oder Entra-Gruppe fehlt",
        tone: "info",
    },
    {
        key: "no_request",
        label: "Pflichten nicht bestätigt",
        hint: "In der Gruppe, ohne erteilten Antrag",
        tone: "warning",
    },
    {
        key: "active",
        label: "Bestätigte Admins",
        hint: "In der Gruppe, Pflichten bestätigt",
        tone: "success",
    },
];

export const ROLE_SORT_OPTIONS = [
    { label: "Sortierung: Dringlichkeit", value: "urgency" },
    { label: "Sortierung: Name", value: "name" },
    { label: "Sortierung: Organisationseinheit", value: "org" },
    { label: "Sortierung: Wissensspeicher (Anzahl)", value: "knowledge" },
    { label: "Sortierung: Datum", value: "date" },
];

interface RoleEntryBase {
    id: string;
    knowledgeCount: number;
    sortName: string;
    sortOrg: string;
    sortDate: number;
    urgency: number;
    searchText: string;
}

export type RoleEntry =
    | (RoleEntryBase & {
          kind: "requested" | "not_in_group" | "closed";
          request: RoleRequest;
      })
    | (RoleEntryBase & {
          kind: "no_request" | "active";
          admin: KnowledgeAdmin;
      });

export function groupRoleTasks(view: AdminView | null): RoleTasks {
    const requests = view?.requests ?? [];
    const admins = view?.knowledge_admins ?? [];
    const members = new Set(admins.map((m) => m.id));
    const granted = new Set(
        requests.filter((r) => r.status === "granted").map((r) => r.user_id),
    );
    return {
        // Open requests, also those "approved" by the head of the Dienststelle under the earlier flow.
        requested: requests.filter(isOpenRequest),
        // Granted, but the group has not arrived: no login since, or the Entra change was missed.
        not_in_group: requests.filter(
            (r) => r.grant_pending && !members.has(r.user_id),
        ),
        // In the group without a granted request: DCC records them or mails them to confirm the duties.
        // Not those who handed the role back: they leave the group with their next login.
        no_request: admins.filter(
            (m) =>
                !m.granted_request && !granted.has(m.id) && !m.return_pending,
        ),
        // Active knowledge admins in the Entra group with a confirmed/granted role.
        active: admins.filter((m) => m.granted_request || granted.has(m.id)),
        // Rejected, withdrawn, returned, or historic granted requests whose user is no longer in the group.
        closed: requests.filter(
            (r) =>
                r.status === "rejected" ||
                r.status === "withdrawn" ||
                r.status === "returned" ||
                (r.status === "granted" &&
                    !r.grant_pending &&
                    !members.has(r.user_id)),
        ),
    };
}

function makeSearchText(parts: (string | null | undefined)[]): string {
    return parts.filter(Boolean).join(" ").toLowerCase();
}

export function buildRoleEntries(
    view: AdminView,
    tasks: RoleTasks,
): RoleEntry[] {
    const kMap = new Map<string, number>();
    for (const item of view.knowledge) {
        kMap.set(item.user_id, (kMap.get(item.user_id) ?? 0) + 1);
    }
    const gMap = new Map<string, number>();
    for (const r of view.requests) {
        if (r.status === "granted") {
            const prev = gMap.get(r.user_id) ?? 0;
            if (r.updated_at > prev) {
                gMap.set(r.user_id, r.updated_at);
            }
        }
    }

    const requestEntry = (
        kind: "requested" | "not_in_group" | "closed",
        prefix: string,
        r: RoleRequest,
        sortDate: number,
        urgency: number,
        extraSearch: (string | null | undefined)[],
    ): RoleEntry => {
        const org = r.user_org.length ? scopeLabel(r.user_org) : "";
        return {
            kind,
            id: `${prefix}:${r.id}`,
            request: r,
            knowledgeCount: kMap.get(r.user_id) ?? 0,
            sortName: r.user_name || r.user_email || "",
            sortOrg: org,
            sortDate,
            urgency,
            searchText: makeSearchText([
                r.user_name,
                r.user_email,
                org,
                r.note,
                r.head_name,
                ...extraSearch,
            ]),
        };
    };

    const adminEntry = (
        kind: "no_request" | "active",
        prefix: string,
        admin: KnowledgeAdmin,
        sortDate: number,
        urgency: number,
        extraSearch: string[],
    ): RoleEntry => {
        const org = admin.org.length ? scopeLabel(admin.org) : "";
        return {
            kind,
            id: `${prefix}:${admin.id}`,
            admin,
            knowledgeCount: admin.knowledge,
            sortName: admin.name || admin.email || "",
            sortOrg: org,
            sortDate,
            urgency,
            searchText: makeSearchText([
                admin.name,
                admin.email,
                org,
                ...extraSearch,
            ]),
        };
    };

    return [
        ...tasks.requested.map((r) =>
            requestEntry("requested", "req", r, r.created_at, 0, [
                ROLE_REQUEST_STATUS[r.status].label,
                "Rolle erteilen offen beantragt",
            ]),
        ),
        ...tasks.not_in_group.map((r) =>
            requestEntry("not_in_group", "pending", r, r.updated_at, 1, [
                "Erteilt nicht in Gruppe",
            ]),
        ),
        ...tasks.no_request.map((admin) =>
            adminEntry(
                "no_request",
                "unack",
                admin,
                admin.ack_mail?.requested_at ?? 0,
                2,
                ["Wissensspeicher-Admin Pflichten nicht bestätigt"],
            ),
        ),
        ...tasks.active.map((admin) =>
            adminEntry("active", "active", admin, gMap.get(admin.id) ?? 0, 3, [
                GRANTED_LABEL[admin.granted_kind ?? "request"],
                "Wissensspeicher-Admin Bestätigte Admins",
            ]),
        ),
        ...tasks.closed.map((r) =>
            requestEntry(
                "closed",
                "closed",
                r,
                r.updated_at || r.created_at,
                4,
                [ROLE_REQUEST_STATUS[r.status].label],
            ),
        ),
    ];
}

export function compareRoleEntries(
    a: RoleEntry,
    b: RoleEntry,
    sort: RoleSort,
    sortDir: SortDir,
): number {
    const dir = sortDir === "asc" ? 1 : -1;
    switch (sort) {
        case "name":
            return dir * compareText(a.sortName, b.sortName);
        case "org": {
            if (!a.sortOrg && b.sortOrg) return 1;
            if (a.sortOrg && !b.sortOrg) return -1;
            return (
                dir *
                (compareText(a.sortOrg, b.sortOrg) ||
                    compareText(a.sortName, b.sortName))
            );
        }
        case "knowledge":
            return (
                dir * (a.knowledgeCount - b.knowledgeCount) ||
                compareText(a.sortName, b.sortName)
            );
        case "date":
            return (
                dir * (a.sortDate - b.sortDate) ||
                compareText(a.sortName, b.sortName)
            );
        default:
            return (
                dir *
                (a.urgency - b.urgency ||
                    b.sortDate - a.sortDate ||
                    compareText(a.sortName, b.sortName))
            );
    }
}

export function filterRoleEntries(
    entries: RoleEntry[],
    state: RoleStateFilter,
    query: string,
    sort: RoleSort,
    sortDir: SortDir,
): RoleEntry[] {
    const q = query.trim().toLowerCase();
    return entries
        .filter((entry) => {
            if (state === "attention") {
                if (
                    entry.kind !== "requested" &&
                    entry.kind !== "not_in_group" &&
                    entry.kind !== "no_request"
                ) {
                    return false;
                }
            } else if (state !== "all" && entry.kind !== state) {
                return false;
            }
            return !q || entry.searchText.includes(q);
        })
        .sort((a, b) => compareRoleEntries(a, b, sort, sortDir));
}
