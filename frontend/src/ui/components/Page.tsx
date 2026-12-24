import type { JSX } from "@solidjs/web";
import { Stack } from "../primitives/Stack";
import { PageHeader, type PageHeaderProps } from "./PageHeader";

/** A routed page: its header strip across the full width, over content that scrolls
 *  beneath it. */
export function Page(
  props: Omit<PageHeaderProps, "class"> & { children: JSX.Element },
): JSX.Element {
  return (
    <div class="flex h-full min-h-0 flex-col">
      <PageHeader
        title={props.title}
        readouts={props.readouts}
        status={props.status}
        actions={props.actions}
      />
      <div class="scrollbar-thin min-h-0 flex-1 overflow-y-auto p-6">
        <Stack gap={6}>{props.children}</Stack>
      </div>
    </div>
  );
}
