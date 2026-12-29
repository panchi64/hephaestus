import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Stack } from "../primitives/Stack";
import { PageHeader, type PageHeaderProps } from "./PageHeader";

/** A routed page: its header strip across the full width, over content that scrolls
 *  beneath it. */
export function Page(
  props: Omit<PageHeaderProps, "class"> & {
    /** The content is panes that scroll by themselves, in the height the page has. */
    panes?: boolean;
    children: JSX.Element;
  },
): JSX.Element {
  return (
    <div class="flex h-full min-h-0 flex-col">
      <PageHeader
        title={props.title}
        readouts={props.readouts}
        status={props.status}
        actions={props.actions}
      />
      <div
        class={cx(
          "scrollbar-thin min-h-0 flex-1 p-6",
          !props.panes && "overflow-y-auto",
        )}
      >
        <Stack gap={6} class={props.panes ? "h-full" : undefined}>
          {props.children}
        </Stack>
      </div>
    </div>
  );
}
