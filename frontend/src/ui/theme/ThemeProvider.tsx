import { createEffect, onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import { applyTheme, preference, syncSystemTheme } from "./theme-store";

/**
 * Reconciles the `data-theme` attribute with the stored preference. The no-flash
 * inline script (`no-flash.ts`) sets the attribute before first paint; this keeps it
 * authoritative after mount and, while the preference is "system", re-resolves it when
 * the OS palette changes.
 */
export function ThemeProvider(props: { children: JSX.Element }): JSX.Element {
  createEffect(preference, applyTheme);
  onSettled(() => {
    if (typeof matchMedia === "undefined") return;
    const mq = matchMedia("(prefers-color-scheme: light)");
    const onChange = () => {
      syncSystemTheme();
      if (preference() === "system") applyTheme("system");
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  });
  return <>{props.children}</>;
}
