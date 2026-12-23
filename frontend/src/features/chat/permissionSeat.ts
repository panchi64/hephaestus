/**
 * Which permission level the composer holds for the thread on screen.
 *
 * Every send carries the level and the backend stores it against the thread, so one left over
 * from another thread would be written onto this one. It is therefore held with the id of the
 * thread it was chosen for.
 */

import {
  DEFAULT_PERMISSION_LEVEL,
  STRICTEST_PERMISSION_LEVEL,
  type PermissionLevel,
} from "./model";

export interface PermissionSeat {
  /** The thread the level was chosen for; `null` while the thread is still unsaved. */
  owner: string | null;
  level: PermissionLevel;
  /** Whether this level stands in for one still loading. The composer shows the control as
   *  pending rather than state a level the thread was never at. */
  provisional: boolean;
}

export interface PermissionSeatInput {
  /** The thread on screen. */
  currentId: string | null;
  /** The thread the level in hand belongs to. */
  owner: string | null;
  /** The level that thread's history names, or `undefined` while it loads. */
  stored: PermissionLevel | undefined;
  /** The stored level last seated for this thread, if any. */
  known: PermissionLevel | undefined;
}

/**
 * Re-seat the level, or `null` to leave it where it is. In the order they win:
 *
 * 1. The thread's stored level, when it says something new. One already seated that is only
 *    read again leaves a choice made since, and not sent yet, alone.
 * 2. On another thread that hasn't answered yet, the strictest level: a send before the
 *    history lands would store the level, and only the narrowest can't widen a thread. A new
 *    thread has no stored level coming and starts at the default.
 * 3. Otherwise the level in hand, which belongs to this thread.
 *
 * A new thread taking its backend id is the same thread, so the caller moves the ownership.
 */
export function seatPermission(
  input: PermissionSeatInput,
): PermissionSeat | null {
  const { currentId, owner, stored, known } = input;
  if (stored !== undefined && (owner !== currentId || stored !== known))
    return { owner: currentId, level: stored, provisional: false };
  if (owner === currentId) return null;
  return {
    owner: currentId,
    level:
      currentId === null
        ? DEFAULT_PERMISSION_LEVEL
        : STRICTEST_PERMISSION_LEVEL,
    provisional: currentId !== null,
  };
}
