import type { JSX } from "@solidjs/web";
import { Row, Stack, Text } from "~/ui";

/** One setting: its name and a line about it on the left, its control on the right. The
 *  text gives way, never the control. */
export function SettingRow(props: {
  label: string;
  description: JSX.Element;
  class?: string;
  children: JSX.Element;
}): JSX.Element {
  return (
    <Row gap={4} align="center" justify="between" class={props.class}>
      <Stack gap={1} class="min-w-0 flex-1 basis-60">
        <Text variant="label" tone="default">
          {props.label}
        </Text>
        <Text variant="caption" tone="dim">
          {props.description}
        </Text>
      </Stack>
      <div class="max-w-full shrink-0">{props.children}</div>
    </Row>
  );
}
