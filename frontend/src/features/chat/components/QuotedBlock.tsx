import type { JSX } from "@solidjs/web";
import { Stack, Text } from "~/ui";

/** Text from outside the workspace. A border and words mark it, never colour alone (design §12).
 *  `Stack` because `Text` is inline and the attribution must sit above the quote. */
export function QuotedBlock(props: {
  /** Where it came from — a URL, a filename, `email`. Omitted for tool output at large. */
  from?: string;
  children: JSX.Element;
}): JSX.Element {
  return (
    <Stack gap={1} class="border-line border-l pl-2">
      <Text variant="caption" tone="dim" class="break-words">
        {props.from ? `Quoted from ${props.from}` : "Quoted from tool output"},
        not written by you or Talos
      </Text>
      {props.children}
    </Stack>
  );
}
