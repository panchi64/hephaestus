/** WCAG contrast maths, for the accent editor's legibility warning (§12). Free of the DOM, so
 *  it can answer for the mode that isn't on screen. */

import type { ThemeMode } from "./theme-store";

/** The `--bg` of each mode, from tokens.css. */
export const MODE_BG: Record<ThemeMode, string> = {
  phosphor: "#000000",
  paper: "#ffffff",
};

/** The system's accent contrast floor (§12). */
export const ACCENT_CONTRAST_FLOOR = 4.5;

/** `#rgb` or `#rrggbb`, with or without the hash and in any case, as `#rrggbb`; null when it
 *  isn't a hex colour. */
export function normalizeHex(input: string): string | null {
  const hex = input.trim().replace(/^#/, "").toLowerCase();
  if (/^[0-9a-f]{3}$/.test(hex))
    return `#${hex[0]}${hex[0]}${hex[1]}${hex[1]}${hex[2]}${hex[2]}`;
  if (/^[0-9a-f]{6}$/.test(hex)) return `#${hex}`;
  return null;
}

/** One sRGB channel (0–255) linearized per WCAG 2.x. */
function linearize(channel: number): number {
  const c = channel / 255;
  return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

/** WCAG relative luminance, 0 (black) to 1 (white). Null for a value that isn't a hex
 *  colour. */
export function relativeLuminance(hex: string): number | null {
  const normalized = normalizeHex(hex);
  if (!normalized) return null;
  const r = linearize(parseInt(normalized.slice(1, 3), 16));
  const g = linearize(parseInt(normalized.slice(3, 5), 16));
  const b = linearize(parseInt(normalized.slice(5, 7), 16));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two colours in either order, 1 to 21. Null if either isn't a
 *  colour. */
export function contrastRatio(a: string, b: string): number | null {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  if (la === null || lb === null) return null;
  const [lighter, darker] = la >= lb ? [la, lb] : [lb, la];
  return (lighter + 0.05) / (darker + 0.05);
}

/** An accent's ratio against what it is seen with, rounded to one decimal for display: the
 *  mode's background, or `text` for an accent that is a fill. Null if `hex` isn't a colour. */
export function accentContrast(
  hex: string,
  mode: ThemeMode,
  text: string = MODE_BG[mode],
): number | null {
  const ratio = contrastRatio(hex, text);
  return ratio === null ? null : Math.round(ratio * 10) / 10;
}

/** Whether `accentContrast` clears §12's floor. Judged on the rounded ratio, so the verdict
 *  agrees with the figure shown beside it. A value that isn't a colour passes: its problem
 *  isn't contrast. */
export function meetsAccentFloor(
  hex: string,
  mode: ThemeMode,
  text?: string,
): boolean {
  const ratio = accentContrast(hex, mode, text);
  return ratio === null || ratio >= ACCENT_CONTRAST_FLOOR;
}
