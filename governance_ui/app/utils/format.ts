import type { Me } from "~/types/governance";

/** dd.mm.yyyy of a Unix timestamp in seconds, "–" if there is none. */
export function formatDate(epoch: number | null | undefined): string {
    if (!epoch) {
        return "–";
    }
    return new Date(epoch * 1000).toLocaleDateString("de-CH", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
    });
}

/** "1 Dokument", "3 Dokumente". */
export function count(n: number, one: string, many: string): string {
    return `${n} ${n === 1 ? one : many}`;
}

/** Case-insensitive German string comparator used by tables and lists. */
export function compareText(a: string, b: string): number {
    return a.localeCompare(b, "de", { sensitivity: "base" });
}

/** The first name for "Hallo …" in a mail draft, from Open WebUI's "Last, First"; the name as it is otherwise. */
export function firstName(name: string): string {
    const [last, first] = name.split(",", 2).map((part) => part.trim());
    return first || last || "";
}

/** The first name for the greeting on the start page: Entra's given name, else from Open WebUI's name. */
export function greetingName(me: Me | null): string {
    if (!me) {
        return "";
    }
    return me.given_name.trim() || firstName(me.user.name);
}

/** Two uppercase initials from Open WebUI's "Last, First" or a space-separated name. */
export function initials(name: string): string {
    const trimmed = name.trim();
    if (!trimmed) {
        return "?";
    }
    const commaParts = trimmed
        .split(",", 2)
        .map((part) => part.trim())
        .filter(Boolean);
    const words =
        commaParts.length === 2
            ? [commaParts[1] ?? "", commaParts[0] ?? ""]
            : trimmed.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
        const first = words[0]?.[0] ?? "";
        const last = words[words.length - 1]?.[0] ?? "";
        return (first + last).toUpperCase() || "?";
    }
    return (words[0] ?? "").slice(0, 2).toUpperCase() || "?";
}

/** An Error for useUserFeedback().showError from whatever a catch received. */
export function toError(caught: unknown): Error {
    return caught instanceof Error ? caught : new Error("Unbekannter Fehler");
}
