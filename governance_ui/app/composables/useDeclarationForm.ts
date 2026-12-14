// Reactive state, validation, step navigation, and dirty tracking for DeclarationWizard.
import type {
    DeclarationForm,
    KnowledgeItem,
    ScopeOption,
} from "~/types/governance";
import type { Review } from "~/utils/knowledge";

export const DECLARATION_STEPS = [
    "Inhalt",
    "Datenschutz",
    "Sichtbarkeit",
    "Bestätigen",
];
export const DECLARATION_STEP_DESCRIPTIONS = [
    "Zweck & Kontakt",
    "Personendaten, DSFA, SWA",
    "Verzeichnis-Reichweite",
    "Freigabe & Abschluss",
];

interface WizardState {
    scope: number;
    purpose: string;
    contact: string;
    personal_data: boolean | null;
    dsfa_ref: string;
    dsfa_submitted: boolean;
    swa_done: boolean;
    head_approval: string;
    review: Review;
}

function stateEquals(a: WizardState, b: WizardState): boolean {
    return (
        a.scope === b.scope &&
        a.purpose === b.purpose &&
        a.contact === b.contact &&
        a.personal_data === b.personal_data &&
        a.dsfa_ref === b.dsfa_ref &&
        a.dsfa_submitted === b.dsfa_submitted &&
        a.swa_done === b.swa_done &&
        a.head_approval === b.head_approval &&
        a.review.still_needed === b.review.still_needed &&
        a.review.personal_data_reviewed === b.review.personal_data_reviewed &&
        a.review.documents_reviewed === b.review.documents_reviewed &&
        a.review.sharing_reviewed === b.review.sharing_reviewed
    );
}

