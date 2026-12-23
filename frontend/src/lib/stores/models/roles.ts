/** The role bindings: one `/models/roles` read behind the picker, Settings and the
 *  embedding controls. */

import { createMemo, createRoot, createSignal, type Accessor } from "solid-js";
import { createSettled } from "~/lib/settled";
import { useSession } from "~/lib/stores/session";
import { fetchRoles, type RoleBindings } from "./wire";

const store = createRoot(() => {
  const session = useSession();
  const [tick, setTick] = createSignal(1);
  const roles = createMemo(async (): Promise<RoleBindings | undefined> => {
    if (!session.isAuthenticated) return undefined;
    tick();
    return fetchRoles();
  });
  return { roles, settled: createSettled(roles), setTick };
});

/** The role bindings as an async read. */
export function useRoles(): Accessor<RoleBindings | undefined> {
  return store.roles;
}

/** The last role bindings that landed; never waits. */
export function rolesListing(): RoleBindings | undefined {
  return store.settled.value();
}

/** How many role binding reads have ended, success or failure. */
export function rolesLanded(): number {
  return store.settled.landed();
}

/** Re-read the role bindings (cascades to the picker's `main` echo). */
export function refreshRoles(): void {
  store.setTick((t) => t + 1);
}
