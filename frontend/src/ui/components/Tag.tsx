import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Icon } from "../primitives/Icon";

export interface TagProps {
  /** `warn` and `alert` interrupt; the default only describes. */
  status?: "idle" | "warn" | "alert";
  /** It sits on a selected row's fill, where the default's dim text is too faint. */
  selected?: boolean;
  /** Adds a button that takes the tag off. */
  onRemove?: () => void;
  /** It is being taken off. */
  removing?: boolean;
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
      <Show when={props.onRemove}>
        {/* Reaches past the box, which is too small to press. */}
        <button
          type="button"
          aria-label={`Remove ${props.children}`}
          disabled={props.removing}
          onClick={() => props.onRemove?.()}
          class="-my-2 -mr-2 py-2 pr-2 pl-1 align-middle hover:text-bright disabled:opacity-40"
        >
          <Icon name="close" size={8} />
        </button>
      </Show>
    </span>
  );
}
