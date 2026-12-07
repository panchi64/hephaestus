import { Show, omit } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Icon, type IconProps } from "../primitives/Icon";
import { Tooltip } from "./Tooltip";

/** The 32px square a collapsed rail is made of. Exported for a trigger that has to be
 *  its own element (a popover's, a menu's). */
export const RAIL_ICON_BUTTON_CLASS =
  "relative flex size-8 shrink-0 items-center justify-center text-dim transition-colors hover:bg-raised hover:text-bright";

export const RAIL_ICON_BUTTON_ACTIVE_CLASS =
  "relative flex size-8 shrink-0 items-center justify-center bg-raised text-bright transition-colors";

export interface RailIconButtonProps extends Omit<
  JSX.ButtonHTMLAttributes<HTMLButtonElement>,
  "type" | "aria-label"
> {
  icon: IconProps["name"];
  /** The accessible name, and the tip shown beside the button. */
  label: string;
  /** Marks the destination or section the operator is on. */
  active?: boolean;
  /** Renders as an anchor (the router intercepts it). */
  href?: string;
  /** Mirrors the glyph, for a panel icon that points the other way. */
  flip?: boolean;
  children?: JSX.Element;
}

/** One icon-only button in a collapsed navigation column, named by a tip to its right. */
export function RailIconButton(props: RailIconButtonProps): JSX.Element {
  const rest = omit(
    props,
    "icon",
    "label",
    "active",
    "href",
    "flip",
    "class",
    "children",
  );
  return (
    <Tooltip label={props.label} side="right" class="block">
      <Dynamic
        component={props.href ? "a" : "button"}
        href={props.href}
        type={props.href ? undefined : "button"}
        aria-label={props.label}
        aria-current={props.active ? "page" : undefined}
        class={cx(
          props.active ? RAIL_ICON_BUTTON_ACTIVE_CLASS : RAIL_ICON_BUTTON_CLASS,
          props.class,
        )}
        {...rest}
      >
        <Icon
          name={props.icon}
          size={16}
          class={props.flip ? "-scale-x-100" : undefined}
        />
        <Show when={props.children}>{props.children}</Show>
      </Dynamic>
    </Tooltip>
  );
}
