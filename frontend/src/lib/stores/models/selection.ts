/** A specific model on a specific endpoint — the unit of selection. */
export interface ModelSelection {
  endpointId: string;
  model: string;
}

// The composite exists only for pickers, which need one string per option.
const SEP = "::";

/** The picker option value for a selection. */
export function encodeModelValue(sel: ModelSelection): string {
  return `${sel.endpointId}${SEP}${sel.model}`;
}

/** The selection a picker option value names, or null if malformed. Splits on the first
 *  separator, so a model id containing it survives. */
export function decodeModelValue(value: string): ModelSelection | null {
  const i = value.indexOf(SEP);
  if (i < 0) return null;
  const endpointId = value.slice(0, i);
  const model = value.slice(i + SEP.length);
  return endpointId && model ? { endpointId, model } : null;
}

/** Whether two picks name the same model on the same endpoint. By value, because every
 *  reconcile replaces the object holding a selection with an equal one. */
export function sameSelection(
  a: ModelSelection | null,
  b: ModelSelection | null,
): boolean {
  if (!a || !b) return a === b;
  return a.endpointId === b.endpointId && a.model === b.model;
}
