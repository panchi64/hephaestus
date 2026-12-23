/** The slice of `document` the app reads for visibility, which the test sets. */
export class FakeDocument extends EventTarget {
  visibilityState: DocumentVisibilityState = "visible";

  show(state: DocumentVisibilityState): void {
    this.visibilityState = state;
    this.dispatchEvent(new Event("visibilitychange"));
  }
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
