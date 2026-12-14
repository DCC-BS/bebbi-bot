// Unsaved input on the current page (the declaration steps). Shared via Nuxt useState so actions
// that leave the page on their own, like signInAgain, ask first instead of finding out afterwards.
const LEAVE_QUESTION =
    "Deine Angaben sind noch nicht gespeichert. Seite trotzdem verlassen?";

export function useUnsavedChanges() {
    return useState<boolean>("unsaved-changes", () => false);
}

/** True when there is nothing to lose, or the user agreed to discard it. */
export function confirmLeave(): boolean {
    return !useUnsavedChanges().value || window.confirm(LEAVE_QUESTION);
}

/** For a component with a form: ask before leaving the page, reloading or closing the tab while
 * `unsavedChanges` is set, and forget the flag when the component goes away. */
export function useUnsavedGuard(): void {
    const unsaved = useUnsavedChanges();
    function warnOnUnload(event: BeforeUnloadEvent): void {
        if (unsaved.value) {
            event.preventDefault();
        }
    }
    onBeforeRouteLeave(() => confirmLeave());
    onMounted(() => window.addEventListener("beforeunload", warnOnUnload));
    onBeforeUnmount(() => {
        window.removeEventListener("beforeunload", warnOnUnload);
        unsaved.value = false;
    });
}
