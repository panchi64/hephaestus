import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ErrorState, errorText, LoadingText } from "~/ui";
import type { LiveRead } from "../liveRead";

/** Loading, or the error with Retry, until a live read first lands; then the children. */
export function FirstRead<T>(props: {
  read: LiveRead<T>;
  /** The error's headline. */
  failed: string;
  children: (value: () => T) => JSX.Element;
}): JSX.Element {
  return (
    <Show
      when={props.read.value() !== null}
      fallback={
        <Show when={props.read.failure()} fallback={<LoadingText />}>
          {(failure) => (
            <ErrorState
              message={props.failed}
              hint={errorText(failure().error)}
              onRetry={() => void props.read.refresh()}
            />
          )}
        </Show>
      }
    >
      {props.children(() => props.read.value() as T)}
    </Show>
  );
}
