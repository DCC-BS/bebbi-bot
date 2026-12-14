// Pure org-tree building, filtering, and sorting for the Verzeichnis page.
import type { TreeItem } from "@nuxt/ui";

export const DIRECTORY_ALL = "*";
export const DIRECTORY_NO_UNIT = "Organisationseinheit unbekannt";

export interface OrgTreeItem extends TreeItem {
    id: string;
    label: string;
    dep: string;
    ds: string;
    count: number;
    children?: OrgTreeItem[];
}

export function directoryUnitOf(entry: OrgPlaced): string {
    return entry.owner_org.length
        ? scopeLabel(entry.owner_org.slice(0, 2))
        : DIRECTORY_NO_UNIT;
}

function unitRank(unit: string, ownOrg: string[]): number {
    if (unit === DIRECTORY_NO_UNIT) {
        return 3;
    }
    if (
        ownOrg.length &&
        unit.toLowerCase() === scopeLabel(ownOrg.slice(0, 2)).toLowerCase()
    ) {
        return 0;
    }
    const dep = ownOrg[0]?.toLowerCase();
    return dep &&
        (unit.toLowerCase() === dep ||
            unit.toLowerCase().startsWith(`${dep} \\`))
        ? 1
        : 2;
}

function compareDeps(a: string, b: string, ownOrg: string[]): number {
    const ownDep = ownOrg[0]?.toLowerCase() ?? "";
    const aOwn = ownDep && a.toLowerCase() === ownDep ? 0 : 1;
    const bOwn = ownDep && b.toLowerCase() === ownDep ? 0 : 1;
    return aOwn - bOwn || a.localeCompare(b, "de");
}

function compareDienststellen(
    dep: string,
    a: string,
    b: string,
    ownOrg: string[],
): number {
    const ownDs =
        ownOrg[0]?.toLowerCase() === dep.toLowerCase()
            ? (ownOrg[1]?.toLowerCase() ?? "")
            : "";
    const aOwn = ownDs && a.toLowerCase() === ownDs ? 0 : 1;
    const bOwn = ownDs && b.toLowerCase() === ownDs ? 0 : 1;
    return aOwn - bOwn || a.localeCompare(b, "de");
}

/** Anything placed in the org tree by the org unit it belongs to (a directory entry's owner, a person). */
export interface OrgPlaced {
    owner_org: string[];
}

export function buildOrgTree(
    entries: OrgPlaced[],
    ownOrg: string[],
    selectedDep: string,
    selectedDs: string,
    allLabel = "Alle sichtbaren",
): OrgTreeItem[] {
    const byDep = new Map<string, OrgPlaced[]>();
    for (const entry of entries) {
        const dep = entry.owner_org[0] || "";
        if (!dep) continue;
        byDep.set(dep, [...(byDep.get(dep) ?? []), entry]);
    }
    if (
        selectedDep !== DIRECTORY_ALL &&
        selectedDep !== DIRECTORY_NO_UNIT &&
        !byDep.has(selectedDep)
    ) {
        byDep.set(selectedDep, []);
    }

    const depNodes: OrgTreeItem[] = [...byDep.entries()]
        .sort(([a], [b]) => compareDeps(a, b, ownOrg))
        .map(([dep, depEntries]) => {
            const byDs = new Map<string, number>();
            for (const entry of depEntries) {
                const ds = entry.owner_org[1] || "";
                if (ds) {
                    byDs.set(ds, (byDs.get(ds) ?? 0) + 1);
                }
            }
            if (
                selectedDep === dep &&
                selectedDs !== DIRECTORY_ALL &&
                !byDs.has(selectedDs)
            ) {
                byDs.set(selectedDs, 0);
            }
            const children: OrgTreeItem[] = [...byDs.entries()]
                .sort(([a], [b]) => compareDienststellen(dep, a, b, ownOrg))
                .map(([ds, count]) => ({
                    id: `${dep}::${ds}`,
                    label: ds,
                    dep,
                    ds,
                    count,
                }));

            return {
                id: dep,
                label: dep,
                icon: "i-lucide-building-2",
                dep,
                ds: DIRECTORY_ALL,
                count: depEntries.length,
                defaultExpanded: true,
                children: children.length ? children : undefined,
            };
        });

    const unknownCount = entries.filter((e) => !e.owner_org[0]).length;
    if (unknownCount || selectedDep === DIRECTORY_NO_UNIT) {
        depNodes.push({
            id: DIRECTORY_NO_UNIT,
            label: DIRECTORY_NO_UNIT,
            icon: "i-lucide-help-circle",
            dep: DIRECTORY_NO_UNIT,
            ds: DIRECTORY_ALL,
            count: unknownCount,
        });
    }

    return [
        {
            id: DIRECTORY_ALL,
            label: allLabel,
            icon: "i-lucide-landmark",
            dep: DIRECTORY_ALL,
            ds: DIRECTORY_ALL,
            count: entries.length,
        },
        ...depNodes,
    ];
}

export function findSelectedTreeNode(
    treeItems: OrgTreeItem[],
    dep: string,
    ds: string,
): OrgTreeItem | undefined {
    if (dep === DIRECTORY_ALL) {
        return treeItems[0];
    }
    const parent = treeItems.find(
        (item) => item.dep === dep && item.ds === DIRECTORY_ALL,
    );
    if (!parent) {
        return treeItems[0];
    }
    if (ds !== DIRECTORY_ALL) {
        return parent.children?.find((child) => child.ds === ds) ?? parent;
    }
    return parent;
}

export function matchesOrgFilter(
    ownerOrg: string[],
    dep: string,
    ds: string,
): boolean {
    if (dep === DIRECTORY_NO_UNIT) {
        if (ownerOrg[0]) return false;
    } else if (dep !== DIRECTORY_ALL && ownerOrg[0] !== dep) {
        return false;
    }
    if (ds !== DIRECTORY_ALL && ownerOrg[1] !== ds) {
        return false;
    }
    return true;
}

/** Sorted by org unit (own unit first, then own Departement, the rest, unknown last), then by name. */
export function sortDirectoryEntries<T extends OrgPlaced & { name: string }>(
    entries: T[],
    ownOrg: string[],
): T[] {
    return [...entries].sort((a, b) => {
        const ua = directoryUnitOf(a);
        const ub = directoryUnitOf(b);
        return (
            unitRank(ua, ownOrg) - unitRank(ub, ownOrg) ||
            ua.localeCompare(ub, "de") ||
            a.name.localeCompare(b.name, "de")
        );
    });
}
