import type { JSX } from "@solidjs/web";
import { Text } from "../primitives/Text";
import { Ellipsis } from "./Ellipsis";

export interface LoadingTextProps {
  /** Defaults to "Loading". No trailing ellipsis: the stepped dots supply it. */
  label?: string;
  class?: string;
}

/** The system's only loading affordance: a dim label with a stepped ellipsis,
 *  never a spinner (§6 states, §8 motion). */
export function LoadingText(props: LoadingTextProps): JSX.Element {
  return (
    <Text variant="label" tone="dim" data-read="loading" class={props.class}>
      <Ellipsis>{props.label ?? "Loading"}</Ellipsis>
    </Text>
  );
}
