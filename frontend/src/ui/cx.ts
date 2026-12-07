/** Everything Solid accepts for `class`: strings, falsy parts, arrays and `{ name: on }` maps. */
export type ClassValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | Record<string, boolean | undefined>
  | ClassValue[];

/** Minimal className joiner. Falsy parts are dropped; later parts win by order. */
export function cx(...parts: ClassValue[]): string {
  const out: string[] = [];
  for (const part of parts) {
    if (!part || part === true) continue;
    if (typeof part === "string" || typeof part === "number") {
      out.push(String(part));
    } else if (Array.isArray(part)) {
      const inner = cx(...part);
      if (inner) out.push(inner);
    } else {
      for (const [name, on] of Object.entries(part)) if (on) out.push(name);
    }
  }
  return out.join(" ");
}
