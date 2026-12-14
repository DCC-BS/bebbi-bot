// Role request status labels and state machine for the role page, start page, and admin view.
// Same rules as the API (bebbi_bot_governance/api.py request_role, acknowledge).
import type {
    Me,
    RoleRequest,
    RoleRequestKind,
    RoleRequestStatus,
} from "~/types/governance";
import type { StatusLabel } from "~/utils/knowledge";

export const ROLE_REQUEST_STATUS: Record<RoleRequestStatus, StatusLabel> = {
    requested: { label: "Beantragt", color: "info" },
    // A step of the earlier flow (the head of the Dienststelle had confirmed); DCC grants it like a new request.
    approved: { label: "Beantragt, Leitung bestätigt", color: "info" },
    granted: { label: "Rolle erteilt", color: "success" },
    rejected: { label: "Abgelehnt", color: "error" },
    withdrawn: { label: "Zurückgezogen", color: "neutral" },
    returned: { label: "Rolle abgegeben", color: "neutral" },
};

/** How a role request came about, before its date ("eingereicht am …"). */
export const ROLE_REQUEST_KIND: Record<RoleRequestKind, string> = {
    request: "eingereicht",
    acknowledgement: "Pflichten bestätigt",
    recorded: "vom DCC als gültig erfasst",
};

/** Badge label for active knowledge admins, by how the role was confirmed. */
export const GRANTED_LABEL: Record<RoleRequestKind, string> = {
    request: "Erteilt über Antrag",
    acknowledgement: "Pflichten bestätigt",
    recorded: "Vom DCC erfasst",
};

/** Requested (or "approved" by the head of the Dienststelle, a step of the earlier flow): waiting on DCC. */
export function isOpenRequest(request: RoleRequest): boolean {
    return request.status === "requested" || request.status === "approved";
}

export const ROLE_STEPS = [
    "Antrag stellen",
    "Rolle erteilt",
    "Nächste Anmeldung",
];
/** The step in which the granted role waits for the user's next login. */
export const LOGIN_STEP = 2;
/** The same steps once done. */
export const ROLE_STEPS_DONE = [
    "Antrag gestellt",
    "Rolle erteilt",
    "Angemeldet",
];

export interface RoleRequestState {
    /** Index into ROLE_STEPS of the step in progress; ROLE_STEPS.length when the user has the role. */
    step: number;
    /** A request is under way: the user waits for someone else. */
    waiting: boolean;
    title: string;
    next: string;
}

/** A knowledge admin without a granted request (the role came before this page): they confirm the duties once. */
export function needsAcknowledgement(me: Me | null): boolean {
    return (
        !!me?.is_knowledge_admin &&
        !me.return_pending &&
        !me.requests.some((r) => r.status === "granted")
    );
}

export function roleRequestState(me: Me | null): RoleRequestState {
    // Handed back: the role stays until the next login, then it can be requested again.
    if (me?.return_pending) {
        return {
            step: 0,
            waiting: true,
            title: "Du hast die Rolle abgegeben",
            next: "Sie entfällt mit Deiner nächsten Anmeldung bei Bebbi Bot. Danach kannst Du sie hier wieder beantragen.",
        };
    }
    // Admins have every right of the role already; the API refuses their request.
    if (me?.is_knowledge_admin || me?.is_admin) {
        return {
            step: ROLE_STEPS.length,
            waiting: false,
            title: "Du hast die Rolle.",
            next: "",
        };
    }
    const requests = me?.requests ?? [];
    if (requests.some(isOpenRequest)) {
        return {
            step: 1,
            waiting: true,
            title: "Dein Antrag liegt beim DCC",
            next: "Das DCC prüft Deinen Antrag und nimmt Dich in die Gruppe der Wissensspeicher-Admins auf. Du musst nichts tun. Die Hinweise und Pflichten erhältst Du zusätzlich per E-Mail.",
        };
    }
    // grant_pending: the API's window (bebbi_bot_governance/policy.py GRANT_PENDING_DAYS), not a copy of it here.
    if (requests.some((r) => r.grant_pending)) {
        return {
            step: LOGIN_STEP,
            waiting: true,
            title: "Die Rolle wurde Dir erteilt",
            next: `Melde Dich bei Bebbi Bot ab und wieder an. Danach gilt die Rolle. Fehlt sie dann noch, schreibe an ${DCC_MAIL}.`,
        };
    }
    return { step: 0, waiting: false, title: "", next: "" };
}
