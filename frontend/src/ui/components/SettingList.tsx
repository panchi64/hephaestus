import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { InfoHint } from "./InfoHint";
import { Panel, type PanelProps } from "./Panel";

/** A panel of `SettingRow`s, ruled apart like a bank of switches. */
export function SettingList(
  props: Pick<PanelProps, "label" | "meta" | "children">,
): JSX.Element {
  return (
    <Panel flush label={props.label} meta={props.meta}>
      <div class="divide-y divide-line">{props.children}</div>
    </Panel>
  );
}

export interface SettingRowProps {
  label: string;
  /** One or two sentences. Anything longer goes in `hint`. */
  description?: JSX.Element;
  /** The longer explanation, behind an ⓘ beside the label. */
  hint?: string;
  /** What differs from normal, beside the label. */
  status?: JSX.Element;
  /** Full-width content under the row: a warning, a disclosure. */
  below?: JSX.Element;
  class?: string;
  /** The control. */
  children?: JSX.Element;
}

/** One setting: its name and a line about it at the left, its control at the right. The
 *  text gives way, never the control. */
export function SettingRow(props: SettingRowProps): JSX.Element {
  return (
    <div class={cx("px-3 py-3", props.class)}>
      <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div class="flex min-w-0 flex-1 basis-40 flex-col gap-1">
          <div class="flex flex-wrap items-center gap-2">
            <Text variant="label" tone="bright" class="break-words">
              {props.label}
            </Text>
            <Show when={props.hint}>
              {(hint) => <InfoHint label={hint()} />}
            </Show>
            {props.status}
          </div>
          <Show when={props.description}>
            {(description) => (
              <Text variant="caption" tone="dim">
                {description()}
              </Text>
            )}
          </Show>
        </div>
        <div class="flex max-w-full shrink-0 items-center gap-2">
          {props.children}
        </div>
      </div>
      {props.below}
    </div>
  );
}
