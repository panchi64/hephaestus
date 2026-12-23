import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { backendReachable } from "~/lib/stores/connectivity";
import { Icon, StatusCell, Tooltip } from "~/ui";

const DETAIL =
  "The backend is not answering. Requests are retried when you act; this clears on the first reply.";

/** Says the backend is unreachable, and draws nothing while it answers: a line of the
 *  rail's footer, or a square of the collapsed rail. */
export function OfflineCell(props: { variant: "row" | "square" }): JSX.Element {
  return (
    <Show when={!backendReachable()}>
      <Tooltip label={DETAIL} side="right" class="block">
        <Show
          when={props.variant === "row"}
          fallback={
            <span
              role="status"
              aria-label="Offline"
              class="flex size-8 items-center justify-center text-alert"
            >
              <Icon name="warning" size={16} />
            </span>
          }
        >
          <span role="status" class="block border-t border-line">
            <StatusCell class="px-3 text-alert">
              <Icon name="warning" size={16} />
              offline
            </StatusCell>
          </span>
        </Show>
      </Tooltip>
    </Show>
  );
}
