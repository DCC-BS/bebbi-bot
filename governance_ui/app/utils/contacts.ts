// The contact of a knowledge base: e-mail addresses of the canton or Riehen (one of CONTACT_DOMAINS or a subdomain),
// which the directory turns into a mailto link. Same rules as the server (bebbi_bot_governance/org.py _contact); the
// server decides.
const ADDRESS =
    /^[a-z0-9_%+'-]+(?:\.[a-z0-9_%+'-]+)*@(?:[a-z0-9-]+\.)*(?:bs|riehen)\.ch$/i;

/** The addresses of a contact field, in order; commas, semicolons and spaces separate them. */
export function contactAddresses(value: string): string[] {
    return value.split(/[\s,;]+/).filter(Boolean);
}

/** What is wrong with a contact field, or "" when the server will take it. */
export function contactProblem(value: string): string {
    if (value.length > CONTACT_LIMIT) {
        return `Höchstens ${CONTACT_LIMIT} Zeichen.`;
    }
    const addresses = [
        ...new Set(contactAddresses(value).map((a) => a.toLowerCase())),
    ];
    if (!addresses.length) {
        return "Bitte mindestens eine E-Mail-Adresse angeben.";
    }
    const invalid = addresses.find(
        (a) => a.length > EMAIL_MAX_LENGTH || !ADDRESS.test(a),
    );
    if (invalid) {
        return `«${invalid}» ist keine E-Mail-Adresse des Kantons oder von Riehen (${CONTACT_HINT}).`;
    }
    if (addresses.length > CONTACT_MAX) {
        return `Höchstens ${CONTACT_MAX} E-Mail-Adressen.`;
    }
    return "";
}

/** The canton addresses in a free text: the start value when a declaration from before this rule is changed. */
export function cantonAddressesIn(text: string): string[] {
    const found = text.match(/[^\s<>()[\],;:"]+@[^\s<>()[\],;:"]+/g) ?? [];
    return [
        ...new Set(
            found.map((a) => a.toLowerCase()).filter((a) => ADDRESS.test(a)),
        ),
    ];
}
