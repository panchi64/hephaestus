import type { SearchProvider, SearchProviderInput } from "./model";

/** A search provider as its form holds it: every field but the switch is typed text. */
export interface ProviderForm {
  name: string;
  baseUrl: string;
  enabled: boolean;
  engines: string;
  params: string;
  apiKey: string;
}

export const BLANK_PROVIDER: ProviderForm = {
  name: "",
  baseUrl: "",
  enabled: true,
  engines: "",
  params: "",
  apiKey: "",
};

export function providerForm(p: SearchProvider): ProviderForm {
  return {
    name: p.name,
    baseUrl: p.baseUrl,
    enabled: p.enabled,
    engines: p.engines.join(", "),
    params: Object.keys(p.params).length
      ? JSON.stringify(p.params, null, 2)
      : "",
    apiKey: "",
  };
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** What the form asks to store, or null when the params aren't a JSON object. A blank key
 *  is left out, which keeps the stored one. */
export function parseProvider(form: ProviderForm): SearchProviderInput | null {
  let params: unknown = {};
  if (form.params.trim()) {
    try {
      params = JSON.parse(form.params);
    } catch {
      return null;
    }
  }
  if (!isRecord(params)) return null;
  return {
    name: form.name.trim(),
    baseUrl: form.baseUrl.trim(),
    enabled: form.enabled,
    engines: form.engines
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
    params,
    ...(form.apiKey ? { apiKey: form.apiKey } : {}),
  };
}
