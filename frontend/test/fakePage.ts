import { jest } from "bun:test";
import { flush } from "solid-js";

/** The slice of `document` the app reads for visibility, which the test sets. */
export class FakeDocument extends EventTarget {
  visibilityState: DocumentVisibilityState = "visible";

  show(state: DocumentVisibilityState): void {
    this.visibilityState = state;
    this.dispatchEvent(new Event("visibilitychange"));
  }
}

/** `navigator.locks` over `held`: every window's locks, which the test may add to or take from. */
export const fakeLocks = (held: { name: string }[]) => ({
  query: async () => ({ held: [...held] }),
  request: async (name: string, _how: unknown, use: () => unknown) => {
    const lock = { name };
    held.push(lock);
    await use();
    const at = held.indexOf(lock);
    if (at >= 0) held.splice(at, 1);
  },
});

/** Moves fake timers on by `ms`, running what was waiting before and after. */
export async function passTime(ms: number): Promise<void> {
  for (let i = 0; i < 20; i++) await Promise.resolve();
  jest.advanceTimersByTime(ms);
  for (let i = 0; i < 20; i++) await Promise.resolve();
  flush();
}

/** Replaces the named globals and returns what puts them back. */
export function stubGlobals(values: Record<string, unknown>): () => void {
  const saved = Object.keys(values).map(
    (name) =>
      [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const,
  );
  for (const [name, value] of Object.entries(values))
    Object.defineProperty(globalThis, name, {
      value,
      configurable: true,
      writable: true,
    });
  return () => {
    for (const [name, was] of saved)
      if (was) Object.defineProperty(globalThis, name, was);
      else Reflect.deleteProperty(globalThis, name);
  };
}
