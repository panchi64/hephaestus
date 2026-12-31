import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text } from "~/ui";

/** One place the thread changed files: what it is called, where it stands, and its rows,
 *  which run edge to edge. */
export function ChangesSection(props: {
  title: string;
  /** One line on where these changes are. */
  summary: JSX.Element;
  /** Acts on the whole section. */
  action?: JSX.Element;
  children: JSX.Element;
}): JSX.Element {
  return (
    <section>
      <div class="flex items-start gap-3 border-b border-line px-3 pb-2">
        <div class="flex min-w-0 flex-1 flex-col gap-1">
          <Text as="h3" variant="label" tone="bright">
            {props.title}
          </Text>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            {props.summary}
          </div>
        </div>
        <Show when={props.action}>
          <div class="shrink-0">{props.action}</div>
        </Show>
      </div>
      {props.children}
    </section>
  );
}
