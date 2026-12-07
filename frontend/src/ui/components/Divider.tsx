import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

export interface DividerProps {
  orientation?: "horizontal" | "vertical";
  class?: string;
}

/** Hairline rule — the "free ink" that enforces structure (§2 borders). */
export function Divider(props: DividerProps): JSX.Element {
  return (
    <div
      role="separator"
      class={cx(
        props.orientation === "vertical"
          ? "w-px self-stretch bg-line"
          : "h-px w-full bg-line",
        props.class,
      )}
    />
  );
}
