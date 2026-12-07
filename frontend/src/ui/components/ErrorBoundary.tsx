import { createEffect, Errored } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ErrorState } from "./ErrorState";
import { errorText } from "./Resource";

export interface ErrorBoundaryProps {
  /** Error headline (default "Something went wrong"); the reason is auto-filled. */
  message?: string;
  /** Extra work to run before the subtree re-renders, e.g. revalidating a query whose
   *  failure threw, so RETRY has something new to render. */
  onReset?: () => void;
  /** Reset when this value changes while the fallback is showing: pass the route path,
   *  or the id of whatever the subtree renders, so moving on clears the error. */
  resetKey?: () => unknown;
  /** Layout glue for the fallback (the boundary itself renders no box). */
  class?: string;
  children: JSX.Element;
}

/** Catches a throw from anywhere in its subtree and renders `ErrorState` in its
 *  place, so one bad render degrades a region instead of blanking the screen.
 *
 *  Wrap regions that can be lost independently — the routed content, a
 *  transcript — not individual leaves. A read that can fail should still sit in its
 *  own `Resource`, so its failure stays local and keeps its own retry. */
export function ErrorBoundary(props: ErrorBoundaryProps): JSX.Element {
  return (
    <Errored
      fallback={(err, reset) => {
        const retry = () => {
          props.onReset?.();
          reset();
        };
        // Owned by the fallback, so it only tracks while an error is showing.
        createEffect(() => props.resetKey?.(), retry, { defer: true });
        return (
          <ErrorState
            message={props.message}
            hint={errorText(err())}
            class={props.class}
            onRetry={retry}
          />
        );
      }}
    >
      {props.children}
    </Errored>
  );
}