export function useDeclarationForm(
    props: {
        item: KnowledgeItem;
        scopeOptions: ScopeOption[];
        isAdmin: boolean;
        correction?: boolean;
    },
    onSubmit: (form: DeclarationForm) => void,
) {
    const declaration = props.item.declaration;
    const renewal = declaration !== null && !props.correction;
    const outdated = scopeOutdated(declaration, props.scopeOptions);

    const options = computed<ScopeOption[]>(() => {
        const list = [...props.scopeOptions];
        // Only an admin may keep a scope outside the owner's org unit; the owner chooses again.
        if (declaration && outdated && props.isAdmin) {
            list.push({
                scope: declaration.scope,
                label: scopeLabel(declaration.scope),
            });
        }
        return list;
    });

    function initialScope(): number {
        if (declaration) {
            const index = options.value.findIndex((o) =>
                sameScope(o.scope, declaration.scope),
            );
            if (index >= 0) {
                return index;
            }
        }
        // Default: the first level below the Departement, or the deepest one the user has.
        return Math.min(2, options.value.length - 1);
    }

    /** The contact to start with: the declared one, the canton addresses in a contact declared before only addresses
     * were taken, or the owner's address. */
    function initialContact(): string {
        if (declaration && !contactProblem(declaration.contact)) {
            return declaration.contact;
        }
        const found = cantonAddressesIn(declaration?.contact ?? "");
        if (found.length) {
            return found.join(", ");
        }
        return cantonAddressesIn(props.item.owner_email).join(", ");
    }

    const step = ref(0);
    const tried = ref(false);
    const initial: WizardState = {
        scope: initialScope(),
        purpose: declaration?.purpose ?? "",
        contact: initialContact(),
        // New declarations start unanswered: the owner has to say yes or no.
        personal_data: (declaration?.personal_data ?? null) as boolean | null,
        dsfa_ref: declaration?.dsfa_ref ?? "",
        dsfa_submitted: declaration?.dsfa_submitted ?? false,
        swa_done: declaration?.swa_done ?? false,
        head_approval: declaration?.head_approval ?? "",
        review: { ...NO_REVIEW },
    };
    const state = reactive<WizardState>({
        ...initial,
        review: { ...initial.review },
    });

    // The page asks before leaving once anything differs from what was loaded.
    const unsaved = useUnsavedChanges();
    watch(
        state,
        () => {
            unsaved.value = !stateEquals(state, initial);
        },
        { deep: true },
    );
    useUnsavedGuard();

    // Radio values are strings; unanswered (null) shows no choice.
    const personalDataAnswer = computed({
        get: () =>
            state.personal_data === null
                ? undefined
                : state.personal_data
                  ? "yes"
                  : "no",
        set: (value: string | undefined) => {
            state.personal_data = value === undefined ? null : value === "yes";
        },
    });

    const allowedScopes = computed(() =>
        options.value
            .map((option, index) => ({ option, index }))
            .filter(
                ({ option }) =>
                    !state.personal_data ||
                    option.scope.length >= PERSONAL_DATA_MIN_SCOPE,
            ),
    );
    const scopeItems = computed(() =>
        options.value.map((option, index) => {
            const allowed =
                !state.personal_data ||
                option.scope.length >= PERSONAL_DATA_MIN_SCOPE;
            return {
                label: option.label,
                value: index,
                disabled: !allowed,
                description: allowed
                    ? undefined
                    : "Wegen Personendaten nicht wählbar (Datenpool-Verbot – mindestens Dienststelle erforderlich).",
            };
        }),
    );

    // Personal data rules out the wider scopes: move to the widest one still allowed.
    watch(
        () => state.personal_data,
        () => {
            if (
                !allowedScopes.value.some(({ index }) => index === state.scope)
            ) {
                state.scope = allowedScopes.value[0]?.index ?? -1;
            }
        },
    );

    const selectedScope = computed(
        () => options.value[state.scope]?.scope ?? [],
    );

    /** Why no scope fits personal data: the org unit is unknown, or Entra has only the Departement. */
    function personalDataScopeProblem(): string {
        const deepest = Math.max(
            0,
            ...options.value.map((o) => o.scope.length),
        );
        return deepest === 0
            ? "Bei Personendaten muss mindestens die Dienststelle gewählt werden. Deine Organisationseinheit ist jedoch noch nicht bekannt und wird bei der nächsten Anmeldung übernommen."
            : `Bei Personendaten muss mindestens die Dienststelle gewählt werden. In Deinem Microsoft-Profil ist jedoch nur das Departement hinterlegt (Feld «Abteilung» ist leer). Bitte wende Dich an ${DCC_MAIL}.`;
    }

    /** What is missing per step, as messages shown next to the fields. */
    const problems = computed(() => {
        const found: Record<number, Record<string, string>> = {
            0: {},
            1: {},
            2: {},
            3: {},
        };
        const add = (stepIndex: number, field: string, message: string) => {
            (found[stepIndex] as Record<string, string>)[field] = message;
        };
        if (!state.purpose.trim())
            add(0, "purpose", "Bitte den Zweck angeben.");
        const contact = contactProblem(state.contact);
        if (contact) add(0, "contact", contact);
        if (state.personal_data === null)
            add(1, "personal_data", "Bitte wähle Ja oder Nein.");
        if (state.personal_data && !state.dsfa_ref.trim())
            add(1, "dsfa_ref", "Bitte angeben, wo die DSFA abgelegt ist.");
        if (state.personal_data && !state.dsfa_submitted) {
            add(
                1,
                "dsfa_submitted",
                "Ohne DSFA und Vorabkonsultation darf der Wissensspeicher keine Personendaten enthalten.",
            );
        }
        if (!state.swa_done)
            add(
                1,
                "swa_done",
                "Ohne unterzeichnete SWA kann der Wissensspeicher nicht deklariert werden.",
            );
        if (!allowedScopes.value.some(({ index }) => index === state.scope)) {
            add(
                2,
                "scope",
                state.personal_data
                    ? personalDataScopeProblem()
                    : "Bitte die Sichtbarkeit wählen.",
            );
        }
        if (!state.head_approval.trim())
            add(
                3,
                "head_approval",
                "Bitte die Bestätigung der Leitung angeben.",
            );
        if (renewal && !reviewComplete(state.review)) {
            add(3, "review", "Bitte bestätige alle Prüfpunkte.");
        }
        return found;
    });

    function problem(field: string): string | undefined {
        return tried.value ? problems.value[step.value]?.[field] : undefined;
    }

    function submit(): void {
        const form: DeclarationForm = {
            scope: selectedScope.value,
            purpose: state.purpose,
            contact: state.contact,
            personal_data: state.personal_data === true,
            dsfa_ref: state.personal_data ? state.dsfa_ref : "",
            dsfa_submitted:
                state.personal_data === true && state.dsfa_submitted,
            swa_done: state.swa_done,
            head_approval: state.head_approval,
        };
        if (renewal) {
            form.review = { ...state.review };
        }
        onSubmit(form);
    }

    function next(beforeValidate?: () => void): void {
        beforeValidate?.();
        tried.value = true;
        if (Object.keys(problems.value[step.value] ?? {}).length) {
            return;
        }
        tried.value = false;
        if (step.value < DECLARATION_STEPS.length - 1) {
            step.value++;
            return;
        }
        submit();
    }

    function back(): void {
        tried.value = false;
        step.value = Math.max(0, step.value - 1);
    }

    // A correction keeps the confirmation date (the server leaves it), everything else confirms today.
    const preview = computed(() =>
        directoryEntryOf(
            props.item,
            {
                ...state,
                scope: selectedScope.value,
                personal_data: state.personal_data === true,
            },
            props.correction && declaration
                ? declaration.confirmed_at
                : Math.floor(Date.now() / 1000),
        ),
    );

    return {
        declaration,
        renewal,
        outdated,
        step,
        state,
        personalDataAnswer,
        scopeItems,
        selectedScope,
        problem,
        next,
        back,
        preview,
    };
}
