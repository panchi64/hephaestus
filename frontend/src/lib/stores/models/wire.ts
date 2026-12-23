/** The read shapes of the model settings and the requests that map the backend's rows
 *  into them. */

import { api } from "~/lib/api";
import type {
  EndpointErrorCategory,
  EndpointStatus,
  EndpointViewDTO,
  ProviderViewDTO,
  RoleViewDTO,
} from "~/lib/api/models-types";

/** The operator's view of a configured endpoint (the shared read shape). */
export interface ModelEndpoint {
  id: string;
  name: string;
  /** The provider adapter typing this endpoint (e.g. "openai-compatible",
   *  "anthropic", "google", "local"). */
  provider: string;
  baseUrl: string;
  /** Default/fallback model. Null when models are discovered dynamically and no
   *  default was set. */
  model: string | null;
  /** Whether a key is stored — the value is write-only and never returned. */
  hasApiKey: boolean;
  /** The operator's override, for the Settings input only. The window a model runs
   *  under is `RoleBinding.contextWindow`. */
  contextWindow: number | null;
  /** How many runs may use this endpoint at once; null is automatic — the server's
   *  slot count when it reports one, otherwise unlimited. */
  maxConcurrentRuns: number | null;
  nativeTools: boolean;
  vision: boolean;
  thinking: boolean;
  /** Effort pinned for every request; null is the adapter's default. */
  effort: string | null;
  /** Disabled endpoints are hidden from the picker and skipped in fallback chains. */
  enabled: boolean;
  /** The last probe verdict (null until first tested). */
  lastStatus: EndpointStatus | null;
  lastErrorCategory: EndpointErrorCategory | null;
  /** A plain-language sentence the backend authored — rendered verbatim. */
  lastErrorDetail: string | null;
  /** ISO-8601 timestamp of the last probe (null until first tested). */
  lastCheckedAt: string | null;
}

/** One provider adapter's preset, served by the backend for the endpoint editor and
 *  guided setup to prefill from. */
export interface ModelProvider {
  id: string;
  displayName: string;
  requiresKey: boolean;
  defaultBaseUrl: string | null;
  keyHint: string | null;
  docsUrl: string | null;
  nativeTools: boolean;
  vision: boolean;
  usesEffort: boolean;
}

/** A role binding: the ordered endpoint chain (a fallback chain, first = primary)
 *  plus an optional pinned model (`null` ⇒ the endpoint's own default). */
export interface RoleBinding {
  endpointIds: string[];
  model: string | null;
  /** The chain head's effective context window: the endpoint's override, else what the
   *  provider reports for the pinned model. Null when neither supplies one. */
  contextWindow: number | null;
  /** True for the backend's default rather than the operator's choice. Only surfaces
   *  describing the configuration distinguish the two. */
  implicit: boolean;
}

/** role → its binding. */
export type RoleBindings = Record<string, RoleBinding>;

function toEndpoint(dto: EndpointViewDTO): ModelEndpoint {
  return {
    id: dto.id,
    name: dto.name,
    provider: dto.provider,
    baseUrl: dto.base_url,
    model: dto.model,
    hasApiKey: dto.has_api_key,
    contextWindow: dto.context_window,
    maxConcurrentRuns: dto.max_concurrent_runs,
    nativeTools: dto.native_tools,
    vision: dto.vision,
    thinking: dto.thinking,
    effort: dto.effort,
    enabled: dto.enabled,
    lastStatus: dto.last_status,
    lastErrorCategory: dto.last_error_category,
    lastErrorDetail: dto.last_error_detail,
    lastCheckedAt: dto.last_checked_at,
  };
}

function toProvider(dto: ProviderViewDTO): ModelProvider {
  return {
    id: dto.id,
    displayName: dto.display_name,
    requiresKey: dto.requires_key,
    defaultBaseUrl: dto.default_base_url,
    keyHint: dto.key_hint,
    docsUrl: dto.docs_url,
    nativeTools: dto.native_tools,
    vision: dto.vision,
    usesEffort: dto.uses_effort,
  };
}

export async function fetchEndpoints(): Promise<ModelEndpoint[]> {
  const rows = await api.get<EndpointViewDTO[]>("/models/endpoints");
  return rows.map(toEndpoint);
}

export async function fetchProviders(): Promise<ModelProvider[]> {
  const rows = await api.get<ProviderViewDTO[]>("/models/providers");
  return rows.map(toProvider);
}

export async function fetchRoles(): Promise<RoleBindings> {
  const dto = await api.get<Record<string, RoleViewDTO>>("/models/roles");
  const out: RoleBindings = {};
  for (const [role, v] of Object.entries(dto)) {
    out[role] = {
      endpointIds: v.endpoint_ids,
      model: v.model,
      contextWindow: v.context_window,
      implicit: v.implicit,
    };
  }
  return out;
}
