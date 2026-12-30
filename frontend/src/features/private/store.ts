/**
 * The Private area as the client knows it: the backend's last word on its lock, the PIN
 * prompt that is open, and whether the next new thread is filed in the area.
 *
 * State transitions only. The requests live in `actions.ts` and the relock timer in
 * `useRelockTimer.ts`.
 */

import { createSignal, untrack } from "solid-js";
import type { PrivateStatusDTO } from "./api";

/** `unlock` opens the area, `set` chooses the first PIN, `change` replaces it. */
export type PinMode = "unlock" | "set" | "change";

export interface PinRequest {
  mode: PinMode;
  resolve: (opened: boolean) => void;
}

const [status, setStatus] = createSignal<PrivateStatusDTO | undefined>();
const [pinRequest, setPinRequest] = createSignal<PinRequest | null>(null);
const [stagedPrivate, setStagedPrivate] = createSignal(false);
const [lockedByOperator, setLockedByOperator] = createSignal(false);

export { lockedByOperator, pinRequest, stagedPrivate, setStagedPrivate };
export const privateStatus = status;
export const privateUnlocked = (): boolean => status()?.unlocked ?? false;
export const pinSet = (): boolean => status()?.pin_set ?? false;

/** Take the backend's answer. `byOperator` marks a lock the operator asked for, which
 *  nothing should offer to undo; the mark lasts until the area opens again. Set before
 *  the status, so whatever reacts to the lock reads the mark already in place. A prompt to
 *  unlock an area that is open, from another window say, is answered. */
export function applyStatus(
  next: PrivateStatusDTO,
  { byOperator = false }: { byOperator?: boolean } = {},
): void {
  setLockedByOperator((was) => !next.unlocked && (byOperator || was));
  setStatus(next);
  const asked = untrack(pinRequest);
  if (next.unlocked && asked?.mode === "unlock") settlePin(true, asked);
}

/** The relock time passed: the area is shut without asking the backend. */
export function markLocked(): void {
  const current = status();
  if (!current?.unlocked) return;
  setLockedByOperator(false);
  setStatus({ ...current, unlocked: false, relock_at: null });
}

/** Open the PIN prompt; resolves true once the area is open, false if dismissed. A
 *  second request replaces the first, which resolves false. */
export function requestPin(mode: PinMode): Promise<boolean> {
  // A read that turns out to need the PIN asks from inside its own computation.
  untrack(pinRequest)?.resolve(false);
  return new Promise((resolve) => setPinRequest({ mode, resolve }));
}

/** Answer the open prompt, or only `from` when that is the one still open. */
export function settlePin(opened: boolean, from = pinRequest()): void {
  if (from === null || from !== untrack(pinRequest)) return;
  setPinRequest(null);
  from.resolve(opened);
}
