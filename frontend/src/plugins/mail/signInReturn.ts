/** The way back from Google's or Microsoft's consent page, which lands on the Email page
 *  with its answer in the query. */

export type SignInReturn =
  { state: string; code: string } | { state: string; error: string };

/** The consent page's answer, or null when the page was opened any other way. */
export function readSignInReturn(search: string): SignInReturn | null {
  const params = new URLSearchParams(search);
  const state = params.get("state");
  const code = params.get("code");
  const error = params.get("error");
  if (!state) return null;
  if (code) return { state, code };
  return error ? { state, error } : null;
}

/**
 * Finishes the sign-in the query describes, if it describes one.
 *
 * @param clear Takes the answer out of the address. It runs first, since a code works once
 *   and a reload would send it again.
 */
export async function takeSignInReturn<T>(
  search: string,
  steps: {
    clear: () => void;
    finish: (state: string, code: string) => Promise<T>;
    connected: (account: T) => void;
    refused: (error: string) => void;
    failed: (err: unknown) => void;
  },
): Promise<void> {
  const answer = readSignInReturn(search);
  if (!answer) return;
  steps.clear();
  if ("error" in answer) {
    steps.refused(answer.error);
    return;
  }
  try {
    steps.connected(await steps.finish(answer.state, answer.code));
  } catch (err) {
    steps.failed(err);
  }
}
