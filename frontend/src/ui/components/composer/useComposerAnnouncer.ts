import { createEffect, createSignal, type Accessor } from "solid-js";
import { SEND_CHORD } from "./sendChord";
import type { ComposerProps } from "./types";

/**
 * Screen-reader announcements: one polite live region for the state changes that
 * otherwise only show up as a label swap somewhere the operator isn't looking.
 * Cleared and re-set on the next tick so the same sentence twice is announced twice.
 */
export function createComposerAnnouncer(
  props: ComposerProps,
  recalling: Accessor<boolean>,
): { announcement: Accessor<string>; announce: (message: string) => void } {
  const [announcement, setAnnouncement] = createSignal("");
  const announce = (message: string): void => {
    setAnnouncement("");
    queueMicrotask(() => setAnnouncement(message));
  };
  createEffect(
    () => props.streaming ?? false,
    (streaming, was) => {
      if (streaming && was === false)
        announce(
          props.disabled
            ? "Agent running"
            : `Agent running — ${SEND_CHORD} queues, Esc stops`,
        );
    },
  );
  createEffect(
    () => props.sendBlocked,
    (reason) => {
      if (reason) announce(reason);
    },
  );
  // The banner says it to a sighted operator; this says it to everyone else. On the
  // entering edge only — walking from one recalled message to the next is the same mode.
  createEffect(
    () => recalling(),
    (now, was) => {
      if (now && !was) announce(props.recall?.label ?? "Editing");
    },
  );
  return { announcement, announce };
}
