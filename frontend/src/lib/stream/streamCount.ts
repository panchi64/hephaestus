/**
 * How many streams the whole browser holds open, since its limits are shared by every window.
 * Each stream holds a shared Web Lock, which the browser lets go of even when a window
 * crashes. Plain http has no Web Locks away from localhost, so there a window counts its own.
 */
import { createSignal } from "solid-js";
import { sleep } from "~/lib/sleep";

/** What carries a stream. Each has a limit of its own. */
export type Carrier = "socket" | "http";

/** Six ordinary connections to a host is every browser's limit, and requests need some of
 *  them. For WebSockets the lowest is Firefox's 200. */
export const CROWDED_AT: Record<Carrier, number> = { http: 4, socket: 160 };

const LOOK_AGAIN_MS = 2_000;

const [crowded, setCrowded] = createSignal<Carrier | null>(null);
/** What this browser is about to run out of, in a window that opened a stream while it was. */
export { crowded };

const own: Record<Carrier, number> = { http: 0, socket: 0 };

const lockName = (carrier: Carrier): string => `heph.stream.${carrier}`;

async function openNow(
  carrier: Carrier,
  locks: LockManager | undefined,
): Promise<number> {
  const held = (await locks?.query())?.held;
  return held
    ? held.filter((lock) => lock.name === lockName(carrier)).length
    : own[carrier];
}

const watched = new Set<Carrier>();

/** Keeps `crowded` right until the browser has room again. Nothing tells a window that
 *  another one closed its streams, so it asks. */
async function watch(
  carrier: Carrier,
  locks: LockManager | undefined,
): Promise<void> {
  if (watched.has(carrier)) return;
  watched.add(carrier);
  try {
    // Not on the first look: a page that reloads overlaps itself for a moment.
    for (let looks = 0; ; looks++) {
      if ((await openNow(carrier, locks)) < CROWDED_AT[carrier]) return;
      if (looks > 0) setCrowded((was) => was ?? carrier);
      await sleep(LOOK_AGAIN_MS);
    }
  } finally {
    watched.delete(carrier);
    setCrowded((was) => (was === carrier ? null : was));
  }
}

/** Count a stream that has opened. Call what it returns once the stream has ended. */
export function countStream(carrier: Carrier): () => void {
  const locks = "locks" in navigator ? navigator.locks : undefined;
  const { promise: ended, resolve } = Promise.withResolvers<void>();
  own[carrier] += 1;
  // Locks are refused where site storage is blocked, and the count is only advice.
  const ignore = (): void => {};
  if (locks)
    locks
      .request(lockName(carrier), { mode: "shared" }, () => {
        watch(carrier, locks).catch(ignore);
        return ended;
      })
      .catch(ignore);
  else watch(carrier, locks).catch(ignore);
  let open = true;
  return () => {
    if (!open) return;
    open = false;
    own[carrier] -= 1;
    resolve();
  };
}
