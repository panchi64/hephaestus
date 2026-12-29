import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

export interface TagProps {
  /** `warn` and `alert` interrupt; the default only describes. */
  status?: "idle" | "warn" | "alert";
  /** One or two words, in sentence case; the style sets them in capitals. */
  children: string;
}

const COLOR: Record<NonNullable<TagProps["status"]>, string> = {
  idle: "border-dim text-dim",
  warn: "border-warn text-warn",
  alert: "border-alert text-alert",
};

/** A small outlined label (§10.5), for several side by side, where unboxed words would
 *  read as one phrase. It carries the page's ground, so its colour stays legible on a
 *  selected row. */
export function Tag(props: TagProps): JSX.Element {
  return (
    <span
      class={cx(
        "inline-block border bg-bg px-1 text-plate leading-3 font-mono font-medium uppercase tracking-label",
        COLOR[props.status ?? "idle"],
      )}
    >
      {props.children}
    </span>
  );
}
