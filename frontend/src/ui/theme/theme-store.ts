import { createSignal } from "solid-js";
import { isServer } from "@solidjs/web";

// The preference resolves to a palette written to `<html data-theme>`, which tokens.css
// reads; ThemeProvider re-resolves "system" on OS changes.
export type ThemeMode = "phosphor" | "paper";
export type ThemePreference = ThemeMode | "system";

export const THEME_STORAGE_KEY = "hephaestus:theme";
export const DEFAULT_THEME: ThemeMode = "phosphor";
export const DEFAULT_PREFERENCE: ThemePreference = "phosphor";

function readStored(): ThemePreference {
  if (isServer || typeof localStorage === "undefined")
    return DEFAULT_PREFERENCE;
  const stored = localStorage.getItem(THEME_STORAGE_KEY);
  return stored === "phosphor" || stored === "paper" || stored === "system"
    ? stored
    : DEFAULT_PREFERENCE;
}

/** The OS palette, read once and not reactive. */
export function systemTheme(): ThemeMode {
  if (isServer || typeof matchMedia === "undefined") return DEFAULT_THEME;
  return matchMedia("(prefers-color-scheme: light)").matches
    ? "paper"
    : "phosphor";
}

// A reactive mirror of the OS palette, so `resolveTheme` re-runs when the OS flips.
const [systemMode, setSystemMode] = createSignal<ThemeMode>(systemTheme());

/** Re-read the OS palette into the reactive mirror; call on a media change. */
export function syncSystemTheme(): void {
  setSystemMode(systemTheme());
}

export function resolveTheme(pref: ThemePreference): ThemeMode {
  return pref === "system" ? systemMode() : pref;
}

const [preference, setPreferenceSignal] =
  createSignal<ThemePreference>(readStored());

export function applyTheme(pref: ThemePreference): void {
  if (isServer) return;
  document.documentElement.dataset.theme = resolveTheme(pref);
}

export function setTheme(pref: ThemePreference): void {
  setPreferenceSignal(pref);
  if (!isServer && typeof localStorage !== "undefined") {
    localStorage.setItem(THEME_STORAGE_KEY, pref);
  }
  applyTheme(pref);
}

export { preference };
