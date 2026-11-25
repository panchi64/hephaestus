import { Show, splitProps, type JSX } from "solid-js";
import { cx } from "../cx";
import { Icon } from "../primitives/Icon";
import { type IconName } from "../icons/registry";
import { safeHref } from "./markdownLinks";

export interface ChipProps {
  children: JSX.Element;
  /** When set, the chip is a button that fires this on click (example queries,
   *  suggestion pills, removable tags). Omit for a static token. */
  onClick?: () => void;
  /** When set, the chip is a link that opens in a new tab, so it can be
   *  modifier-clicked and shows its address on hover. Wins over `onClick`. Only
   *  `http`, `https` and `mailto` addresses are linked. */
  href?: string;
  /** Hover text; for a link, where it goes. */
  title?: string;
  leading?: IconName;
  class?: string;
}

const INTERACTIVE = "text-left transition-colors hover:text-bright";

/** The micro-pill base — the single source of truth for the chip look. Shared
 *  so richer chip-shaped components (e.g. `AttachmentChip`) inherit a design
 *  system change here instead of copying the string.
 *
 *  Filled rather than bordered (§7): a page can carry a dozen chips, and a
 *  dozen hairline rectangles is exactly the clutter this system dropped. */
export const CHIP_BASE =
  "inline-flex items-center gap-1 bg-raised px-2 py-1 text-label font-sans text-dim";

/** Compact bordered token for short labels / selectable suggestions. Static by
 *  default; pass `onClick` to make it an interactive button. Centralizes the
 *  hand-rolled "bordered micro pill" that otherwise gets re-inlined per screen. */
export function Chip(props: ChipProps): JSX.Element {
  const [local] = splitProps(props, [
    "children",
    "onClick",
    "href",
    "title",
    "leading",
    "class",
  ]);
  const body = (
    <>
      <Show when={local.leading}>
        <Icon name={local.leading!} size={12} />
      </Show>
      {local.children}
    </>
  );
  // A chip's address is often something a tool read off the web, so it goes through
  // the answer links' scheme allowlist; a rejected one leaves a static chip.
  const href = () => safeHref(local.href);
  return (
    <Show
      when={href()}
      fallback={
        <Show
          when={local.onClick}
          fallback={
            <span class={cx(CHIP_BASE, local.class)} title={local.title}>
              {body}
            </span>
          }
        >
          <button
            type="button"
            title={local.title}
            onClick={() => local.onClick!()}
            class={cx(CHIP_BASE, INTERACTIVE, local.class)}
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
        title={local.title}
        class={cx(CHIP_BASE, INTERACTIVE, local.class)}
      >
        {body}
      </a>
    </Show>
  );
}
