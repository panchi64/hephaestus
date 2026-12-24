import { createSignal } from "solid-js";
import { isServer } from "@solidjs/web";
import { readLS, removeLS, writeLS } from "~/lib/storage";
import { sanitizeAxis } from "./accent-axis";
import { ACCENT_TOKEN_NAMES, isAccentToken } from "./accents";
import type { AccentToken } from "./accents";
import { normalizeHex } from "./contrast";
import type { ThemeMode } from "./theme-store";

// One `<style>` holds both modes, so a theme flip needs no rewrite, and `html[data-theme]`
// outranks tokens.css in any source order.

export const ACCENT_STORAGE_KEY = "hephaestus:accents";

// Matches the pre-paint script (`no-flash.ts`), whose element the store adopts rather than
// adding a second sheet that would fight it on source order.
const STYLE_ELEMENT_ID = "heph-accent-overrides";

export const THEMES: readonly ThemeMode[] = ["phosphor", "paper"];

/** Sparse: only changed tokens are stored, so the rest follow the shipped palette. */
export type AccentOverrides = Partial<
  Record<ThemeMode, Partial<Record<AccentToken, string>>>
>;

/** Keeps only known tokens holding a real hex colour: `localStorage` is user-writable and
 *  is concatenated into a stylesheet. */
export function sanitize(raw: unknown): AccentOverrides {
  return sanitizeAxis(raw, THEMES, isAccentToken);
}

function readStored(): AccentOverrides {
  if (isServer) return {};
  try {
    return sanitize(JSON.parse(readLS(ACCENT_STORAGE_KEY) ?? "{}"));
  } catch {
    // Only `JSON.parse` can throw; `readLS` answers null when storage is unavailable.
    return {};
  }
}

const [overrides, setOverridesSignal] =
  createSignal<AccentOverrides>(readStored());

/** The CSS the override sheet holds. */
export function serializeOverrides(value: AccentOverrides): string {
  let css = "";
  for (const theme of THEMES) {
    const perTheme = value[theme];
    if (!perTheme) continue;
    let body = "";
    // The known token list, not the object's keys, so nothing unvetted reaches the sheet.
    for (const token of ACCENT_TOKEN_NAMES) {
      const hex = perTheme[token] ? normalizeHex(perTheme[token]!) : null;
      if (hex) body += `--${token}:${hex};`;
    }
    if (body) css += `html[data-theme="${theme}"]{${body}}`;
  }
  return css;
}

function applyOverrides(value: AccentOverrides): void {
  if (isServer || typeof document === "undefined") return;
  const css = serializeOverrides(value);
  let el = document.getElementById(STYLE_ELEMENT_ID);
  if (!el) {
    if (!css) return;
    el = document.createElement("style");
    el.id = STYLE_ELEMENT_ID;
    document.head.appendChild(el);
  }
  el.textContent = css;
}

function persist(value: AccentOverrides): void {
  if (isServer) return;
  if (Object.keys(value).length > 0)
    writeLS(ACCENT_STORAGE_KEY, JSON.stringify(value));
  else removeLS(ACCENT_STORAGE_KEY);
}

/** Repaints now; `persist: false` skips storage while the picker fires `input` events. */
export function update(
  next: AccentOverrides,
  options?: { persist?: boolean },
): void {
  setOverridesSignal(next);
  applyOverrides(next);
  if (options?.persist !== false) persist(next);
}

/** Whether anything is overridden in any theme. */
export function hasAccentOverrides(): boolean {
  const value = overrides();
  return THEMES.some((theme) => Object.keys(value[theme] ?? {}).length > 0);
}

/** Clears every theme's overrides and returns them, for Undo. */
export function resetAllAccents(): AccentOverrides {
  const previous = overrides();
  update({});
  return previous;
}

/** Put what a reset cleared back, except a color picked since. */
export function restoreAccents(cleared: AccentOverrides): void {
  const now = overrides();
  update(
    sanitize({
      phosphor: { ...cleared.phosphor, ...now.phosphor },
      paper: { ...cleared.paper, ...now.paper },
    }),
  );
}

export { overrides as accentOverrides };
