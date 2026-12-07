import { createEffect, createMemo, onCleanup, type Accessor } from "solid-js";
import { api } from "./client";
import { SEALED_TYPE, isHtml, sealHtml } from "./sealHtml";

/**
 * Resolves an auth-gated content path to an object URL suitable for an
 * `<img>` / `<iframe>` `src`. Those elements can't carry a bearer token, so the
 * bytes are fetched through the client and handed over as a blob URL instead.
 * The read is async: render it under a `Loading` boundary. A path of `undefined`
 * reads as `undefined` without fetching.
 *
 * Revocation is driven by the resolved *value*, never from inside the fetch: every
 * URL minted is tracked, and once the current one lands the rest (superseded or
 * out-of-order fetches) are revoked, plus everything on cleanup — so a slow earlier
 * fetch can never revoke the URL the view is currently showing.
 */
export function useAuthedBlobUrl(
  path: () => string | undefined,
): Accessor<string | undefined> {
  const minted = new Set<string>();

  const url = createMemo(async (): Promise<string | undefined> => {
    const p = path();
    if (p === undefined) return undefined;
    const fetched = await api.getBlob(p);
    // An HTML page gets framed, and a blob frame lives under the app's own policy.
    const blob = isHtml(fetched)
      ? new Blob([sealHtml(await fetched.text())], { type: SEALED_TYPE })
      : fetched;
    const objectUrl = URL.createObjectURL(blob);
    minted.add(objectUrl);
    return objectUrl;
  });

  const revokeAllBut = (current?: string): void => {
    for (const u of minted) {
      if (u !== current) {
        URL.revokeObjectURL(u);
        minted.delete(u);
      }
    }
  };
  // This effect sits in the caller's owner, above the boundary that renders the URL,
  // so a failed fetch must end here rather than reach the boundary above the caller.
  createEffect(url, { effect: revokeAllBut, error: () => revokeAllBut() });

  onCleanup(() => {
    for (const u of minted) URL.revokeObjectURL(u);
    minted.clear();
  });

  return url;
}
