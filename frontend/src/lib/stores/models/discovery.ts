/** Runtime model discovery: which models each enabled endpoint's provider serves. */

import { createMemo, createRoot, createSignal } from "solid-js";
import { api } from "~/lib/api";
import type { EndpointModelsDTO } from "~/lib/api/models-types";
import { createSettled } from "~/lib/settled";
import { useSession } from "~/lib/stores/session";
import { endpointsListing } from "./catalog";
import type { ModelEndpoint } from "./wire";

/** One model served by one endpoint, for the picker. */
export interface ModelChoice {
  model: string;
  endpointId: string;
}

/** A provider grouping for the picker: an endpoint and the models it serves. */
export interface ModelGroup {
  endpointId: string;
  endpointName: string;
  choices: ModelChoice[];
}

/** Whether an endpoint's models came from a live API, a configured default, or
 *  nothing at all — surfaced as a status badge in Settings. */
export type DiscoveryStatus = "live" | "default-only" | "unavailable";

export interface EndpointDiscovery {
  endpointId: string;
  endpointName: string;
  status: DiscoveryStatus;
  /** Count the provider's models API advertised (0 when unsupported/empty). */
  discovered: number;
  /** Whether the provider has a working models API. */
  supported: boolean;
}

interface EndpointResult {
  endpointId: string;
  endpointName: string;
  supported: boolean;
  discovered: number;
  choices: ModelChoice[];
}

// A slow or unreachable provider must not freeze the picker on the server's longer budget.
const DISCOVERY_TIMEOUT_MS = 3000;

/** The models one endpoint's provider serves (`GET …/{id}/models`). `supported` tells a
 *  working but empty models API from an unreachable one; a failure reads as the latter. */
export async function fetchEndpointModels(
  id: string,
): Promise<EndpointModelsDTO> {
  try {
    return await api.get<EndpointModelsDTO>(`/models/endpoints/${id}/models`, {
      signal: AbortSignal.timeout(DISCOVERY_TIMEOUT_MS),
    });
  } catch {
    return { models: [], supported: false };
  }
}

async function fetchDiscovery(
  endpoints: ModelEndpoint[],
): Promise<EndpointResult[]> {
  return Promise.all(
    endpoints.map(async (e): Promise<EndpointResult> => {
      const res = await fetchEndpointModels(e.id);
      let models = res.models;
      const discovered = models.length;
      // The configured default stays selectable and leads the list.
      if (e.model && !models.includes(e.model)) models = [e.model, ...models];
      return {
        endpointId: e.id,
        endpointName: e.name,
        supported: res.supported,
        discovered,
        choices: models.map((m) => ({ model: m, endpointId: e.id })),
      };
    }),
  );
}

function statusOf(r: EndpointResult): DiscoveryStatus {
  if (r.discovered > 0) return "live";
  return r.choices.length > 0 ? "default-only" : "unavailable";
}

const store = createRoot(() => {
  const session = useSession();

  // Keeps its identity through health-only refreshes (`last_*`), which would otherwise
  // re-fetch every endpoint's model list.
  const liveEndpoints = createMemo<ModelEndpoint[] | false>(
    () => {
      const all = endpointsListing();
      return all ? all.filter((e) => e.enabled) : false;
    },
    {
      equals: (prev, next) => {
        if (prev === false || next === false) return prev === next;
        if (prev.length !== next.length) return false;
        return prev.every((a, i) => {
          const b = next[i];
          return (
            a.id === b.id &&
            a.model === b.model &&
            a.baseUrl === b.baseUrl &&
            a.hasApiKey === b.hasApiKey
          );
        });
      },
    },
  );

  // A provider's model set can change with no change to the endpoint row, so callers
  // need a tick of its own to ask again.
  const [tick, setTick] = createSignal(1);
  const source = createMemo(() => {
    if (!session.isAuthenticated) return false;
    const live = liveEndpoints();
    // A fresh tuple per change: it refetches on a tick alone, and its identity tells a
    // landed answer from the one in flight.
    return live === false ? false : ([tick(), live] as const);
  });
  const discovery = createMemo(async () => {
    const asked = source();
    if (asked === false) return undefined;
    return { source: asked, results: await fetchDiscovery(asked[1]) };
  });
  const settled = createSettled(discovery);
  const refreshing = () => {
    const asked = source();
    return asked !== false && settled.value()?.source !== asked;
  };

  const results = createMemo<EndpointResult[]>(
    () => settled.value()?.results ?? [],
  );
  const groups = createMemo<ModelGroup[]>(() =>
    results()
      .filter((r) => r.choices.length > 0)
      .map((r) => ({
        endpointId: r.endpointId,
        endpointName: r.endpointName,
        choices: r.choices,
      })),
  );
  const discoveries = createMemo<EndpointDiscovery[]>(() =>
    results().map((r) => ({
      endpointId: r.endpointId,
      endpointName: r.endpointName,
      discovered: r.discovered,
      supported: r.supported,
      status: statusOf(r),
    })),
  );

  return { setTick, refreshing, groups, discoveries };
});

/** Re-ask every enabled endpoint what models it serves, keeping the current options on
 *  screen until the answer lands. `refreshEndpoints` only re-reads our own catalog. */
export function refreshModels(): void {
  store.setTick((t) => t + 1);
}

/** Whether a discovery refetch is in flight. */
export function modelsRefreshing(): boolean {
  return store.refreshing();
}

/** Endpoints with at least one selectable model, grouped for the picker. */
export function modelGroups(): ModelGroup[] {
  return store.groups();
}

/** Per-endpoint discovery state for Settings (badges + failure surfacing). */
export function endpointDiscovery(): EndpointDiscovery[] {
  return store.discoveries();
}
