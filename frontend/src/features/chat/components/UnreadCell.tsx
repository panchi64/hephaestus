import type { JSX } from "@solidjs/web";
import { StatusCell } from "~/ui";

/** A composer cell whose value could not be read, which asks again when pressed. */
export function UnreadCell(props: {
  what: string;
  reason: string | undefined;
  onRetry: () => void;
}): JSX.Element {
  return (
    <StatusCell
      class="text-alert"
      title={props.reason}
      aria-label={`Couldn't read the ${props.what.toLowerCase()}. Retry`}
      onClick={() => props.onRetry()}
    >
      {`${props.what} unread · Retry`}
    </StatusCell>
  );
}
