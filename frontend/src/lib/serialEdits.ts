/**
 * Changes to a value the server only takes whole. They run one at a time, each on what
 * the server holds by then, so none overwrites another and a failed one leaves no trace.
 *
 * @param read Fetches the value as the server holds it.
 * @param write Replaces it.
 * @returns Applies one change; rejects if its read or its write fails.
 */
export function createSerialEdits<T>(
  read: () => Promise<T>,
  write: (next: T) => Promise<void>,
): (edit: (current: T) => T) => Promise<void> {
  let tail: Promise<unknown> = Promise.resolve();
  return (edit) => {
    const run = tail.then(async () => write(edit(await read())));
    tail = run.catch(() => undefined);
    return run;
  };
}
