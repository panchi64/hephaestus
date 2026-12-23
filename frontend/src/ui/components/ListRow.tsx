import { Show } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon, type IconProps } from "../primitives/Icon";

export interface ListRowProps {
  /** Primary label, left-aligned. A plain string renders through the row's
   *  own label typography; pass JSX when the label needs a composite look
   *  (e.g. a secondary tone/size alongside the main text). */
  label: string | JSX.Element;
  /** The label is something a person or a model wrote, such as an event's title. */
  content?: boolean;
  /** Leading icon. */
  leading?: IconProps["name"];
  /** Right-aligned content: status flag, meta, icon. */
  right?: JSX.Element;
  /** Secondary line under the label (§6.1 — a dim `micro` value beneath its
   *  label). Turns the single-line row into a two-line one; use it where the
   *  label alone doesn't say what the row is. */
  description?: string;
  selected?: boolean;
  /** Render a leading selection checkbox (driven by `selected`). The row's
   *  `onClick` should toggle selection. Replaces the `leading` icon. */
  selectable?: boolean;
  /** DOM id. */
  id?: string;
  locked?: boolean;
  href?: string;
  onClick?: () => void;
  /** Draw a bottom hairline. Off by default (§7): a list is already read as a
   *  list by its rhythm and its hover fill, and a rule under every row is the
   *  single largest source of line-noise in a dense screen. Turn it on only for
   *  a genuine ruled data grid, where the rule aligns columns across rows. */
  divided?: boolean;
  /** `nav`: the rail's footer destination (see the branch below). */
  variant?: "default" | "nav";
  class?: string;
}

/** Single-line row: label left, optional status/icon right (§10.7). Separation
 *  comes from rhythm and the hover fill, not from a rule. Locked rows are dim
 *  with a lock glyph. */
export function ListRow(props: ListRowProps): JSX.Element {
  const interactive = () => !props.locked && (props.href || props.onClick);
  // The rail's footer destination: a 16px icon, the label, its meta, on a ruled row
  // whose selection is the raised fill plus a 2px bright inset edge (`.heph-rail-nav`).
  const navRow = (): JSX.Element => (
    <Dynamic
      component={props.href ? "a" : props.onClick ? "button" : "div"}
      id={props.id}
      href={props.href}
      onClick={props.onClick}
      aria-current={props.selected && props.href ? "page" : undefined}
      data-selected={props.selected ? "" : undefined}
      class={cx("heph-rail-nav w-full text-left", props.class)}
    >
      <Show when={props.leading} fallback={<span />}>
        <Icon name={props.leading!} size={16} />
      </Show>
      <Text
        variant="label"
        tone={props.selected ? "bright" : "default"}
        class="truncate"
      >
        {props.label}
      </Text>
      <span class="flex shrink-0 items-center gap-2">{props.right}</span>
    </Dynamic>
  );
  // Selectable rows stay a <div> (with the matching semantics) so their `right`
  // slot can hold real interactive content — a Menu, a copy button — without
  // nesting a <button> inside a <button> (invalid HTML / hydration warnings).
  const tag = () =>
    props.locked || props.selectable
      ? "div"
      : props.href
        ? "a"
        : props.onClick
          ? "button"
          : "div";
  const row = (): JSX.Element => (
    <Dynamic
      component={tag()}
      id={props.id}
      href={!props.locked ? props.href : undefined}
      onClick={() => {
        if (!props.locked) props.onClick?.();
      }}
      role={props.selectable ? "button" : undefined}
      aria-pressed={
        props.selectable ? (props.selected ? "true" : "false") : undefined
      }
      aria-current={props.selected && !props.selectable ? "true" : undefined}
      tabindex={props.selectable && !props.locked ? 0 : undefined}
      onKeyDown={(e: KeyboardEvent & { currentTarget: HTMLElement }) => {
        if (!props.selectable || props.locked) return;
        // Only the row itself toggles — keys aimed at a nested control
        // in the `right` slot (Menu, copy button) must not double-fire.
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          props.onClick?.();
        }
      }}
      aria-disabled={props.locked ? "true" : undefined}
      class={cx(
        "flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors",
        props.divided && "border-b border-line",
        props.selected && "bg-raised",
        props.selected && !props.selectable && "heph-selected-edge",
        interactive() && "hover:bg-raised",
        props.selectable && !props.locked && "cursor-pointer",
        props.locked && "cursor-not-allowed",
        props.class,
      )}
    >
      <span class="flex min-w-0 items-center gap-2">
        <Show when={props.selectable}>
          <span
            class={cx(
              "flex size-4 shrink-0 items-center justify-center border transition-colors",
              props.selected
                ? "border-bright text-bright"
                : "border-line text-transparent",
            )}
            aria-hidden="true"
          >
            <Show when={props.selected}>
              <Icon name="check" size={12} />
            </Show>
          </span>
        </Show>
        <Show when={props.leading && !props.selectable}>
          <Icon name={props.leading!} class="text-mark" />
        </Show>
        <span class="flex min-w-0 flex-col gap-1">
          <Text
            variant={props.content ? "name" : "label"}
            tone={props.locked ? "dim" : props.selected ? "bright" : "default"}
            class="truncate"
          >
            {props.label}
          </Text>
          <Show when={props.description}>
            <Text variant="caption" tone="dim" class="truncate">
              {props.description}
            </Text>
          </Show>
        </span>
      </span>
      <span
        class="flex shrink-0 items-center gap-2"
        onClick={(e) => {
          // The right slot can hold its own controls (Menu, copy). On any
          // interactive row their clicks must not trigger the row itself —
          // stop the bubble so a selectable row doesn't toggle, and cancel the
          // default so a link row doesn't navigate out from under an open menu.
          if (!interactive()) return;
          e.stopPropagation();
          if (props.href) e.preventDefault();
        }}
      >
        <Show when={props.right}>{props.right}</Show>
        <Show when={props.locked}>
          <Icon name="lock" size={12} class="text-mark" />
        </Show>
      </span>
    </Dynamic>
  );
  return (
    <Show when={props.variant === "nav"} fallback={row()}>
      {navRow()}
    </Show>
  );
}
