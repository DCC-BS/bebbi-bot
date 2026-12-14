// Governance limits and defaults mirrored from image/site-packages/bebbi_bot_governance/policy.py
// (the server enforces the authoritative copy).
export const CONTACT_DOMAINS = ["bs.ch", "riehen.ch"] as const;
export const CONTACT_HINT = CONTACT_DOMAINS.map((d) => `…@${d}`).join(" oder ");
export const CONTACT_MAX = 10;
export const CONTACT_LIMIT = 1000;
export const EMAIL_MAX_LENGTH = 254;
export const NOTE_LIMIT = 1000;
export const TEXT_LIMITS = {
    purpose: 2000,
    dsfa_ref: 300,
    head_approval: 300,
} as const;
/** Personal data needs at least Departement and Dienststelle (policy.PERSONAL_DATA_MIN_SCOPE). */
export const PERSONAL_DATA_MIN_SCOPE = 2;
export const DUE_SOON_DAYS = 30;
export const DCC_MAIL = "dcc@bs.ch";
