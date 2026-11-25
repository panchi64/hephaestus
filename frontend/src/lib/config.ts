/**
 * Runtime configuration for the backend seam.
 *
 * The frontend makes no assumption about who serves it — the backend is a
 * separate origin reached over an absolute base URL. The page shell carries it
 * (`tooling/document.ts`, from `PUBLIC_API_BASE`); outside a page, in tests and
 * tooling, it is the local dev backend.
 */
export const DEFAULT_API_BASE = "http://127.0.0.1:8000";

export const API_BASE_META = "hephaestus:api-base";

export const API_BASE: string =
  globalThis.document?.querySelector<HTMLMetaElement>(
    `meta[name="${API_BASE_META}"]`,
  )?.content ?? DEFAULT_API_BASE;

/** False only in a production build; true in the dev server and under `bun test`.
 *  Read as a literal `process.env.NODE_ENV`, the one form the bundler inlines. */
export const DEV: boolean = process.env.NODE_ENV !== "production";

/** Resolve an API path against the backend origin (e.g. for iframe `src`). */
export function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}
