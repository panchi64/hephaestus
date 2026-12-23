/** The endpoint catalog and provider presets, with lookup by id. */

import { createMemo, createRoot, createSignal, type Accessor } from "solid-js";
import { createSettled } from "~/lib/settled";
import { useSession } from "~/lib/stores/session";
import {
  fetchEndpoints,
  fetchProviders,
  type ModelEndpoint,
  type ModelProvider,
} from "./wire";

function indexById<T extends { id: string }>(
  list: T[] | undefined,
): ReadonlyMap<string, T> {
  return new Map(list?.map((item) => [item.id, item]));
}

// One app-lifetime root, so the derivations are computed once and never dangle.
const store = createRoot(() => {
  const session = useSession();

  // Gated on unlock: a pre-auth call would 401.
  const providers = createMemo(
    async (): Promise<ModelProvider[] | undefined> =>
      session.isAuthenticated ? fetchProviders() : undefined,
  );
  const providersSettled = createSettled(providers);

  const [endpointsTick, setEndpointsTick] = createSignal(1);
  const endpoints = createMemo(
    async (): Promise<ModelEndpoint[] | undefined> => {
      if (!session.isAuthenticated) return undefined;
      endpointsTick();
      return fetchEndpoints();
    },
  );
  const endpointsSettled = createSettled(endpoints);

  const providersById = createMemo(() => indexById(providersSettled.value()));
  const endpointsById = createMemo(() => indexById(endpointsSettled.value()));

  return {
    providers,
    providersSettled,
    providersById,
    endpoints,
    endpointsSettled,
    endpointsById,
    setEndpointsTick,
  };
});

/** The endpoint catalog as an async read — shared by the picker and Settings. */
export function useEndpoints(): Accessor<ModelEndpoint[] | undefined> {
  return store.endpoints;
}

/** The last endpoint catalog that landed; never waits. */
export function endpointsListing(): ModelEndpoint[] | undefined {
  return store.endpointsSettled.value();
}

/** How many endpoint catalog reads have ended, success or failure. */
export function endpointsLanded(): number {
  return store.endpointsSettled.landed();
}

/** The endpoint with this id in the last catalog that landed; never waits. */
export function endpointById(
  id: string | null | undefined,
): ModelEndpoint | undefined {
  return id ? store.endpointsById().get(id) : undefined;
}

/** Re-read the catalog (after a create/update/delete); cascades to discovery. */
export function refreshEndpoints(): void {
  store.setEndpointsTick((t) => t + 1);
}

/** The provider presets (`GET /models/providers`) as an async read. */
export function useProviders(): Accessor<ModelProvider[] | undefined> {
  return store.providers;
}

/** The last provider presets that landed; never waits. */
export function providersListing(): ModelProvider[] | undefined {
  return store.providersSettled.value();
}

/** The provider preset with this id among the last that landed; never waits. */
export function providerById(
  id: string | null | undefined,
): ModelProvider | undefined {
  return id ? store.providersById().get(id) : undefined;
}
