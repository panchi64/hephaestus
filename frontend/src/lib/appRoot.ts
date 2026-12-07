import { createRoot, getOwner, runWithOwner, type Owner } from "solid-js";

let appOwner: Owner | null | undefined;

/** Runs `fn` under a root no component owns, for app-lifetime state that is created
 *  lazily from inside a component. A plain `createRoot` links to the current owner, so
 *  the state would die with whichever component first asked for it. */
export function createAppRoot<T>(fn: () => T): T {
  appOwner ??= runWithOwner(null, () => createRoot(() => getOwner()));
  return runWithOwner(appOwner, () => createRoot(fn));
}
