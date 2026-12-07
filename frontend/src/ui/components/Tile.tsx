import { Show } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon, type IconProps } from "../primitives/Icon";

export interface TileProps {
  /** Big mono glyph/letter top-left (e.g. "O"). */
  glyph?: string;
  /** Or an icon name instead of a glyph. */
  icon?: IconProps["name"];
  /** Name shown bottom-left as a label. */
  label: string;
  selected?: boolean;
  locked?: boolean;
  href?: string;
  onClick?: () => void;
  class?: string;
}

/** Square nav cell with a large glyph and a label (§10.6): a surface fill inside a
 *  1px `line` rule, no radius, no shadow. Hover is the raised fill; selected is the
 *  raised fill plus the 2px bright inset edge. Locked = dim, non-interactive. */
export function Tile(props: TileProps): JSX.Element {
  const tag = () => (props.locked ? "div" : props.href ? "a" : "button");
  return (
    <Dynamic
      component={tag()}
      href={!props.locked ? props.href : undefined}
      onClick={() => {
        if (!props.locked) props.onClick?.();
      }}
      aria-disabled={props.locked ? "true" : undefined}
      class={cx(
        "group flex aspect-square flex-col justify-between border border-line bg-surface p-3 text-left transition-colors",
        props.selected && "heph-selected-edge bg-raised",
        props.locked ? "cursor-not-allowed text-dim" : "hover:bg-raised",
        props.class,
      )}
    >
      <div class="flex items-start justify-between">
        <Show
          when={props.glyph}
          fallback={
            props.icon && (
              <Icon
                name={props.icon}
                size={24}
                class={props.selected ? "text-bright" : "text-text"}
              />
            )
          }
        >
          <Text
            variant="readout-lg"
            tone={props.selected ? "bright" : "default"}
          >
            {props.glyph}
          </Text>
        </Show>
        <Show when={props.locked}>
          <Icon name="lock" class="text-mark" />
        </Show>
      </div>
      <Text variant="label" tone={props.selected ? "bright" : "dim"}>
        {props.label}
      </Text>
    </Dynamic>
  );
}
