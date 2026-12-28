import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

export interface TagProps {
  /** `warn` and `alert` interrupt; the default only describes. */
  status?: "idle" | "warn" | "alert";
  /** One or two words, in sentence case; the style sets them in capitals. */
  children: string;
}

const FILL: Record<NonNullable<TagProps["status"]>, string> = {
  idle: "bg-dim",
  warn: "bg-warn",
  alert: "bg-alert",
};

/** A small solid label (§10.5), for several side by side, where unboxed words would read
 *  as one phrase. */
export function Tag(props: TagProps): JSX.Element {
  return (
    <span
      class={cx(
        "inline-block px-1 text-plate font-mono font-medium uppercase tracking-label text-bg",
        FILL[props.status ?? "idle"],
      )}
    >
      {props.children}
    </span>
  );
}
