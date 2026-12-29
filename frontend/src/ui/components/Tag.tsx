import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

export interface TagProps {
  /** `warn` and `alert` interrupt; the default only describes. */
  status?: "idle" | "warn" | "alert";
  /** It sits on a selected row's fill, where the default's dim text is too faint. */
  selected?: boolean;
  /** One or two words, in sentence case; the style sets them in capitals. */
  children: string;
}

/** A small outlined label (§10.5), for several side by side, where unboxed words would
 *  read as one phrase. */
export function Tag(props: TagProps): JSX.Element {
  const color = () => {
    if (props.status === "alert") return "text-alert";
    if (props.status === "warn") return "text-warn";
    return props.selected ? "text-text" : "text-dim";
  };
  return (
    <span
      class={cx(
        "inline-block border border-current px-1 text-plate leading-3 font-mono font-medium uppercase tracking-label",
        color(),
      )}
    >
      {props.children}
    </span>
  );
}
