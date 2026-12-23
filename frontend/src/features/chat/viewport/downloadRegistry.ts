/**
 * Who has armed the panel's download control, and with what.
 *
 * Whichever content component holds an artifact's bytes chooses what its view downloads. Each
 * owns a slot keyed by a private token, so arming or releasing (explicitly or on disposal)
 * touches only its own claim. A claim is its view's alone: hidden views stay mounted.
 */

import { createSignal, onCleanup } from "solid-js";
import { couldnt } from "../couldnt";
import { roomThread, threadToast } from "../whileShown";
import type { SurfaceId } from "./surfaces";

/** A file the panel's DOWNLOAD control can fetch on demand. `getBlob` is a thunk
 *  because the bytes are usually already in hand and should not be re-fetched, but
 *  the control must not depend on that. */
export interface ActiveDownload {
  name: string;
  getBlob: () => Promise<Blob>;
}

/** One component's claim. Call with a file to arm it, or `null` to stand down while
 *  staying mounted (a code view with no file selected). Released automatically when
 *  the owning component is disposed. */
export type DownloadSlot = (download: ActiveDownload | null) => void;

interface Claim {
  surface: SurfaceId;
  download: ActiveDownload;
}

/** Insertion-ordered, so the last entry is the most recently armed claim. Replaced,
 *  never mutated: Solid tracks the reference, not the contents. */
const [claims, setClaims] = createSignal<ReadonlyMap<number, Claim>>(new Map());

let nextToken = 0;

/** Claim a download slot in a view for the calling component, released on its cleanup. */
export function createDownloadSlot(surface: SurfaceId): DownloadSlot {
  const token = nextToken++;

  const release = (): void => {
    setClaims((prev) => {
      if (!prev.has(token)) return prev;
      const next = new Map(prev);
      next.delete(token);
      return next;
    });
  };

  // A branch change disposes the view inside its parent's computation, where signal
  // writes are rejected, so the release lands just after.
  onCleanup(() => queueMicrotask(release));

  return (download) => {
    if (download === null) {
      release();
      return;
    }
    setClaims((prev) => {
      const next = new Map(prev);
      // Delete before set so re-arming moves this claim to the end of insertion order.
      next.delete(token);
      next.set(token, { surface, download });
      return next;
    });
  };
}

/** The download a view currently offers, or null when it has none armed. */
export function activeDownload(
  surface: SurfaceId | null,
): ActiveDownload | null {
  let last: ActiveDownload | null = null;
  for (const claim of claims().values())
    if (claim.surface === surface) last = claim.download;
  return last;
}

/** Fetch and save what a view has armed. No-op when it has nothing: its button is disabled
 *  then, but the keyboard binding can still fire. */
export function triggerDownload(surface: SurfaceId | null): void {
  const download = activeDownload(surface);
  if (!download) return;
  const say = threadToast(roomThread());
  download.getBlob().then(
    (blob) => downloadBlob(download.name, blob),
    (err: unknown) => say.error(couldnt(`download ${download.name}`, err)),
  );
}

/** Saves `blob` as `name` through a throwaway anchor. */
export function downloadBlob(name: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Safari and Firefox start the download after click() returns; revoking now can
  // cancel it or save an empty file.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
