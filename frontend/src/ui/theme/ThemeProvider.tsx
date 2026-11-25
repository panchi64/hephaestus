import { onCleanup, onMount, untrack, type JSX } from "solid-js";
import { applyTheme, preference, syncSystemTheme } from "./theme-store";

/**
 * Reconciles the `data-theme` attribute with the stored preference on mount.
 * The no-flash inline script (`no-flash.ts`) sets the attribute before first
 * paint; this keeps it authoritative after mount and, while the preference is "system", re-resolves it when the OS palette
 * changes.
 */
export function ThemeProvider(props: { children: JSX.Element }): JSX.Element {
  onMount(() => {
    applyTheme(preference());
    if (typeof matchMedia === "undefined") return;
    const mq = matchMedia("(prefers-color-scheme: light)");
    const onChange = () => {
      syncSystemTheme();
      if (preference() === "system") applyTheme("system");
    };
    mq.addEventListener("change", onChange);
    onCleanup(() => mq.removeEventListener("change", onChange));
  });
  return untrack(() => props.children);
}
