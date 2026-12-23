/**
 * Queued messages being taken back. A withdrawal returns the message to the composer, and an
 * editor open on it returns what was typed over it, so the editor hands its text over here
 * and the withdrawal returns one of the two.
 */

/** What was typed over each message being withdrawn. */
const typedOver = new Map<string, string[]>();

export const beingWithdrawn = (messageId: string): boolean =>
  typedOver.has(messageId);

/** An editor closing with `text` typed over a message. False when the message isn't being
 *  withdrawn, and the text is the editor's own to return. */
export function handToWithdrawal(
  messageId: string | undefined,
  text: string,
): boolean {
  const typed = messageId === undefined ? undefined : typedOver.get(messageId);
  typed?.push(text);
  return typed !== undefined;
}

/**
 * Runs a withdrawal, collecting what the editors open on the message hand over.
 *
 * @param withdraw Resolves whether the message was taken back, once every editor open on it
 *   has closed.
 * @returns What was typed over the message, or null when nothing was.
 */
export async function collectTyped(
  messageId: string,
  withdraw: () => Promise<boolean>,
): Promise<{ withdrawn: boolean; typed: string | null }> {
  const typed: string[] = [];
  typedOver.set(messageId, typed);
  try {
    const withdrawn = await withdraw();
    return { withdrawn, typed: typed.join("\n") || null };
  } finally {
    typedOver.delete(messageId);
  }
}
