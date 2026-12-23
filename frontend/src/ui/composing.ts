/** An IME is mid-composition: its Enter commits a candidate and its Escape drops one, so
 *  neither is the operator's. `keyCode` 229 is the only signal some engines give. */
export const composing = (
  e: Pick<KeyboardEvent, "isComposing" | "keyCode">,
): boolean => e.isComposing || e.keyCode === 229;
