import { createMemo, createSignal } from "solid-js";
import type { SelectOption } from "~/ui";
import {
  providersListing,
  type ModelEndpoint,
  type ModelProvider,
} from "~/lib/stores/models";
import type { EndpointFormValues } from "./components/EndpointForm";
import { isBlankOrWhole } from "./model";

// "openai-compatible" is the backend's own default when no provider is chosen.
const BLANK_FORM: EndpointFormValues = {
  name: "",
  baseUrl: "",
  provider: "openai-compatible",
  model: "",
  apiKey: "",
  contextWindow: "",
  maxConcurrentRuns: "",
  nativeTools: true,
  vision: false,
  thinking: false,
  effort: "",
};

function formFor(ep: ModelEndpoint): EndpointFormValues {
  return {
    name: ep.name,
    baseUrl: ep.baseUrl,
    provider: ep.provider,
    model: ep.model ?? "",
    apiKey: "",
    contextWindow: ep.contextWindow != null ? String(ep.contextWindow) : "",
    maxConcurrentRuns:
      ep.maxConcurrentRuns != null ? String(ep.maxConcurrentRuns) : "",
    nativeTools: ep.nativeTools,
    vision: ep.vision,
    thinking: ep.thinking,
    effort: ep.effort ?? "",
  };
}

/** Field state behind an endpoint form; `saveEndpointForm` writes it. */
export function useEndpointEditor() {
  const [values, setValues] = createSignal<EndpointFormValues>(BLANK_FORM);
  const [target, setTarget] = createSignal<ModelEndpoint | null>(null);
  const [seeded, setSeeded] = createSignal<EndpointFormValues>(BLANK_FORM);

  const setField = <K extends keyof EndpointFormValues>(
    key: K,
    value: EndpointFormValues[K],
  ) => setValues((f) => ({ ...f, [key]: value }));

  const providerById = (id: string): ModelProvider | undefined =>
    (providersListing() ?? []).find((p) => p.id === id);
  const providerOptions = createMemo<SelectOption[]>(() =>
    (providersListing() ?? []).map((p) => ({
      value: p.id,
      label: p.displayName,
    })),
  );

  // While creating, a preset's base URL fills an untouched field; a typed URL stays.
  const changeProvider = (id: string) => {
    const prior = providerById(values().provider);
    setField("provider", id);
    const next = providerById(id);
    const url = values().baseUrl.trim();
    if (
      !target() &&
      next?.defaultBaseUrl &&
      (url === "" || url === prior?.defaultBaseUrl)
    )
      setField("baseUrl", next.defaultBaseUrl);
  };

  const onChange = <K extends keyof EndpointFormValues>(
    key: K,
    value: EndpointFormValues[K],
  ) => {
    if (key === "provider") changeProvider(value as string);
    else setField(key, value);
  };

  const valid = () =>
    values().name.trim() !== "" &&
    values().baseUrl.trim() !== "" &&
    isBlankOrWhole(values().contextWindow) &&
    isBlankOrWhole(values().maxConcurrentRuns);

  const seed = (
    endpoint: ModelEndpoint | null,
    overrides?: Partial<EndpointFormValues>,
  ) => {
    setTarget(endpoint);
    const next = {
      ...(endpoint ? formFor(endpoint) : BLANK_FORM),
      ...overrides,
    };
    setValues(next);
    setSeeded(next);
  };

  const dirty = () => {
    const now = values();
    const then = seeded();
    return (Object.keys(now) as (keyof EndpointFormValues)[]).some(
      (key) => now[key] !== then[key],
    );
  };

  return {
    /** A field differs from what the form opened with. */
    dirty,
    values,
    /** The endpoint being edited, or null while creating. */
    target,
    providerOptions,
    keyHint: () => providerById(values().provider)?.keyHint ?? undefined,
    usesEffort: () => providerById(values().provider)?.usesEffort ?? false,
    requiresKey: () => providerById(values().provider)?.requiresKey ?? false,
    onChange,
    valid,
    seed,
  };
}
