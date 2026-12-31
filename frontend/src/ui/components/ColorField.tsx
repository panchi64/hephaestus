import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text } from "../primitives/Text";
import { Button } from "./Button";
import { SettingRow } from "./SettingList";
import {
  ACCENT_CONTRAST_FLOOR,
  accentContrast,
  meetsAccentFloor,
} from "../theme/contrast";
import type { ThemeMode } from "../theme/theme-store";

export interface ColorFieldProps {
  label: string;
  /** What the colour means, not what it looks like. */
  description?: string;
  /** Current value, `#rrggbb`. */
  value: string;
  /** Fires continuously while the OS picker is dragged — repaint, don't persist. */
  onInput: (hex: string) => void;
  /** Fires when the picker settles. This is the one to write to storage. */
  onChange: (hex: string) => void;
  /** Which mode's background the contrast warning measures against. */
  mode: ThemeMode;
  /** The text set on this colour, when it is a fill: the warning measures against it. */
  text?: string;
  /** Shows the reset control. Omit for a field with nothing to reset to. */
  onReset?: () => void;
}

/** A setting row whose control is a swatch that opens the OS colour picker. A colour under
 *  the contrast floor is allowed, and the row says so (§12). */
export function ColorField(props: ColorFieldProps): JSX.Element {
  const ratio = () => accentContrast(props.value, props.mode, props.text);
  const passes = () => meetsAccentFloor(props.value, props.mode, props.text);

  return (
    <SettingRow
      label={props.label}
      description={props.description}
      below={
        <Show when={ratio() !== null && !passes()}>
          <Text variant="caption" tone="warn" as="p" class="mt-2">
            {ratio()}:1 {props.text ? "under its text" : "on the background"} —
            below the {ACCENT_CONTRAST_FLOOR}:1 floor.{" "}
            {props.text
              ? "Text on this colour will be hard to read."
              : "Text and icons in this colour will be hard to read."}
          </Text>
        </Show>
      }
    >
      <Text variant="micro" tone="dim">
        {props.value}
      </Text>
      <Show when={props.onReset}>
        <Button
          variant="ghost"
          size="sm"
          leading="refresh"
          aria-label={`Reset ${props.label.toLowerCase()} to its default`}
          onClick={() => props.onReset?.()}
        />
      </Show>
      {/* The native input opens the picker, stretched invisibly over the swatch. */}
      <label
        class="relative block h-7 w-10 cursor-pointer overflow-hidden border border-line-strong focus-within:shadow-focus"
        style={{ "background-color": props.value }}
      >
        <span class="sr-only">{props.label}</span>
        <input
          type="color"
          value={props.value}
          onInput={(e) => props.onInput(e.currentTarget.value)}
          onChange={(e) => props.onChange(e.currentTarget.value)}
          class="absolute inset-0 h-full w-full cursor-pointer opacity-0"
        />
      </label>
    </SettingRow>
  );
}
