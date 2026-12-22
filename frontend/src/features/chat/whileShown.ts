/**
 * Whether a thread may still be named on screen, for a dialog or a toast that outlives the
 * room it came from. The controller supplies the answers, so the stream can ask without
 * importing it.
 */

import { toast } from "~/ui";

interface Room {
  /** Whether the lock hides a thread. Reactive. */
  isShut: (conversationId: string) => boolean;
  /** The thread the room is on. */
  current: () => string | null;
}

let room: Room = { isShut: () => false, current: () => null };

/** Called once by the controller. */
export function provideRoom(next: Room): void {
  room = next;
}

/** The thread the room is on, for an act on something that belongs to it, such as one of
 *  its sub-agents. Read before the act's first await. */
export const roomThread = (): string | null => room.current();

export const whileShown =
  (conversationId: string): (() => boolean) =>
  () =>
    !room.isShut(conversationId);

const HIDDEN = {
  error: "Couldn't finish something in a private thread.",
  success: "Something in a private thread finished.",
};

type Say = (message: string) => void;

/** Toasts about one thread's act. The reason, a file or a sub-agent can name what a private
 *  thread is about, so one whose thread the lock has hidden meanwhile says only that. */
export function threadToast(conversationId: string | null | undefined): {
  error: Say;
  success: Say;
} {
  const say =
    (kind: "error" | "success"): Say =>
    (message) => {
      const hidden = conversationId && !whileShown(conversationId)();
      toast[kind](hidden ? HIDDEN[kind] : message);
    };
  return { error: say("error"), success: say("success") };
}
