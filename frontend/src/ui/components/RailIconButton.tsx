import { Show, splitProps, type JSX } from "solid-js";
import { Dynamic } from "solid-js/web";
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
  const [local, rest] = splitProps(props, [
    "icon",
    "label",
    "active",
    "href",
    "flip",
    "class",
    "children",
  ]);
  return (
    <Tooltip label={local.label} side="right" class="block">
      <Dynamic
        component={local.href ? "a" : "button"}
        href={local.href}
        type={local.href ? undefined : "button"}
        aria-label={local.label}
        aria-current={local.active ? "page" : undefined}
        class={cx(
          local.active ? RAIL_ICON_BUTTON_ACTIVE_CLASS : RAIL_ICON_BUTTON_CLASS,
          local.class,
        )}
        {...rest}
      >
        <Icon
          name={local.icon}
          size={16}
          class={local.flip ? "-scale-x-100" : undefined}
        />
        <Show when={local.children}>{local.children}</Show>
      </Dynamic>
    </Tooltip>
  );
}
