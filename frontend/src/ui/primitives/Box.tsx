import { omit } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

/**
 * Bare styled <div>. The lowest-level layout anchor: it merges a `class` and
 * forwards everything else. Prefer Stack/Row for flex layout; reach for Box
 * when you need a plain block with token-backed utility classes.
 */
export function Box(props: JSX.HTMLAttributes<HTMLDivElement>): JSX.Element {
  const rest = omit(props, "class");
  return <div class={cx(props.class)} {...rest} />;
}
