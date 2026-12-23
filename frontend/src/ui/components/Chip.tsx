import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Icon } from "../primitives/Icon";
import { type IconName } from "../icons/registry";
import { safeHref } from "./markdownLinks";

export interface ChipProps {
  children: JSX.Element;
  /** When set, the chip is a button that fires this on click (example queries,
   *  suggestion pills, removable tags). Omit for a static token. */
  onClick?: () => void;
  /** Makes the chip a link that opens in a new tab; wins over `onClick`. Only `http`,
   *  `https` and `mailto` addresses are linked. */
  href?: string;
  /** Hover text; for a link, where it goes. */
  title?: string;
  leading?: IconName;
  class?: string;
}

const INTERACTIVE = "text-left transition-colors hover:text-bright";

/** The chip look, shared with richer chip-shaped components such as `AttachmentChip`.
 *  Filled, not bordered (§7). */
export const CHIP_BASE =
  "inline-flex items-center gap-1 bg-raised px-2 py-1 text-label font-mono text-dim";

/** Compact token for short labels and selectable suggestions; static unless given
 *  `onClick` or `href`. */
export function Chip(props: ChipProps): JSX.Element {
  const body = (
    <>
      <Show when={props.leading}>
        <Icon name={props.leading!} size={12} />
      </Show>
      {props.children}
    </>
  );
  // A chip's address is often something a tool read off the web, so it goes through
  // the answer links' scheme allowlist; a rejected one leaves a static chip.
  const href = () => safeHref(props.href);
  return (
    <Show
      when={href()}
      fallback={
        <Show
          when={props.onClick}
          fallback={
            <span class={cx(CHIP_BASE, props.class)} title={props.title}>
              {body}
            </span>
          }
        >
          <button
            type="button"
            title={props.title}
            onClick={() => props.onClick!()}
            class={cx(CHIP_BASE, INTERACTIVE, props.class)}
          >
            {body}
          </button>
        </Show>
      }
    >
      <a
        href={href()!}
        target="_blank"
        rel="noreferrer noopener"
        title={props.title}
        class={cx(CHIP_BASE, INTERACTIVE, props.class)}
      >
        {body}
      </a>
    </Show>
  );
}
